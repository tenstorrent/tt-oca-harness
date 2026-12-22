# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Checks for the SMU first-stage boot: SEP BL1 stages SMC BL1, measures it and releases it.

The production SEP and SMC Boot ROMs boot from an image staged in SMC SRAM; SEP BL1 then parks
SMC hart 0, stages and measures SMC BL1, releases hart 0 into it and confirms it is running
through SEP mailbox 0. These checks read only what the hardware holds, through the testbench's
observation outputs (tb_wrapper_top.sv, "SMU first-stage boot"):

* the SEP BL1 status sequence, from every value SEP BL1 writes to cold_scratch[1] (status words
  under firmware ID 2, named from hw/sys/sep/bl1/include/sep_bl1_status.h);
* the verdict in cold_scratch[0], the SMC BL1 POST word in SMC scratch 1, and RESET_CTRL;
* each hart 0 reset pulse RESET_CTRL starts;
* the first words through each port of SEP mailbox 0;
* the PC each SMC hart last retired, harts 1 to 3 against the SMC Boot ROM's park loop, found
  in the disassembly of the ROM the bench runs;
* bl1_state and bl0_state, read back from DCCM after the run.

The images, their payload configurations and scenario_addrs.txt come from
`make -C hw/sys/smu/bl1 toolchain-images images`.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, First, RisingEdge, Timer
from cocotb.utils import get_sim_time

from seq_lib.esrc_noise import SmuEsrcNoiseDriver

REPO_ROOT = Path(__file__).resolve().parents[6]
SEP_BL1_INCLUDE = REPO_ROOT / "hw/sys/sep/bl1/include"
SMC_BL1_INCLUDE = REPO_ROOT / "hw/sys/smc/bl1/include"
SMC_ROM_DIS = REPO_ROOT / "hw/sys/smc/bootrom/prod/build/release_hci/disasm/prod_rom.dis"
SMU_BL1_DIR = REPO_ROOT / "hw/sys/smu/bl1"
IMAGE_DIR = SMU_BL1_DIR / "build/debug/images"


def _load_bl1_expect():
    path = SMU_BL1_DIR / "test/bl1_expect.py"
    spec = importlib.util.spec_from_file_location("bl1_expect", path)
    module = importlib.util.module_from_spec(spec)
    # Registered first: a dataclass looks its module up while the module runs.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# The expectations shared with the smu-vp judges.
bl1_expect = _load_bl1_expect()
BOOT_STATUSES = bl1_expect.BOOT_STATUSES
BL1_FW_ID = bl1_expect.BL1_FW_ID
DIGEST_BYTES = bl1_expect.DIGEST_BYTES
header_defines = bl1_expect.header_defines
read_addresses = bl1_expect.read_addresses

_CONTRACT = header_defines(SMU_BL1_DIR / "include/smu_bl1_contract.h", "SMU_BL1_")
TAG_SEP = _CONTRACT["TAG_SEP"]
TAG_SMC = _CONTRACT["TAG_SMC"]
IMAGE_WINDOW = (_CONTRACT["IMAGE_WINDOW_START"], _CONTRACT["IMAGE_WINDOW_END"])

# objdump -d instruction lines: "<addr>:\t<raw bytes>\t<mnemonic>[\t<operands>]".
_INSN_RE = re.compile(r"^\s*([0-9a-f]+):\t[^\t]*\t(\S+)\s*(\S*)")
_SYMBOL_RE = re.compile(r"^[0-9a-f]+ <([^>]+)>:\s*$")


def rom_park_loop(dis: Path) -> int:
    """Address of the `wfi; j` loop in the SMC Boot ROM's secondary_main, where harts 1 to 3
    wait. The loop has no symbol of its own."""
    insns, function = [], None
    for line in dis.read_text(errors="replace").splitlines():
        if symbol := _SYMBOL_RE.match(line):
            function = symbol.group(1)
        elif function == "secondary_main" and (insn := _INSN_RE.match(line)):
            insns.append((int(insn.group(1), 16), insn.group(2), insn.group(3)))
    for (addr, op, _), (_, op2, target) in zip(insns, insns[1:]):
        if op == "wfi" and op2 == "j" and target == f"{addr:x}":
            return addr
    raise AssertionError(f"{dis}: secondary_main has no `wfi; j` park loop")


def match_ordered(found: list[str], expected, label: str) -> list[str]:
    """Errors for each entry of ``expected`` missing, in order, from ``found``."""
    it = iter(found)
    missing = [name for name in expected if not any(name == f for f in it)]
    return [f"{label} {name} missing or out of order" for name in missing[:1]]


class SmuBl1Boot:
    """Follows one SMU first-stage boot and judges it."""

    #: Simulated time to the SEP BL1 verdict: both ROMs, the image authentication and BL1.
    #: RTL boots reach it in 3.7 to 4.4 ms, and this limit must expire before timeout_sec.
    VERDICT_US = 8_000
    HEARTBEAT_US = 100

    def __init__(self, test, image: str) -> None:
        self.test = test
        self.dut = cocotb.top
        self.log = test.logger
        self.image = image
        self.smc_image = bl1_expect.smc_image(IMAGE_DIR, image)
        self.status = header_defines(SEP_BL1_INCLUDE / "sep_bl1_status.h", "SEP_BL1_")
        self.names = {}
        for name, value in self.status.items():
            self.names.setdefault(value, name)
        self.detail = header_defines(SEP_BL1_INCLUDE / "bl1_detail.h", "BL1_DETAIL_")
        self.smc_post = header_defines(SMC_BL1_INCLUDE / "smc_bl1_status.h", "SMC_BL1_")
        self.addr = read_addresses(IMAGE_DIR / "scenario_addrs.txt")
        self.rom_park = rom_park_loop(SMC_ROM_DIS)
        self.words: list[int] = []
        self.pulses = 0
        self.errors: list[str] = []
        self.evidence = ""

    def _rd(self, handle, name: str) -> int:
        return self.test.read_int(handle, name, allow_xz=True)

    @classmethod
    def start(cls, test, image: str, evidence: str) -> "SmuBl1Boot":
        """Drive entropy noise, record every value written to cold_scratch[1] from now on, and
        declare the test's evidence token."""
        assert cocotb.plusargs.get("esrc_noise_force") is not None, (
            "+esrc_noise_force is required: under Verilator the ring oscillators never toggle, "
            "and the SEP ROM and SEP BL1 both draw entropy"
        )
        boot = cls(test, image)
        boot.evidence = evidence
        test.declare_evidence(evidence)
        SmuEsrcNoiseDriver(boot.dut).start()
        cocotb.start_soon(boot._record_statuses())
        cocotb.start_soon(boot._count_pulses())
        return boot

    async def _record_statuses(self) -> None:
        """Every status word, logged so the sim time of each one is in the run log."""
        sig = self.dut.sep_cold_scratch_1_o
        while True:
            await sig.value_change
            word = self._rd(sig, "cold_scratch[1]")
            self.words.append(word)
            self.log.info("cold_scratch[1] %#010x", word)

    async def _count_pulses(self) -> None:
        while True:
            await RisingEdge(self.dut.smc_core0_pulse_start_o)
            self.pulses += 1

    def statuses(self) -> list[str]:
        """SEP BL1 status names in posting order."""
        return [
            self.names.get(w & 0xFFFF, f"0x{w & 0xFFFF:04x}")
            for w in self.words
            if (w >> 16) & 0xFF == BL1_FW_ID
        ]

    async def wait_verdict(self) -> int:
        """cold_scratch[0] once it holds SEP BL1's verdict."""
        verdicts = {self.status["TEST_PASS_CODE"], self.status["TEST_FAIL_CODE"]}
        sig = self.dut.sep_cold_scratch_0_o
        dut = self.dut
        start = get_sim_time("us")
        while self._rd(sig, "cold_scratch[0]") not in verdicts:
            waited = int(get_sim_time("us") - start)
            if waited >= self.VERDICT_US:
                raise AssertionError(
                    f"no SEP BL1 verdict in {waited} us; statuses: {self.statuses()[-8:]}"
                )
            # A sim-time heartbeat: a clock-counting one would wake Python on every edge.
            heartbeat = Timer(self.HEARTBEAT_US, "us")
            if await First(sig.value_change, heartbeat) is heartbeat:
                self.log.info(
                    "BL1 boot: %d us; SEP PC %#x, cold_scratch[1] %#010x, SMC scratch 8 %#x, "
                    "scratch 9 %#x, hart 0 PC %#x",
                    waited,
                    self._rd(dut.sep_pc_o, "SEP PC"),
                    self._rd(dut.sep_cold_scratch_1_o, "cold_scratch[1]"),
                    self._rd(dut.smc_scratch_8_o, "SMC scratch 8"),
                    self._rd(dut.smc_scratch_9_o, "SMC scratch 9"),
                    self._rd(dut.smc_hart_pc_0_o, "hart 0 PC"),
                )
        # The last status posts before the verdict; let the recorder see it.
        await ClockCycles(self.dut.clk_smu_i, 2)
        return self._rd(sig, "cold_scratch[0]")

    async def read_dccm(self, addr: int, length: int) -> bytes:
        """Bytes of SEP DCCM at a SEP address, read through the testbench backdoor."""
        out = bytearray()
        for word_addr in range(addr & ~3, addr + length, 4):
            self.dut.tb_sep_dccm_rd_off_i.value = word_addr - self.addr["DCCM_BASE"]
            await Timer(1, "ns")
            out += self._rd(self.dut.tb_sep_dccm_rd_data_o, "dccm").to_bytes(4, "little")
        start = addr & 3
        return bytes(out[start : start + length])

    async def read_u32(self, addr: int) -> int:
        return int.from_bytes(await self.read_dccm(addr, 4), "little")

    def _check(self, ok: bool, message: str) -> None:
        if not ok:
            self.errors.append(message)

    async def _slots(self) -> list[bytes]:
        raw = await self.read_dccm(self.addr["BL1_STATE_SOFT_PCR"], 3 * DIGEST_BYTES)
        return [raw[i * DIGEST_BYTES : (i + 1) * DIGEST_BYTES] for i in range(3)]

    async def _check_bl0_slots(self, slots: list[bytes]) -> None:
        bl0 = await self.read_dccm(self.addr["BL0_SOFT_PCR"], 2 * DIGEST_BYTES)
        for i in range(2):
            want = bl0[i * DIGEST_BYTES : (i + 1) * DIGEST_BYTES]
            self._check(slots[i] == want, f"bl1_state slot {i} {slots[i].hex()} != BL0's")

    def _check_statuses(self, expected, forbidden=()) -> None:
        found = self.statuses()
        self.errors += match_ordered(found, expected, "SEP BL1 status")
        for name in forbidden:
            self._check(name not in found, f"forbidden SEP BL1 status {name}")
        if self.errors:
            self.errors.append(f"statuses: {found}")

    def _check_mailbox(self, challenge_sent: bool, confirmed: bool) -> None:
        dut = self.dut
        out_n = self._rd(dut.sep_mbox0_out_count_o, "mbox out count")
        in_n = self._rd(dut.sep_mbox0_in_count_o, "mbox in count")
        out_tag = self._rd(dut.sep_mbox0_out_log_o, "mbox out log") & 0xFFFF_FFFF
        in_tag = self._rd(dut.sep_mbox0_in_log_o, "mbox in log") & 0xFFFF_FFFF
        if challenge_sent:
            self._check(
                out_n == 3 and out_tag == TAG_SEP, f"outbound: {out_n} words, tag {out_tag:#x}"
            )
        if confirmed:
            self._check(in_n == 3 and in_tag == TAG_SMC, f"inbound: {in_n} words, tag {in_tag:#x}")

    def _check_harts(self, hart0_in_bl1: bool) -> None:
        park = range(self.rom_park, self.rom_park + 8)
        for hart in (1, 2, 3):
            pc = self._rd(getattr(self.dut, f"smc_hart_pc_{hart}_o"), f"hart {hart} pc")
            self._check(pc in park, f"SMC hart {hart} PC {pc:#x} is not in the ROM park loop")
        if hart0_in_bl1:
            pc = self._rd(self.dut.smc_hart_pc_0_o, "hart 0 pc")
            self._check(
                IMAGE_WINDOW[0] <= pc < IMAGE_WINDOW[1], f"SMC hart 0 PC {pc:#x} is not in SMC BL1"
            )

    def _report(self, what: str) -> None:
        assert not self.errors, f"{what}: " + "; ".join(self.errors)
        self.log.info("EVIDENCE: %s", self.evidence)

    async def judge_completed(self, statuses=BOOT_STATUSES, forbidden=(), pulses=1) -> None:
        """SEP BL1 reached DONE after ``pulses`` hart 0 reset pulses: SMC BL1 answered, parked
        in its own image, and slot 2 measures it; slots 0 and 1 keep BL0's measurements."""
        verdict = await self.wait_verdict()
        self._check(
            self.pulses == pulses,
            f"{self.pulses} hart 0 reset pulses, expected {pulses}",
        )
        errors = [n for n in self.status if n.startswith("ERR_")]
        if verdict != self.status["TEST_PASS_CODE"]:
            error = await self.read_u32(self.addr["BL1_STATE_ERROR"])
            detail = await self.read_u32(self.addr["BL1_STATE_DETAIL"])
            self.errors.append(
                f"verdict {verdict:#x}, bl1_state error {error:#x} detail {detail:#x}"
            )
        self._check_statuses(statuses, [*errors, *forbidden])
        post = self._rd(self.dut.smc_scratch_1_o, "SMC POST")
        want_post = (
            self.smc_post["POST_PHASE"] << self.smc_post["POST_PHASE_SHIFT"]
        ) | self.smc_post["DONE"]
        self._check(post == want_post, f"SMC POST {post:#x}, expected {want_post:#x}")
        ctrl = self._rd(self.dut.smc_reset_ctrl_o, "RESET_CTRL")
        self._check(ctrl == self.addr["RESET_CTRL_IDLE"], f"RESET_CTRL {ctrl:#x}")
        self._check_mailbox(challenge_sent=True, confirmed=True)
        self._check_harts(hart0_in_bl1=True)
        slots = await self._slots()
        want = bl1_expect.slot2_staged(self.smc_image)
        self._check(slots[2] == want, f"slot 2 {slots[2].hex()}, expected {want.hex()}")
        await self._check_bl0_slots(slots)
        self._report("SMU first-stage boot")
        self.log.info("CHK-SMU-BL1-BOOT: PASS slot 2 %s", slots[2].hex())

    async def judge_failed(self, error: str, *, released: bool, before=()) -> None:
        """SEP BL1 stopped with ``error`` after ``before``. Unless ``released``, hart 0 was never
        pulsed and is not in SMC BL1; once released, hart 0 is held in reset and slot 2 adds a
        failure record."""
        verdict = await self.wait_verdict()
        value = self.status[error]
        self._check(verdict == self.status["TEST_FAIL_CODE"], f"verdict {verdict:#x}")
        self._check_statuses([*before, error], [] if released else ["RELEASED"])
        stored = await self.read_u32(self.addr["BL1_STATE_ERROR"])
        self._check(stored == value, f"bl1_state.error {stored:#x}, expected {value:#x}")
        slots = await self._slots()
        if released:
            ctrl = self._rd(self.dut.smc_reset_ctrl_o, "RESET_CTRL")
            self._check(ctrl == self.addr["RESET_CTRL_HOLD_CORE0"], f"RESET_CTRL {ctrl:#x}")
            want = bl1_expect.slot2_failed_after_release(self.smc_image, value)
            self._check(slots[2] == want, f"slot 2 {slots[2].hex()}, expected {want.hex()}")
        else:
            self._check(self.pulses == 0, f"{self.pulses} hart 0 reset pulses before the release")
            pc = self._rd(self.dut.smc_hart_pc_0_o, "hart 0 pc")
            self._check(
                not IMAGE_WINDOW[0] <= pc < IMAGE_WINDOW[1], f"SMC hart 0 PC {pc:#x} is in SMC BL1"
            )
        await self._check_bl0_slots(slots)
        self._report(f"SMU first-stage boot ending in {error}")
        self.log.info("CHK-SMU-BL1-FAIL: PASS %s", error)
