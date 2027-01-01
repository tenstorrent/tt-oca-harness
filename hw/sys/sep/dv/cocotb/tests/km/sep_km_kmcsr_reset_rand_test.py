# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KMCSR registers, the KM SRAM write lock and size, and the KM reset domains.

no_cpu / lsu_stub_all_live / real fuse sense / +km_rom_hex=km_rom_poke.parhex.
The leaf stages a seeded eFuse image (LC PROD, every KM identity and class-key
field non-zero) before the first reset, so the dual-rail OTP bundle at the
SEP-to-KM boundary carries non-trivial value and complement words; the bank
keeps the image across every rst_ni pulse and it stays the golden of the
post-sense shadow compare after each sense.
SRAM scrambler off. Seeded (``SepSeededRng``): every draw is logged as ``INFO-DRAW``.

The KM CPU runs the POKE image (``tests/km_fw/km_rom_poke.S``), a legal master
of the KM bus that executes the op lists the host posts and stores what the DUT
returned in KM SRAM words 0 to 97 (``km_sram_probe_o``). The image grades
nothing. Every golden is in this leaf, from the generated KM register map and
RDL resets (``sep_km_kmcsr_reset_rand_plan.py``) and from the specification:
``hw/ip/key_manager/doc/architecture.adoc`` ("Reset Conditioning", "Key Manager
Control and Status Registers (KMCSR)", "SRAM Write Locking", "ROM
Warm-Persistent SRAM Region", "Parameters"), ``regs/gen/adoc/km_csr.adoc`` and
``hw/sys/sep/doc/reset_controller.adoc`` ("Isolation and Reset Sequencing",
"Resetting the Key Manager").

Checks (each anchored on a POKE readback, ``SEP_STATUS`` or a reset probe):
  CHK-CSR-VER       a VERSION write answers SLVERR and the value stays the RDL reset
  CHK-CSR-STATUS    each IRQ_STATUS bit is sticky; a W1C of the other bits and a write
                    of 0 keep it; its own W1C clears only it; bits [31:12] read 0
  CHK-CSR-SET       IRQ_SET sets exactly the mask bits
  CHK-CSR-SET-READ  a read of the write-only IRQ_SET returns 0
  CHK-KMCSR-MBOX-LANE  a byte store to lane 3 of the KM-side KM_STATUS (data 0xF0,
                    WSTRB 0x8) with every sticky bit clear leaves them 0 and
                    never answers DECERR, whatever the unstrobed lanes carry (a
                    write of 0 or 1 to a clear write-1-to-clear bit keeps it 0)
  CHK-KMCSR-MBOX-STICKY  each KM_STATUS overflow and underflow bit, set by its real
                    cause, reads 1, keeps 1 after a write of 0 and reads 0
                    after a write of 1 (km_mailbox_km.rdl STATUS: sticky,
                    write 1 to clear). Control CTRL-KMCSR-MBOX-IN-OVF-SEEN:
                    the image saw INBOUND_OVERFLOW set
  CHK-KMCSR-MBOX-RESP  the 16 KM writes to an empty outbound FIFO answer OKAY;
                    the 17th answers SLVERR with CTRL.OUTBOUND_OVERFLOW_RESP 0
                    and OKAY with it 1; CTRL reads back each value; a KM read
                    of the empty inbound FIFO answers SLVERR
                    (CTRL.INBOUND_UNDERFLOW_RESP reset 0 = SLVERR); on the SEP
                    side the 16 host writes answer OKAY, the 17th and a read
                    of the empty outbound FIFO answer SLVERR (km_mailbox_sep.rdl
                    CTRL reset 0 = SLVERR)
  CHK-KMCSR-MBOX-FIFO  the KM drains the first 16 host words in order, and the
                    host reads the first 16 KM words in order with OKAY (the
                    16-word FIFOs of architecture.adoc, "Mailbox Transport")
  CHK-CSR-SET-RSVD  a write to IRQ_SET of a field mask with every reserved bit
                    [31:12] set leaves IRQ_STATUS at the mask alone, and a write of 0
                    then leaves it at 0 (RSVD sw = w, hw = na; an error response
                    would set AXI_SLVERR or AXI_DECERR, which the mask leaves out)
  CHK-CSR-W1S-ZERO  a write of 0 to BOOT_STATUS, SRAM_EXEC_MODE and IRQ_ENTRY_LOCK
                    while the field reads 0 answers OKAY and the field stays 0
                    (``km_csr.rdl``, ``woset``: writing 0 has no effect). Control
                    CTRL-CSR-W1S-ZERO-PRE: the field reads 0 before the write
  CHK-CSR-W1S-LANE  a byte store to lane 1 (data 0x01, WSTRB 0x2) of
                    BOOT_STATUS and IRQ_ENTRY_LOCK with the field set leaves it at 1
                    and never answers DECERR: lanes merged, whole word written and
                    SLVERR with no change (IHI 0022 Issue H.c, B1.1, "Write
                    strobes") all keep the bit. Control CTRL-CSR-W1S-LANE-SET: the
                    field reads 1 before the store
  CHK-CSR-RO        a write of the complement to CTRL, DEBUG, OTP_LIFE_CYCLE and
                    OTP_DEMOTION_STATE (sw = r) leaves the readback unchanged.
                    Control CTRL-CSR-RO-WR: the write op completed, and the same
                    value written next to the RW SOFT_RST_CODE reads back
  CHK-CSR-RO-SWEEP  a write of the complement to each other sw = r word (VUART_RX,
                    VUART_STATUS, TB_CMD_RESULT and the 112 OTP readout words)
                    leaves its readback unchanged, in batches of 16. Control
                    CTRL-CSR-RO-SWEEP-WR: every write op of a batch completed, and
                    the batch's last complement written to SOFT_RST_CODE reads back
  CHK-KMCSR-TB-WR   a write of a drawn value to TB_RESULT, TB_SIGNATURE, TB_ERRCODE,
                    TB_SUBTEST and TB_CMD_ARG (sw = rw, hw = r) reads back that
                    value; a write of the drawn byte with DATA_VALID and the
                    reserved bits set to VUART_TX reads back the byte alone
                    (DATA_VALID "cleared by hardware after one cycle", RSVD sw = r,
                    ``km_csr.rdl``). Control CTRL-KMCSR-TB-WR: every write op
                    completed and each value differs from the RDL reset
  CHK-KMCSR-SUBWORD  a byte or halfword store (WSTRB a subset of the lanes) to
                    IRQ_ENABLE, SCRAMBLER_CTRL and RECOVERABLE_ERR ends in an
                    outcome AXI allows (IHI 0022 Issue H.c, B1.1, "Write
                    strobes"): OKAY with the strobed lanes merged or the whole
                    word written, the word being the W data the tb write capture
                    (``km_axi_wr_data_o``) observed for the store, which must be
                    observed; on SLVERR either of
                    those or the register unchanged; never DECERR. A store to
                    IRQ_SET (data with AXI_SLVERR and AXI_DECERR at 0) leaves
                    IRQ_STATUS at one of the same outcomes from 0, so an OKAY
                    store that sets no bit fails. IRQ_ENABLE and IRQ_SET stores
                    use lanes 0 to 3; the others use lanes 1 to 3 with the
                    lane-0 field bits of the data at 0. The exact value is
                    INFO-KMCSR-SUBWORD, since no KM register text states it.
                    Control CTRL-KMCSR-SUBWORD-LIVE: at least one store has an
                    allowed set that excludes the unchanged value. Three more
                    RECOVERABLE_ERR stores of all-ones data (lanes 1 to 3) over
                    the set field read 1 (km_csr.rdl RECOVERABLE_ERR ``sw = rw``;
                    RSVD ``sw = r``). Control CTRL-KMCSR-SUBWORD-SET: the field
                    reads 1 before each of them
  CHK-KMCSR-SUBWORD-STICKY  a sub-word store to a sticky, write-1-to-clear
                    or write-1-to-set register gives an outcome AXI allows and
                    never answers DECERR, from the stated value before it. The
                    lanes-merged value below is the golden; SLVERR with no
                    change gives it too. Where the whole-word value depends on
                    the non-strobed lanes (IRQ_STATUS, IRQ_SET), it is computed
                    from the observed W data under the field's RDL action and
                    also allowed; W data not observed, or without the store
                    data on its strobed lanes, fails the check:
                    IRQ_STATUS (km_csr.rdl IRQ_STATUS, "Sticky, write 1 to
                    clear"): two halfword stores to lanes 2 and 3, data 0x0F0F
                    and 0xF0F0, each preset through IRQ_SET with the bits whose
                    data is 0, read back the preset (AXI_SLVERR and AXI_DECERR,
                    the POKE report bits, are not graded); IRQ_SET (km_csr.rdl
                    IRQ_SET, RSVD [31:12] ``sw = w, hw = na``): a lane-1 byte
                    store with AXI_SLVERR_SET and AXI_DECERR_SET data on lane 0
                    leaves every other IRQ_STATUS bit 0 (its response is not
                    graded; the two error bits are INFO-KMCSR-SUBWORD-STICKY);
                    OTP_CHANGE_STATUS (km_csr.rdl, "Sticky, write 1 to clear"),
                    cleared first: a halfword store to lanes 2 and 3 reads 0;
                    OTP_READ_LOCK and OTP_READ_LOCK_COLD (km_csr.rdl, "Write 1 to
                    set; writing 0 has no effect"), set in full first: a byte
                    store of 0xFF to lane 0, then to lane 1, reads every field
                    set. The OTP stores run after the last PARK of the main
                    legs; the reset rounds run in ``_reset_rounds``. Control
                    CTRL-KMCSR-STORE-WDATA (below)
  CHK-KMCSR-MBOX-REG  KM-side mailbox writes and lane-1 byte stores
                    (km_mailbox_km.rdl): WRITE_SEPARATOR.SET reads 0 after a
                    write of 0 and a store of 0x00, 1 after two writes of 1 and
                    a store of 0x01, and 0 after the next KM_WRITE_DATA write
                    ("Cleared by hardware when that write completes"); the host
                    reads that word with OKAY and SEP STATUS.OUTBOUND_SEPARATOR
                    reads 1 (km_mailbox_sep.rdl); IRQ_STATUS sticky bits read 0
                    after a store of ones over clear bits, and INBOUND_UNDERFLOW,
                    set by a KM read of the empty inbound FIFO, stays the only
                    set bit after a store with data 0 on it; IRQ_ENABLE reads 0
                    and 0x1F after stores of 0x00 over 0 and 0x1F over 0x1F;
                    CTRL reads 0 and 0x03 after stores of 0x00 over 0 and 0x03
                    over 0x03 (FLUSH stays 0 in the data). These are the
                    lanes-merged goldens; except the ones-over-clear IRQ_STATUS
                    store, each store also allows the whole-word value of the
                    observed W data under the field's RDL action (FLUSH, which
                    self-clears, either way), and fails when that W data is not
                    observed or lacks the store data on its strobed lane.
                    Full-word writes answer OKAY, stores never DECERR. Control
                    CTRL-KMCSR-MBOX-REG-WR: the IRQ_ENABLE and CTRL writes
                    answer OKAY. Control CTRL-KMCSR-MBOX-REG-RESET-SEP: a
                    full-word write of SET after the store answers OKAY and
                    reads SET back, so the KM_WRITE_DATA step starts from SET
                    whatever the store outcome. The IRQ_ENABLE and CTRL writes before each store
                    are read back and graded. Control CTRL-KMCSR-STORE-WDATA
  CTRL-KMCSR-STORE-WDATA  for each store of CHK-KMCSR-SUBWORD-STICKY,
                    CHK-KMCSR-MBOX-REG, CHK-CSR-W1S-LANE and
                    CHK-KMCSR-MBOX-LANE the tb write capture
                    (``km_axi_wr_data_o``) shows the stored unit on every
                    strobed lane (AXI write strobes, RISC-V SB/SH); other or
                    unobserved strobed-lane data fails the control. The
                    non-strobed lanes are logged on INFO-KMCSR-STORE-WDATA-LANES
  CHK-KMCSR-TB-TOGGLE  after CHK-KMCSR-TB-WR, a write of the complement of each
                    drawn word, then of the word, to TB_RESULT, TB_SIGNATURE,
                    TB_ERRCODE, TB_SUBTEST and TB_CMD_ARG reads back each value
                    with OKAY (km_csr.rdl ``sw = rw, hw = r``), so every bit
                    is written both ways; VUART_TX reads back the complement
                    byte, the byte and the byte with bit 7 set, each written with
                    DATA_VALID 0, and a byte store of that last byte to lane 0
                    (bit 7 on the unstrobed DATA_VALID lane 3) reads back the
                    same byte (TX_BYTE ``sw = rw``, RSVD0 ``sw = r``,
                    DATA_VALID "cleared by hardware after one cycle")
  CHK-CSR-ENABLE    the CPU IRQ line 3 handler enters once when S AND E is non-zero and
                    never when it is zero; a masked bit still sets
  CHK-CSR-ENTRY     IRQ_ENTRY_ADDR resets to 0x10, takes any value while unlocked, keeps
                    it after IRQ_ENTRY_LOCK; a write of 0 keeps the lock; a PARK resets both
  CHK-CSR-SCR       SCRAMBLER_CTRL reads 0 at boot; SCRAMBLER_KEY reads back while unlocked
  CHK-CSR-DEBUG     DEBUG reads 0xCAFEBEEF, CTRL reads 0
  CHK-SRAM-SIZE     22 tagged words (word 8191, 8191 - 2^k, 8 drawn) read back their own tag
  CHK-SRAM-LOCK     SRAM_LOCK holds the OR of two writes; a write of 0 changes nothing
  CHK-SRAM-DROP     a store to a locked region is dropped and sets exactly its region bit
                    and SRAM_WRITE_LOCK_ERR; the W1C rules of both registers
  CHK-SRAM-LAND     a store to an unlocked region lands and sets no violation bit
  CHK-SRAM-R31      with region 31 locked, stores at 0xFC00, 0xFC04, 0xFFFC are dropped
  CHK-SRAM-RELEASE  a PARK clears every lock and a store to a formerly locked region lands
  CHK-RST-WARM      SOFT and PARK reset the warm witnesses, keep the cold and data ones
  CHK-RST-PARK-DOMAINS  after PARK the DRBG sampler CFG (warm domain) reads its reset
                    0x01000000 and COLD_BOOT_DONE (cold domain) reads 1
  CHK-RST-COLD      a cold reset clears both domains and the mailbox word
  CHK-RST-WRONG     a wrong SOFT_RST_CODE (0 after all ones, so each readback
                    differs from the value before) takes no reset: the witnesses keep their
                    values and the KM warm reset (``km_cpu_rst_n_o``) never reads 0 or
                    an unknown value from the first wrong write to the end of the list. Controls:
                    CTRL-RST-WRONG-WR (SOFT_RST_CODE, RW, reads back each wrong code)
                    and CTRL-RST-SOFT-WRST (the same probe reads 0 in the SOFT round)
  CHK-REAL-CAUSE    each real cause raises exactly its IRQ_STATUS bits: a read past
                    the KPV extent AXI_SLVERR, a read of the reserved span at 0x4000
                    AXI_DECERR, a ROM store ROM_WRITE_ERR alone, a DRBG sampler read
                    timeout AXI_SLVERR and DRBG_ERR
  CHK-HOLD          the KM warm reset rises at least MIN_RESET_CYCLES (10)
                    clocks after the km_sw_rst_n rise
  CHK-ISO           the three KM isolation probes stay 0 during a SOFT reset
  CHK-RST-SOFT-MBOX after SOFT the mailbox word survives: the restarted image reads it
                    as its list header and stops in ERROR with ERR_HDR and the word's
                    low 24 bits
  INFO-KMCSR-READ-RESP  the error flags of each read of a virtual UART or testbench
                    word (no TT text states the response code of these reads)
  CHK-KMCSR-RESET-READ  VUART_TX, TB_RESULT, TB_SIGNATURE, TB_ERRCODE, TB_SUBTEST and
                    TB_CMD_ARG (sw = rw, hw = r, not yet written) read their
                    RDL reset
  CHK-KMCSR-VUART-STATUS  each VUART_STATUS field reads its golden
                    (``hw/ip/key_manager/regs/km_csr.rdl:955-994``): TX_READY 1,
                    RX_VALID 0 and RSVD 0 (RDL reset); PRINT_ENABLE reads the
                    testbench drive ("Set by testbench", km_csr.rdl:980): 1 with
                    ``+VUART_PRINT``, else 0. Every bit is read on its own and a
                    field with an unknown bit logs ``X``. The leaf logs the drive
                    as INFO-KMCSR-VUART-DRIVE. The testlist entry
                    ``sep_km_kmcsr_reset_rand_test`` passes ``+VUART_PRINT`` and
                    grades bit 2 at drive 1; the entry
                    ``sep_km_kmcsr_reset_rand_test_print_off`` omits it and grades
                    bit 2 at drive 0. Both run in the regression, so a bit 2
                    that reads a constant fails one of them

Controls: the VERSION read before the write; the W1C of the other bits next to
the own W1C; E = 0 next to case (c), which raises the line for each of the 12
sources; a landed store in every round with a dropped one; region 31 unlocked in
round 2; the dropped store before each PARK; non-zero witnesses before every
reset; the exact code of the SOFT round next to the wrong codes; the probes that
read isolated during the PARK round. Open-owner cells that run here are
logged with ``control=1``.

The extra PARK hold W counts host clocks from the ``km_sw_rst_n`` fall
(``km_gated_rst_n_probe_o``) to the first clock of AWVALID of the release write
on ``s_axi_aw*``. The first PARK uses the largest W and gives the fall delay and
the AW latency that time the shorter holds; the leaf logs the measured W of
every PARK and records a missed W as a missing control.

Entries: ``+sep_kmcsr_leg=reset_rounds`` (testlist entry
``sep_km_kmcsr_reset_rand_test_reset_rounds``) runs step 1 and then only the
four reset rounds (SOFT, PARK, COLD, SOFT-WRONG, order drawn), which start from
the warm and cold reset values the bring-up leaves. It grades CHK-RST-WARM,
CHK-RST-COLD, CHK-RST-WRONG, CHK-RST-PARK-DOMAINS, CHK-ISO, CHK-RST-SOFT-MBOX and
CHK-HOLD, with the round controls. The witnesses do not include VUART_STATUS, so
the rounds do not depend on ``+VUART_PRINT``. Without the plusarg (entries
``sep_km_kmcsr_reset_rand_test`` and ``sep_km_kmcsr_reset_rand_test_print_off``)
the leaf runs every other leg and grades every other check; CHK-HOLD is graded
in both: on the PARK holds of the SRAM legs and on the PARK round.

Logged only (no register text states them): ``INFO-KMCSR-ACCESS``, the AXI
response of the IRQ_SET read and of each read-only register write, and the
data of the hardware-driven virtual UART and testbench words other than
VUART_STATUS; ``INFO-KMCSR-TB-HW``, the readback of TB_CMD and TB_CMD_STATUS
after a write of a drawn value (the hardware writes both in every clock
without a software write).
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env import sep_km_poke as kp
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_efuse_image import LC_PROD, SepEfuseImage
from env.sep_efuse_plan import SECRET_FIELDS
from env.sep_fcov_gate import close_graded_window, open_graded_window
from km import sep_km_kmcsr_reset_rand_plan as pl
from sep_base_test import sep_base_test
from seq_lib.sep_km_mailbox_seq import (
    KM_STATUS_INBOUND_DEPTH_LSB,
    KM_STATUS_INBOUND_DEPTH_MASK,
    RESP_OKAY,
    RESP_SLVERR,
)
from seq_lib.sep_km_poke_seq import SepKmPoke
from seq_lib.sep_sw_reset_seq import (
    SEP_RESET_CTRL_SW_RESET_N,
    SW_RESET_N_BIT,
    SW_RESET_N_RESET_DEFAULT,
    SepSwReset,
)

TEST = "sep_km_kmcsr_reset_rand_test"
# eFuse fields that feed the KM OTP bundle; each must be non-zero in the staged image.
_KM_OTP_FIELDS = (
    "CHIPLET_UID",
    "SIP_UID",
    "SYS_UID",
    "CLASS_KEY",
    "SEP_CHIPLET_ID",
    "SEP_SIP_ID",
    "SEP_SYS_ID",
)

_SEP_RESET_BOUND = 20_000  # clocks for dbg_sep_reset_n_o to read 1
_PARK_BOUND = 20_000  # clocks for the fall, the rise and the first fetch
_REBOOT_BOUND = 200_000  # clocks for the image to restart after SOFT
_REBOOT_SETTLE = 4_000  # clocks for the restarted image to take a stale word
_MBOX_POLL_LOADS = 200_000  # loads of the KM-side poll for the pushed mailbox word
_DELAY_OPS = 2  # re-arm points between an interrupt source and the count read
_WRONG_GAP_OPS = 8  # idle ops after each wrong code (the no-reset window)
# +sep_kmcsr_leg value that selects the reset-round entry.
RESET_ROUNDS_LEG = "reset_rounds"
MAIN_EVIDENCE = (
    "CHK-CSR-VER",
    "CHK-CSR-STATUS",
    "CHK-CSR-SET",
    "CHK-CSR-SET-READ",
    "CHK-CSR-W1S-ZERO",
    "CHK-CSR-W1S-LANE",
    "CHK-CSR-ENABLE",
    "CHK-CSR-ENTRY",
    "CHK-CSR-SCR",
    "CHK-CSR-DEBUG",
    "CHK-CSR-RO",
    "CHK-CSR-RO-SWEEP",
    "CHK-KMCSR-TB-WR",
    "CHK-KMCSR-SUBWORD",
    "CHK-SRAM-SIZE",
    "CHK-SRAM-LOCK",
    "CHK-SRAM-DROP",
    "CHK-SRAM-LAND",
    "CHK-SRAM-R31",
    "CHK-SRAM-RELEASE",
    "CHK-REAL-CAUSE",
    "CHK-HOLD",
    "CHK-KMCSR-RESET-READ",
    "CHK-KMCSR-VUART-STATUS",
    "CHK-CSR-SET-RSVD",
    "CHK-KMCSR-MBOX-LANE",
    "CHK-KMCSR-MBOX-STICKY",
    "CHK-KMCSR-MBOX-RESP",
    "CHK-KMCSR-MBOX-FIFO",
    "CHK-KMCSR-SUBWORD-STICKY",
    "CHK-KMCSR-MBOX-REG",
    "CHK-KMCSR-TB-TOGGLE",
)
RESET_ROUNDS_EVIDENCE = (
    "CHK-RST-WARM",
    "CHK-RST-PARK-DOMAINS",
    "CHK-RST-COLD",
    "CHK-RST-WRONG",
    "CHK-ISO",
    "CHK-RST-SOFT-MBOX",
    "CHK-HOLD",
)


def _h(v: int | None) -> str:
    return "X" if v is None else f"0x{v:08x}"


def _whole_value(action: str, before: int, w: int) -> int:
    """A register value after a whole-word write of ``w`` over ``before``."""
    if action == "rw":
        return w
    if action == "woclr":
        return before & ~w
    if action == "set":
        return before | w
    raise ValueError(f"unknown whole-word action {action}")


@dataclass(frozen=True)
class _Smp:
    cyc: int
    rst: int | None
    wrst: int | None
    iso: tuple[int | None, int | None, int | None]
    cnt: int | None
    aw: bool


class _ResetWatch:
    """Per-clock samples of KM-RST, the KM warm reset, KM-ISO, KM-COUNT and the SW_RESET_N AW start."""

    def __init__(self, test: sep_base_test, period_ps: int) -> None:
        dut = cocotb.top
        self.test = test
        self.period_ps = period_ps
        self.clk = dut.clk_i
        self.rst = dut.km_gated_rst_n_probe_o
        self.wrst = dut.km_cpu_rst_n_o
        self.isos = (
            dut.hmac_km_isolated_probe_o,
            dut.kmac_km_isolated_probe_o,
            dut.abr_km_isolated_probe_o,
        )
        self.cnt = dut.km_rom_req_count_o
        self.awvalid = dut.s_axi_awvalid
        self.awaddr = dut.s_axi_awaddr
        self.rec: list[_Smp] = []
        self.by_cyc: dict[int, _Smp] = {}
        self._on = False

    def cyc(self) -> int:
        # Clock index from sim time; floor keeps one index per clock at any start phase.
        return int(get_sim_time("ps")) // self.period_ps

    def _bit(self, sig) -> int | None:
        try:
            return self.test.rd(sig)
        except AssertionError:
            return None

    def start(self) -> None:
        self.rec = []
        self.by_cyc = {}
        self._on = True
        cocotb.start_soon(self._run())

    async def stop(self) -> None:
        self._on = False
        await ClockCycles(self.clk, 2)

    async def _run(self) -> None:
        prev_aw = 1
        while True:
            await RisingEdge(self.clk)
            await ReadOnly()
            if not self._on:
                return
            awv = self._bit(self.awvalid)
            addr = self._bit(self.awaddr)
            aw = awv == 1 and prev_aw != 1 and addr == SEP_RESET_CTRL_SW_RESET_N
            prev_aw = awv if awv is not None else 1
            s = _Smp(
                self.cyc(),
                self._bit(self.rst),
                self._bit(self.wrst),
                tuple(self._bit(p) for p in self.isos),
                self._bit(self.cnt),
                aw,
            )
            self.rec.append(s)
            self.by_cyc[s.cyc] = s

    def first_aw(self, after: int) -> int | None:
        return next((s.cyc for s in self.rec if s.cyc > after and s.aw), None)

    def _edge(self, after: int, frm: int, to: int) -> int | None:
        prev = None
        for s in self.rec:
            if s.cyc > after and prev is not None and prev.rst == frm and s.rst == to:
                return s.cyc
            prev = s
        return None

    def first_fall(self, after: int) -> int | None:
        return self._edge(after, 1, 0)

    def first_rise(self, after: int) -> int | None:
        return self._edge(after, 0, 1)

    def first_warm_rise(self, after: int) -> int | None:
        """The first clock after ``after`` at which the KM warm reset reads 1 after 0."""
        prev = None
        for s in self.rec:
            if s.cyc > after and prev is not None and prev.wrst == 0 and s.wrst == 1:
                return s.cyc
            prev = s
        return None

    def first_count_change(self, at: int) -> int | None:
        base = self.by_cyc[at].cnt
        return next((s.cyc for s in self.rec if s.cyc > at and s.cnt != base), None)

    def window(self, lo: int, hi: int) -> list[_Smp]:
        return [s for s in self.rec if lo <= s.cyc <= hi]


@pyuvm.test()
class sep_km_kmcsr_reset_rand_test(sep_base_test):
    """KMCSR register semantics, SRAM lock and size, KM reset-domain matrix."""

    @property
    def required_evidence(self) -> tuple[str, ...]:
        if self._leg() == RESET_ROUNDS_LEG:
            return RESET_ROUNDS_EVIDENCE
        return MAIN_EVIDENCE

    @staticmethod
    def _leg() -> str:
        return cocotb.plusargs.get("sep_kmcsr_leg", "")

    # ------------------------------------------------------------------ main

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("INFO-SEED seed=%d", seed)
        self.chk = SepChkLog(self, TEST, seed)
        self.plan = pl.draw_plan(seed)
        for line in pl.plan_draw_lines(self.plan):
            self.logger.info(line)
        self.chk.info(
            "RSVD-MASKS",
            irq_status=_h(pl.IRQ_FIELDS),
            irq_enable=_h(pl.IRQ_EN_FIELDS),
            otp_lock=_h(pl.OTP_LOCK_FIELDS),
            otp_lock_cold=_h(pl.OTP_COLD_FIELDS),
            boot_status=_h(pl.CBD_BIT),
            entry_lock=_h(pl.ENTRY_LOCK_BIT),
            scrambler_ctrl=_h(pl.SCR_CTRL_FIELDS),
            smp_cfg=_h(pl.CFG_FIELDS),
        )
        self.dut = cocotb.top
        self.period_ps = self._whole_ps(self.cfg.sys_clk_period_ns, "clk_i period")
        self.lat: int | None = None  # clocks from a SW_RESET_N write launch to AWVALID
        self.fall_delay: int | None = None  # clocks from the PARK AWVALID to the fall
        self.iso_soft: tuple | None = None
        self.iso_park_seen: bool | None = None
        self.soft_cleared_lock: bool | None = None

        # Step 1: stage the eFuse image, cold bring-up with real sense, KM release,
        # start marker.
        image = self.select_efuse_image(lc_raw=LC_PROD)
        zero = [n for n in _KM_OTP_FIELDS if image.field_int(n) == 0]
        if zero:
            raise AssertionError(f"staged eFuse image has zero KM OTP field(s) {zero}")
        self.write_efuse_image(image)
        otp: dict[str, str] = {}
        for n in _KM_OTP_FIELDS:
            if n in SECRET_FIELDS:
                fld = SepEfuseImage.field(n)
                otp[f"{n}_sha"] = word_digest(image.words[fld.word : fld.word + fld.n_words])
            else:
                otp[f"{n}0"] = f"0x{image.field_int(n) & 0xFFFF_FFFF:08x}"
        self.chk.info("EFUSE-IMAGE", lc_raw=f"0x{image.lc_raw():x}", **otp)
        await self.bring_up_no_cpu()
        self.swrst = SepSwReset(self)
        self.poke = SepKmPoke(self)
        self.watch = _ResetWatch(self, self.period_ps)
        await self._wait_sep_reset_n()
        # The watcher takes two samples before the launch, so an AWVALID that rises
        # in the launch clock is seen as a start.
        self.watch.start()
        await ClockCycles(self.dut.clk_i, 2)
        await self._edge()
        task, e = self._launch("release")
        await task
        await ClockCycles(self.dut.clk_i, 2)
        self._learn_lat(e, "initial release")
        await self.poke.wait_boot()
        await self.watch.stop()

        if self._leg() == RESET_ROUNDS_LEG:
            open_graded_window(TEST, self.logger)
            await self._reset_rounds()
        else:
            await self._main_legs()

        if not (self.swrst.value >> SW_RESET_N_BIT["km"]) & 1:
            await self.swrst.release("km")
        close_graded_window(self.logger)
        self.chk.finish()

    async def _main_legs(self) -> None:
        """Steps 2 to 16 and the OTP lock stores: every leg but the reset rounds."""
        open_graded_window(TEST, self.logger)
        await self._csr_reset_reads()
        await self._w1s_zero()
        await self._csr_version()
        await self._irq_walk()
        close_graded_window(self.logger)
        await self._real_cause()
        await self._access_info()
        open_graded_window(TEST, self.logger)
        await self._irq_set_masks()
        await self._irq_enable_cases()
        await self._scrambler()
        await self._irq_entry()
        await self._w1s_lane()
        await self._mbox_sticky()
        await self._mbox_regs()
        await self._park_w(0, "before SRAM size walk")
        await self._entry_after_park()
        await self._sram_size()
        for k, rnd in enumerate(self.plan.sram_rounds):
            await self._sram_round(rnd)
            await self._park_w(k + 1, f"after SRAM round {rnd.index}")
            await self._sram_release(rnd)
        await self._subword_otp()

    # ------------------------------------------------------------ plumbing

    async def _edge(self) -> int:
        await RisingEdge(self.dut.clk_i)
        return self.watch.cyc()

    def _launch(self, kind: str):
        """Start a SW_RESET_N write of the KM bit now; returns (task, launch clock)."""
        e = self.watch.cyc()
        coro = self.swrst.park("km") if kind == "park" else self.swrst.release("km")
        return cocotb.start_soon(coro), e

    def _learn_lat(self, launch: int, what: str) -> int:
        a = self.watch.first_aw(launch - 1)
        if a is None:
            raise AssertionError(f"no SW_RESET_N AWVALID seen after the {what} write")
        self.lat = a - launch
        self.chk.info("SW-RESET-N-AW-LATENCY", clocks=self.lat, what=what)
        return a

    async def _wait_sep_reset_n(self) -> None:
        for _ in range(_SEP_RESET_BOUND):
            await RisingEdge(self.dut.clk_i)
            if self.rd(self.dut.dbg_sep_reset_n_o, allow_unknown=True):
                return
        raise AssertionError(f"dbg_sep_reset_n_o did not read 1 within {_SEP_RESET_BOUND} clocks")

    async def _run(self, ops, *, allow_unknown: bool = False) -> list[kp.PokeResult]:
        return await self.poke.run(ops, allow_unknown=allow_unknown)

    async def _run_items(self, items) -> None:
        """Pack (ops, handler) items into lists that fit the POKE buffer and run them."""
        batch: list = []
        words = slots = 0

        async def flush() -> None:
            nonlocal batch, words, slots
            if not batch:
                return
            res = await self._run([op for ops, _ in batch for op in ops])
            pos = 0
            for ops, fn in batch:
                fn(res[pos : pos + len(ops)])
                pos += len(ops)
            batch, words, slots = [], 0, 0

        for ops, fn in items:
            w, s = kp.list_words(ops), kp.list_slots(ops)
            if batch and (words + w > kp.BUF_WORDS or slots + s > kp.N_SLOTS):
                await flush()
            batch.append((ops, fn))
            words += w
            slots += s
        await flush()

    def _raw_clear_irq(self) -> kp.PokeOp:
        return kp.wr(pl.A_IRQ_STATUS, pl.IRQ_FIELDS, raw=True)

    # ------------------------------------------------- steps 2 and 3: resets, VERSION

    async def _csr_reset_reads(self) -> None:
        r = await self._run(
            [
                kp.rd(pl.A_IRQ_ENABLE),
                kp.rd(pl.A_ENTRY),
                kp.rd(pl.A_ENTRY_LOCK),
                kp.rd(pl.A_VERSION),
                kp.rd(pl.A_DEBUG),
                kp.rd(pl.A_CTRL),
                kp.rd(pl.A_SCR_CTRL),
            ]
        )
        en, entry, lock, _ver, dbg, ctrl, scr = (x.value for x in r)
        self.entry_reset = (entry, lock & pl.ENTRY_LOCK_BIT, lock & ~pl.ENTRY_LOCK_BIT)
        self.scr_boot = scr
        self.chk.ok(
            "CSR-ENABLE",
            (en & pl.IRQ_EN_FIELDS) == pl.IRQ_ENABLE_RESET,
            case="reset",
            e=_h(en & pl.IRQ_EN_FIELDS),
            golden=_h(pl.IRQ_ENABLE_RESET),
            rsvd=_h(en & ~pl.IRQ_EN_FIELDS),
        )
        self.chk.ok(
            "CSR-DEBUG",
            dbg == pl.DEBUG_RESET and ctrl == pl.CTRL_RESET,
            debug=_h(dbg),
            ctrl=_h(ctrl),
            golden_debug=_h(pl.DEBUG_RESET),
            golden_ctrl=_h(pl.CTRL_RESET),
            slv=[x.slv for x in r[3:6]],
        )

    async def _csr_version(self) -> None:
        v = self.plan.ver_wr
        r = await self._run(
            [
                self._raw_clear_irq(),
                kp.rd(pl.A_VERSION, raw=True),
                kp.wr(pl.A_VERSION, v),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
                kp.rd(pl.A_VERSION, raw=True),
                self._raw_clear_irq(),
            ]
        )
        before, wr, irq, after = r[1].value, r[2], r[3].value, r[4].value
        ok = (
            wr.clean
            and wr.slv == 1
            and wr.dec == 0
            and (irq & pl.IRQ_SLVERR) != 0
            and after == pl.VERSION_RESET
        )
        self.chk.ok(
            "CSR-VER",
            ok,
            wr_val=_h(v),
            wr_slv=wr.slv,
            wr_dec=wr.dec,
            wr_clean=wr.clean,
            irq_status=_h(irq),
            after=_h(after),
            golden=_h(pl.VERSION_RESET),
            control_rd=_h(before),
        )

    # ------------------------------------------------------- step 4: IRQ_STATUS walk

    async def _irq_walk(self) -> None:
        r = await self._run(
            [
                kp.arm([kp.IRQ_LINE_KMCSR], kp.ACT_CLEAR),
                kp.reseth(0),
                kp.wr(pl.A_IRQ_ENABLE, 0, raw=True),
                self._raw_clear_irq(),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
            ]
        )
        self.chk.ctrl("CSR-STATUS-CLEAN", r[4].value == 0, irq_status=_h(r[4].value))
        entries = 0
        status_set = 0
        for i, j in self.plan.walk:
            bi, bj = 1 << i, 1 << j
            ops = [
                kp.wr(pl.A_IRQ_SET, bi, raw=True),
                kp.cnt(kp.IRQ_LINE_KMCSR),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
                kp.wr(pl.A_IRQ_STATUS, pl.IRQ_FIELDS & ~bi, raw=True),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
                kp.wr(pl.A_IRQ_STATUS, 0, raw=True),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
                kp.wr(pl.A_IRQ_SET, bj, raw=True),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
                kp.wr(pl.A_IRQ_STATUS, bi, raw=True),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
                kp.wr(pl.A_IRQ_STATUS, bj, raw=True),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
            ]
            r = await self._run(ops)
            n, s_set, s_oth, s_zero, s_both, s_self, s_j = (
                r[1].value,
                r[2].value,
                r[4].value,
                r[6].value,
                r[8].value,
                r[10].value,
                r[12].value,
            )
            entries += n
            status_set += int(s_set == bi)
            self.chk.ok(
                "CSR-STATUS",
                s_set == bi
                and s_oth == bi
                and s_zero == bi
                and s_both == (bi | bj)
                and s_self == bj
                and s_j == 0,
                bit=i,
                irq=pl.IRQ_NAMES[i],
                src="irq_set",
                j=j,
                set=_h(s_set),
                w1c_other=_h(s_oth),
                zero_write=_h(s_zero),
                with_j=_h(s_both),
                w1c_self=_h(s_self),
                w1c_j=_h(s_j),
                rsvd=_h((s_set | s_oth | s_zero | s_both) & ~pl.IRQ_FIELDS),
            )
        await self._run([kp.disarm()])
        self.chk.ok(
            "CSR-ENABLE",
            entries == 0 and status_set == pl.IRQ_BITS,
            case="walk",
            e=0,
            bits=pl.IRQ_BITS,
            entries=entries,
            status_set=status_set,
        )

    # ---------------------------------------------------------- step 5: real causes

    async def _real_cause(self) -> None:
        to1 = pl.KM_SMP.value("CFG_REG", TIMEOUT=1, PREFETCH=0)
        bit = {n: 1 << pl.IRQ_NAMES.index(n) for n in pl.IRQ_NAMES}
        # Goldens: the generated key_manager_memory_map.py main:kpv past-extent
        # response (SLVERR); hw/ip/key_manager/regs/key_manager.rdl (:176 the reserved
        # span DECERR, :220-221 a ROM write completes without an error response and
        # sets ROM_WRITE_ERR); architecture.adoc "Errors and reset"
        # (a DRBG timeout completes with SLVERR and pulses the DRBG error source).
        causes = [
            ("kpv_past_extent", [kp.rd(pl.KPV_END, raw=True)], bit["AXI_SLVERR"]),
            ("reserved_span", [kp.rd(pl.ROM_END, raw=True)], bit["AXI_DECERR"]),
            ("rom_store", [kp.wr(pl.ROM_BASE, 0x5A5A_5A5A, raw=True)], bit["ROM_WRITE_ERR"]),
            (
                "drbg_timeout",
                [kp.wr(pl.A_SMP_CFG, to1, raw=True), kp.rd(pl.A_SMP_DATA, raw=True)],
                bit["AXI_SLVERR"] | bit["DRBG_ERR"],
            ),
        ]
        for name, ops, golden in causes:
            r = await self._run(
                [
                    self._raw_clear_irq(),
                    *ops,
                    kp.rd(pl.A_IRQ_STATUS, raw=True),
                    self._raw_clear_irq(),
                    kp.wr(pl.A_SMP_CFG, pl.CFG_RESET, raw=True),
                ]
            )
            irq = r[1 + len(ops)].value
            rose = [pl.IRQ_NAMES[b] for b in range(pl.IRQ_BITS) if (irq >> b) & 1]
            self.chk.ok(
                "REAL-CAUSE",
                irq == golden,
                cause=name,
                irq_status=_h(irq),
                golden=_h(golden),
                rose=rose or "none",
            )

    async def _access_info(self) -> None:
        """Log each response no register text states; grade the stated data.

        The error responses set the sticky IRQ_STATUS.AXI_SLVERR, so the step ends
        with an IRQ_STATUS clear and the IRQ_SET step starts clean.
        """
        reads = await self._run([kp.rd(a) for _, a in pl.OBS_READS], allow_unknown=True)
        slot = 0
        for (reg, _), x in zip(pl.OBS_READS, reads):
            rdata = _h(x.value) if x.known else "X"
            if reg == "VUART_STATUS":
                self._grade_vuart_status(slot)
            slot += x.op.slots
            if reg == "IRQ_SET":
                self.chk.info(
                    "KMCSR-ACCESS",
                    reg=reg,
                    op="rd",
                    rdata=rdata,
                    axi_slverr=x.slv,
                    chk="CHK-CSR-SET-READ",
                )
                self.chk.ok("CSR-SET-READ", x.known and x.value == 0, rdata=rdata, golden=_h(0))
                continue
            self.chk.info(
                "KMCSR-READ-RESP",
                reg=reg,
                axi_slverr=x.slv,
                axi_decerr=x.dec,
            )
            if reg == "VUART_STATUS":
                continue
            if reg in pl.RESET_READS:
                golden = pl.RESET_READS[reg]
                self.chk.ok(
                    "KMCSR-RESET-READ",
                    x.known and x.value == golden,
                    reg=reg,
                    rdata=rdata,
                    golden=_h(golden),
                )
            else:
                self.chk.info("KMCSR-ACCESS", reg=reg, op="rd", rdata=rdata)
        for reg, a in pl.OBS_RO_WRITES:
            before = (await self._run([kp.rd(a, raw=True)]))[0].value
            wr_val = ~before & pl.WORD_MASK
            if wr_val == pl.SOFT_RST_CODE:
                raise AssertionError(f"{reg}: the complement equals the SOFT_RST_CODE")
            wr, rd, _twin_wr, twin, _clr = await self._run(
                [
                    kp.wr(a, wr_val),
                    kp.rd(a, raw=True),
                    kp.wr(pl.A_SOFT_RST, wr_val, raw=True),
                    kp.rd(pl.A_SOFT_RST, raw=True),
                    kp.wr(pl.A_SOFT_RST, 0, raw=True),
                ]
            )
            self.chk.ctrl(
                "CSR-RO-WR",
                wr.flags_known and twin.value == wr_val,
                reg=reg,
                wr_val=_h(wr_val),
                axi_slverr=wr.slv,
                twin_soft_rst_code=_h(twin.value),
            )
            self.chk.info(
                "KMCSR-ACCESS",
                reg=reg,
                op="wr",
                before=_h(before),
                rdata=_h(rd.value),
                axi_slverr=wr.slv,
                chk="CHK-CSR-RO",
            )
            self.chk.ok(
                "CSR-RO",
                rd.value == before,
                reg=reg,
                wr_val=_h(wr_val),
                rdata=_h(rd.value),
                golden=_h(before),
            )
        await self._ro_sweep()
        await self._tb_writes()
        await self._subword()
        await self._run([self._raw_clear_irq()])

    async def _ro_sweep(self) -> None:
        """Write the complement to each other read-only word; each readback is unchanged."""
        for i in range(0, len(pl.RO_SWEEP), pl.RO_BATCH):
            batch = pl.RO_SWEEP[i : i + pl.RO_BATCH]
            pre = await self._run([kp.rd(a, raw=True) for _, a in batch])
            before = [r.value for r in pre]
            wr_vals = [~b & pl.WORD_MASK for b in before]
            ops = []
            for (_, a), v in zip(batch, wr_vals, strict=True):
                ops += [kp.wr(a, v), kp.rd(a, raw=True)]
            twin_val = next(v for v in reversed(wr_vals) if v != pl.SOFT_RST_CODE)
            ops += [
                kp.wr(pl.A_SOFT_RST, twin_val, raw=True),
                kp.rd(pl.A_SOFT_RST, raw=True),
                kp.wr(pl.A_SOFT_RST, 0, raw=True),
            ]
            res = await self._run(ops)
            wrs, rds = res[0 : 2 * len(batch) : 2], res[1 : 2 * len(batch) : 2]
            self.chk.ctrl(
                "CSR-RO-SWEEP-WR",
                all(w.flags_known for w in wrs) and res[-2].value == twin_val,
                first=batch[0][0],
                regs=len(batch),
                twin_soft_rst_code=_h(res[-2].value),
            )
            for (reg, _), b, v, w, r in zip(batch, before, wr_vals, wrs, rds, strict=True):
                self.chk.info(
                    "KMCSR-ACCESS",
                    reg=reg,
                    op="wr",
                    axi_slverr=w.slv,
                    axi_decerr=w.dec,
                    chk="CHK-CSR-RO-SWEEP",
                )
                self.chk.ok(
                    "CSR-RO-SWEEP",
                    r.known and r.value == b,
                    reg=reg,
                    wr_val=_h(v),
                    rdata=_h(r.value),
                    golden=_h(b),
                )

    async def _subword(self) -> None:
        """Sub-word stores: the response and the value are ones AXI allows; values logged.

        No KM register text states how a sub-word store lands. AXI lets the
        slave merge the strobed lanes, write the whole bus word, or answer an
        error (``kp.stb_outcomes``); the whole word is the W data the tb write
        capture observed for the store, and a store whose write was not observed
        fails. The exact value is an INFO line.
        """
        cases = [("IRQ_ENABLE", pl.A_IRQ_ENABLE, pl.IRQ_EN_FIELDS, c) for c in pl.SUBWORD_ALL]
        cases += [
            ("SCRAMBLER_CTRL", pl.A_SCR_CTRL, pl.SCR_CTRL_FIELDS, c) for c in pl.SUBWORD_SCR_CTRL
        ]
        cases += [("RECOVERABLE_ERR", pl.A_RECOV, pl.RECOV_FIELDS, c) for c in pl.SUBWORD_RECOV]
        await self._run([self._raw_clear_irq()])
        live = 0
        for reg, a, fields, (off, size, val) in cases:
            before, st, after = await self._run(
                [
                    kp.rd(a, raw=True),
                    kp.stb(a + off, val, size),
                    kp.rd(a, raw=True),
                ]
            )
            live += self._grade_store(reg, off, size, val, fields, before, st, after)
        await self._run([kp.wr(pl.A_IRQ_ENABLE, 0, raw=True)])
        set_fields = pl.IRQ_FIELDS & ~(pl.IRQ_SLVERR | pl.IRQ_DECERR)
        for off, size, val in pl.SUBWORD_IRQ_SET:
            _clr, st, after = await self._run(
                [
                    self._raw_clear_irq(),
                    kp.stb(pl.A_IRQ_SET + off, val, size),
                    kp.rd(pl.A_IRQ_STATUS, raw=True),
                ]
            )
            live += self._grade_store("IRQ_SET", off, size, val, set_fields, None, st, after)
        self.chk.ctrl("KMCSR-SUBWORD-LIVE", live > 0, stores_that_must_change=live)
        await self._run([kp.wr(pl.A_RECOV, pl.RECOV_FIELDS, raw=True)])
        for off, size, val in pl.SUBWORD_RECOV_SET:
            before, st, after = await self._run(
                [
                    kp.rd(pl.A_RECOV, raw=True),
                    kp.stb(pl.A_RECOV + off, val, size),
                    kp.rd(pl.A_RECOV, raw=True),
                ]
            )
            self.chk.ctrl(
                "KMCSR-SUBWORD-SET",
                before.known and before.value & pl.RECOV_FIELDS == pl.RECOV_FIELDS,
                reg="RECOVERABLE_ERR",
                offset=off,
                before=_h(before.value),
            )
            self._grade_store("RECOVERABLE_ERR", off, size, val, pl.RECOV_FIELDS, before, st, after)
        await self._run([kp.wr(pl.A_RECOV, 0, raw=True)])
        await self._subword_irq()

    async def _subword_irq(self) -> None:
        """IRQ_STATUS and IRQ_SET stores with data 1 on the unstrobed lanes.

        IRQ_STATUS (``km_csr.rdl`` IRQ_STATUS, every field "Sticky, write 1 to
        clear"): each store is preset through IRQ_SET with the bits whose data is
        0 and has the data-1 bits clear, so the lanes-merged outcome leaves the
        preset. IRQ_SET (``km_csr.rdl`` IRQ_SET, RSVD [31:12] ``sw = w, hw = na``):
        a lane-1 store carries only RSVD bits on its strobed lane, so the
        lanes-merged outcome sets no graded IRQ_STATUS bit. The whole-word
        outcome of each store is computed from the observed W data (``woclr``,
        ``set``) and also allowed. AXI_SLVERR and AXI_DECERR are the POKE report
        bits and are not graded.
        """
        f = pl.IRQ_GRADED
        for off, size, val, preset in pl.SUBWORD_IRQ_STATUS:
            _clr, _set, before, st, after = await self._run(
                [
                    self._raw_clear_irq(),
                    kp.wr(pl.A_IRQ_SET, preset, raw=True),
                    kp.rd(pl.A_IRQ_STATUS, raw=True),
                    kp.stb(pl.A_IRQ_STATUS + off, val, size),
                    kp.rd(pl.A_IRQ_STATUS, raw=True),
                ]
            )
            self._grade_fixed(
                "KMCSR-SUBWORD-STICKY",
                "IRQ_STATUS",
                f"stb{off}/{size}/{_h(val)}",
                st,
                after,
                preset,
                f,
                store=True,
                before=before,
                expect_before=preset,
                whole="woclr",
            )
        off, size, val = pl.SUBWORD_IRQ_SET_ERR
        _clr, before, st, after = await self._run(
            [
                self._raw_clear_irq(),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
                kp.stb(pl.A_IRQ_SET + off, val, size),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
            ]
        )
        self._grade_fixed(
            "KMCSR-SUBWORD-STICKY",
            "IRQ_SET",
            f"stb{off}/{size}/{_h(val)}",
            st,
            after,
            0,
            f,
            store=True,
            resp=False,
            before=before,
            expect_before=0,
            whole="set",
        )
        self.chk.info(
            "KMCSR-SUBWORD-STICKY",
            reg="IRQ_SET",
            offset=off,
            size=size,
            err_bits=_h(after.value & (pl.IRQ_SLVERR | pl.IRQ_DECERR)),
            st_slv=st.slv if st.flags_known else "X",
            st_dec=st.dec if st.flags_known else "X",
        )
        await self._run([self._raw_clear_irq()])

    async def _subword_otp(self) -> None:
        """OTP_CHANGE_STATUS, OTP_READ_LOCK and OTP_READ_LOCK_COLD stores.

        OTP_CHANGE_STATUS (``km_csr.rdl``: "Sticky, write 1 to clear"; RSVD
        [31:9] ``sw = r``) is cleared first, so a halfword store to lanes 2 and
        3 with ones on lanes 0 and 1 leaves 0 in every outcome AXI allows.
        The read locks (``km_csr.rdl`` OTP_READ_LOCK, OTP_READ_LOCK_COLD:
        "Write 1 to set; writing 0 has no effect"; ``onwrite = woset``; RSVD
        [31:9] ``sw = r``) are set in full first. A byte store of 0xFF to lane 0
        and then to lane 1 puts ones on the other, unstrobed lane, a write of 1
        over a set bit, so every outcome reads every field set. The locks hold
        until a warm or a cold reset, so this step runs last.
        """
        f = pl.OTP_CHANGE_FIELDS
        _clr, before, st, after = await self._run(
            [
                kp.wr(pl.A_OTP_CHANGE, f, raw=True),
                kp.rd(pl.A_OTP_CHANGE, raw=True),
                kp.stb(pl.A_OTP_CHANGE + 2, 0xFFFF, 2),
                kp.rd(pl.A_OTP_CHANGE, raw=True),
            ]
        )
        self._grade_fixed(
            "KMCSR-SUBWORD-STICKY",
            "OTP_CHANGE_STATUS",
            "stb2/2/0x0000ffff",
            st,
            after,
            0,
            f,
            store=True,
            before=before,
            expect_before=0,
        )
        for reg, a, fields in (
            ("OTP_READ_LOCK", pl.A_OTP_LOCK, pl.OTP_LOCK_FIELDS),
            ("OTP_READ_LOCK_COLD", pl.A_OTP_LOCK_COLD, pl.OTP_COLD_FIELDS),
        ):
            ops = [kp.wr(a, fields, raw=True), kp.rd(a, raw=True)]
            for lane in (0, 1):
                ops += [kp.stb(a + lane, 0xFF, 1), kp.rd(a, raw=True)]
            r = await self._run(ops)
            for k, lane in enumerate((0, 1)):
                self._grade_fixed(
                    "KMCSR-SUBWORD-STICKY",
                    reg,
                    f"stb{lane}/1/0x000000ff",
                    r[2 + 2 * k],
                    r[3 + 2 * k],
                    fields,
                    fields,
                    store=True,
                    before=r[1 + 2 * k],
                    expect_before=fields,
                )

    def _grade_fixed(
        self,
        chk: str,
        reg: str,
        step: str,
        acc,
        after,
        expect: int,
        fields: int,
        *,
        store: bool,
        resp: bool = True,
        before=None,
        expect_before: int | None = None,
        whole: str | None = None,
        self_clear: int = 0,
    ) -> None:
        """One access graded against ``expect`` and, for a store, its whole-word outcome.

        A full-word write answers OKAY. A sub-word store never answers DECERR;
        SLVERR with no change gives ``expect`` too. ``resp`` False leaves the
        response ungraded. ``before`` is the read before the access and must
        give ``expect_before``.

        ``expect`` is the lanes-merged value. AMBA AXI (IHI 0022 Issue H.c, Part
        B, B1.1, "Write strobes") also lets the slave write the whole bus word.
        A store whose whole-word value depends on the non-strobed lanes names
        the RDL action of its fields in ``whole`` (``rw``, ``woclr``, or ``set``
        for a write-one-to-set register graded on its target), and that value is
        computed from the observed W data and also allowed. The W data must be
        observed, with the store data on its strobed lanes, or the grade fails.
        ``self_clear`` names field bits the hardware clears after a write of 1,
        so both values of those bits are allowed in the whole-word outcome.

        On each strobed lane the W data of a sub-word store carries the stored
        unit (AXI write strobes; RISC-V SB/SH store the low bytes of rs2), so
        CTRL-KMCSR-STORE-WDATA requires the strobed lanes of the W data the tb
        write capture observed to equal it. No spec text states the
        non-strobed lanes, so they are logged on INFO-KMCSR-STORE-WDATA-LANES,
        not graded.
        """
        if store:
            addr, data = acc.op.words[1], acc.op.words[2]
            size = (acc.op.words[0] >> 16) & 0xFFFF
            bus = self._store_wdata(acc, reg, step)
        known = after.known and acc.flags_known and (before is None or before.known)
        slv, dec = (acc.slv, acc.dec) if acc.flags_known else (None, None)
        resp_ok = not resp or (dec == 0 and (store or slv == 0))
        pre_ok = before is None or before.value & fields == expect_before
        got = after.value & fields
        allowed = {expect}
        extra = {} if before is None else {"before": _h(before.value & fields)}
        if store and whole is not None:
            b = before.value
            w = kp.stb_outcomes(b, addr, size, data, pl.WORD_MASK, bus)[1]
            wv = None if w is None else _whole_value(whole, b, w) & fields
            if wv is None:
                known = False
            else:
                allowed |= {wv, wv & ~self_clear}
            extra["whole_word"] = _h(wv)
        self.chk.ok(
            chk,
            known and resp_ok and pre_ok and got in allowed,
            reg=reg,
            step=step,
            **extra,
            slverr=slv,
            decerr=dec,
            rdata=_h(got),
            golden=_h(expect),
        )

    def _store_wdata(self, acc, reg: str, step: str) -> int | None:
        """CTRL-KMCSR-STORE-WDATA and INFO-KMCSR-STORE-WDATA-LANES for one store.

        Returns the observed W data, or None when the tb write capture saw none.
        """
        addr, data = acc.op.words[1], acc.op.words[2]
        size = (acc.op.words[0] >> 16) & 0xFFFF
        unit = data & ((1 << (8 * size)) - 1)
        shift = 8 * (addr & 3)
        lanes = ((1 << (8 * size)) - 1) << shift
        bus = self.poke.bus_word(acc)
        self.chk.ctrl(
            "KMCSR-STORE-WDATA",
            bus is not None and bus & lanes == unit << shift,
            reg=reg,
            step=step,
            offset=addr & 3,
            size=size,
            w_strobed=_h(None if bus is None else bus & lanes),
            unit=_h(unit << shift),
        )
        self.chk.info(
            "KMCSR-STORE-WDATA-LANES",
            reg=reg,
            step=step,
            offset=addr & 3,
            size=size,
            w_data=_h(bus),
            other_lanes=_h(None if bus is None else bus & ~lanes & pl.WORD_MASK),
        )
        return bus

    def _grade_store(self, reg, off, size, val, fields, before, st, after) -> int:
        """CHK-KMCSR-SUBWORD on one store: an AXI-allowed outcome; INFO the exact value.

        ``before`` None is the W1S IRQ_SET store, graded on IRQ_STATUS from 0.
        Returns 1 when the allowed set excludes the unchanged value.
        """
        b = 0 if before is None else before.value & fields
        bus = self.poke.bus_word(st)
        merged, full = kp.stb_outcomes(b, off, size, val, fields, bus)
        got = after.value & fields
        known = after.known and (before is None or before.known) and st.flags_known
        slv, dec = (st.slv, st.dec) if known else (None, None)
        allowed = tuple(v for v in ((b, merged, full) if slv else (merged, full)) if v is not None)
        self.chk.ok(
            "KMCSR-SUBWORD",
            known and full is not None and not dec and got in allowed,
            reg=reg,
            offset=off,
            size=size,
            w_data=_h(bus),
            slverr=slv,
            decerr=dec,
            allowed=",".join(_h(v) for v in allowed),
            rdata=_h(got),
        )
        self.chk.info(
            "KMCSR-SUBWORD",
            reg=reg,
            offset=off,
            size=size,
            before=_h(b),
            rdata=_h(after.value),
            lanes_merged=_h(merged),
            whole_word=_h(full),
            chk="CHK-KMCSR-SUBWORD",
        )
        return int(b not in allowed)

    async def _tb_writes(self) -> None:
        """Write the software testbench words and VUART_TX; log the hardware-written ones."""
        p = self.plan
        tx_wr = p.vuart_byte | pl.VUART_TX_RSVD | pl.VUART_TX_VALID
        cells = [(reg, a, p.tb_values[reg]) for reg, a in pl.TB_RW]
        cells.append(("VUART_TX", pl.A_VUART_TX, tx_wr))
        hw = [(reg, a, p.tb_values[reg]) for reg, a in pl.TB_HW]
        ops = []
        for _, a, v in cells + hw:
            ops += [kp.wr(a, v), kp.rd(a, raw=True)]
        res = await self._run(ops)
        wrs, rds = res[0::2], res[1::2]
        golden = {reg: v for reg, _, v in cells} | {"VUART_TX": p.vuart_byte}
        resets = {reg: pl.KM_CSR.reset(f"{reg}_REG") for reg, _, _ in cells}
        self.chk.ctrl(
            "KMCSR-TB-WR",
            all(w.flags_known for w in wrs)
            and all(golden[reg] != resets[reg] for reg, _, _ in cells),
            regs=len(cells) + len(hw),
        )
        for (reg, _, v), r in zip(cells, rds[: len(cells)], strict=True):
            self.chk.ok(
                "KMCSR-TB-WR",
                r.known and r.value == golden[reg],
                reg=reg,
                wr_val=_h(v),
                rdata=_h(r.value),
                golden=_h(golden[reg]),
            )
        for (reg, _, v), r in zip(hw, rds[len(cells) :], strict=True):
            self.chk.info(
                "KMCSR-TB-HW",
                reg=reg,
                wr_val=_h(v),
                rdata=_h(r.value) if r.known else "X",
            )
        await self._tb_toggle()

    async def _tb_toggle(self) -> None:
        """Write the complement of each drawn software testbench word, then the value.

        TB_RESULT, TB_SIGNATURE, TB_ERRCODE, TB_SUBTEST and TB_CMD_ARG
        (``km_csr.rdl``, one field each, ``sw = rw, hw = r``) read back each
        value written. VUART_TX (``km_csr.rdl`` VUART_TX: TX_BYTE ``sw = rw``;
        RSVD0 [30:8] ``sw = r``; DATA_VALID "cleared by hardware after one
        cycle") reads back the byte alone after writes of the complement byte,
        the byte and the byte with bit 7 set, all with DATA_VALID 0. A byte
        store of that last byte to lane 0 then puts bit 7 on the unstrobed lane
        3 (DATA_VALID): lanes merged, whole word written (one DATA_VALID pulse)
        and SLVERR with no change all read back the same byte.
        """
        p = self.plan
        cells = [(reg, a, ~p.tb_values[reg] & pl.WORD_MASK) for reg, a in pl.TB_RW]
        cells += [(reg, a, p.tb_values[reg]) for reg, a in pl.TB_RW]
        b = p.vuart_byte
        top = b | (1 << (pl.VUART_TX_BYTE.bit_length() - 1))
        cells += [("VUART_TX", pl.A_VUART_TX, v) for v in (~b & pl.VUART_TX_BYTE, b, top)]
        ops = []
        for _, a, v in cells:
            ops += [kp.wr(a, v), kp.rd(a, raw=True)]
        ops += [kp.stb(pl.A_VUART_TX, top, 1), kp.rd(pl.A_VUART_TX, raw=True)]
        r = await self._run(ops)
        for k, (reg, _, v) in enumerate(cells):
            self._grade_fixed(
                "KMCSR-TB-TOGGLE",
                reg,
                f"wr{_h(v)}",
                r[2 * k],
                r[2 * k + 1],
                v,
                pl.WORD_MASK,
                store=False,
            )
        self._grade_fixed(
            "KMCSR-TB-TOGGLE",
            "VUART_TX",
            f"stb0/1/{_h(top)}",
            r[-2],
            r[-1],
            top,
            pl.WORD_MASK,
            store=True,
            before=r[-3],
            expect_before=top,
        )

    def _grade_vuart_status(self, slot: int) -> None:
        """Grade each VUART_STATUS field of result slot ``slot``.

        ``hw/ip/key_manager/regs/km_csr.rdl:955-994``: TX_READY [0] reset 1 ("always 1
        in simulation"), RX_VALID [1] reset 0 (no RX data is offered in this leaf),
        RSVD [31:3] reset 0. PRINT_ENABLE [2] has no storage and is "Set by testbench"
        (km_csr.rdl:980); ``tb_top`` drives it to 1 with ``+VUART_PRINT``, else 0, and
        that drive is its golden. One testlist entry runs at each drive. Each bit of the
        stored word is read on its own, so a field with an unknown bit logs ``X`` and
        fails by name.
        """
        probe = cocotb.top.km_sram_probe_o
        lsb = 32 * kp.slot_words(slot)[0]
        value = known = 0
        for b in range(32):
            try:
                bit = (self.rd(probe, 1 << (lsb + b)) >> lsb) & (1 << b)
            except AssertionError:
                continue
            known |= 1 << b
            value |= bit
        driven = int("VUART_PRINT" in cocotb.plusargs)
        self.chk.info("KMCSR-VUART-DRIVE", print_enable=driven)
        for name, mask, lsb_f, reset in pl.VUART_STATUS_FIELDS:
            field_known = known & mask == mask
            got = (value & mask) >> lsb_f
            tb_drive = name.upper() == "PRINT_ENABLE"
            golden = driven if tb_drive else reset
            extra = {"driven": driven} if tb_drive else {}
            self.chk.ok(
                "KMCSR-VUART-STATUS",
                field_known and got == golden,
                field=name,
                value=(got if mask >> lsb_f == 1 else _h(got)) if field_known else "X",
                golden=golden if mask >> lsb_f == 1 else _h(golden),
                **extra,
                known_mask=_h(known),
                rdata=_h(value),
            )

    # ---------------------------------------------------------- step 6: IRQ_SET masks

    async def _irq_set_masks(self) -> None:
        for m in self.plan.set_masks:
            r = await self._run(
                [
                    kp.wr(pl.A_IRQ_SET, m, raw=True),
                    kp.rd(pl.A_IRQ_STATUS, raw=True),
                    self._raw_clear_irq(),
                    kp.rd(pl.A_IRQ_STATUS, raw=True),
                ]
            )
            st = r[1].value
            self.chk.ok(
                "CSR-SET",
                st == m,
                mask=_h(m),
                status=_h(st),
                rsvd=_h(st & ~pl.IRQ_FIELDS),
                after_clear=_h(r[3].value),
            )
        m = self.plan.set_masks[0] & ~(pl.IRQ_SLVERR | pl.IRQ_DECERR) or pl.IRQ_ROM_PARITY
        r = await self._run(
            [
                kp.wr(pl.A_IRQ_SET, m | pl.SET_RSVD, raw=True),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
                self._raw_clear_irq(),
                kp.wr(pl.A_IRQ_SET, 0, raw=True),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
            ]
        )
        st, st_zero = r[1].value, r[4].value
        self.chk.ok(
            "CSR-SET-RSVD",
            r[1].known and r[4].known and st == m and st_zero == 0,
            mask=_h(m),
            rsvd=_h(pl.SET_RSVD),
            status=_h(st),
            after_zero=_h(st_zero),
        )

    # ------------------------------------------------------ step 7: enable aggregate

    def _case_ops(self, c) -> list[kp.PokeOp]:
        line = kp.IRQ_LINE_KMCSR
        head = [kp.reseth(0)]
        # The count read last, after the enable and status clears, shows that no
        # entry came after the graded count read.
        tail = [
            kp.wr(pl.A_IRQ_ENABLE, 0, raw=True),
            self._raw_clear_irq(),
            kp.rd(pl.A_IRQ_STATUS, raw=True),
            kp.cnt(line),
        ]
        if c.kind == "d":
            body = [
                kp.wr(pl.A_IRQ_ENABLE, 0, raw=True),
                kp.wr(pl.A_IRQ_SET, c.s, raw=True),
                kp.delay(_DELAY_OPS),
                kp.cnt(line),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
                kp.wr(pl.A_IRQ_ENABLE, c.e, raw=True),
                kp.delay(_DELAY_OPS),
                kp.cnt(line),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
            ]
        else:
            body = [
                kp.wr(pl.A_IRQ_ENABLE, c.e, raw=True),
                kp.rd(pl.A_IRQ_ENABLE, raw=True),
                kp.wr(pl.A_IRQ_SET, c.s, raw=True),
                kp.delay(_DELAY_OPS),
                kp.cnt(line),
                kp.rd(pl.A_IRQ_STATUS, raw=True),
            ]
        return head + body + tail

    def _grade_case(self, c, res) -> None:
        vals = [x.value for x in res if x.op.code in (kp.OP_CNT, kp.OP_RD)]
        if c.kind == "d":
            n0, st0, n1, st1 = vals[0], vals[1], vals[2], vals[3]
            want = c.s & ~c.e
            final = vals[-1]
            ok = n0 == 0 and st0 == c.s and n1 == 1 and st1 == want and final == n1
            self.chk.ok(
                "CSR-ENABLE",
                ok,
                case="d",
                e=_h(c.e),
                s=_h(c.s),
                entries_masked=n0,
                status_masked=_h(st0),
                entries=n1,
                status=_h(st1),
                golden_status=_h(want),
                masked_set=int(st0 == c.s),
                entries_final=final,
            )
            self.cell_entries["d"] = n1
            return
        en, n, st = vals[0], vals[1], vals[2]
        # The E write is shown to land before the case is graded.
        self.chk.ctrl("CSR-ENABLE-E", en == c.e, case=c.kind, e=_h(c.e), readback=_h(en))
        if c.kind == "c":
            want_n, want_st = 1, c.s & ~c.e
        else:
            want_n, want_st = 0, c.s
        final = vals[-1]
        self.chk.ok(
            "CSR-ENABLE",
            n == want_n and st == want_st and final == want_n,
            case=c.kind,
            src=c.src if c.kind == "c" else "-",
            e=_h(c.e),
            s=_h(c.s),
            entries=n,
            status=_h(st),
            golden_status=_h(want_st),
            masked_set=int((st & c.s & ~c.e) == (c.s & ~c.e)),
            entries_final=final,
        )
        if c.kind == "c":
            self.cell_entries.setdefault("c", {})[c.src] = n
        else:
            self.cell_entries[c.kind] = n

    async def _irq_enable_cases(self) -> None:
        self.cell_entries: dict = {}
        p = self.plan
        cases = []
        for kind in p.en_order:
            cases += p.en_c if kind == "c" else [{"a": p.en_a, "b": p.en_b, "d": p.en_d}[kind]]
        items = [([kp.arm([kp.IRQ_LINE_KMCSR], kp.ACT_CLEAR)], lambda _r: None)]
        for c in cases:
            items.append((self._case_ops(c), lambda res, c=c: self._grade_case(c, res)))
        items.append(([kp.disarm()], lambda _r: None))
        await self._run_items(items)
        srcs = self.cell_entries.get("c", {})
        self.chk.ctrl(
            "CSR-ENABLE-TWIN",
            len(srcs) == pl.IRQ_BITS and all(n == 1 for n in srcs.values()),
            sources_entered=sum(1 for n in srcs.values() if n == 1),
            e0_entries=self.cell_entries.get("a"),
        )

    # ------------------------------------------------------- step 8: scrambler regs

    async def _scrambler(self) -> None:
        k, k2 = self.plan.scr_k, self.plan.scr_k2
        r = await self._run(
            [
                kp.rd(pl.A_SCR_CTRL),
                kp.wr(pl.A_SCR_KEY, k),
                kp.rd(pl.A_SCR_KEY),
                kp.wr(pl.A_SCR_KEY, k2),
                kp.rd(pl.A_SCR_KEY),
            ]
        )
        ctrl = r[0].value
        f = pl.SCR_CTRL_FIELDS
        self.chk.ok(
            "CSR-SCR",
            (ctrl & f) == pl.SCR_CTRL_RESET
            and (self.scr_boot & f) == pl.SCR_CTRL_RESET
            and r[2].value == k
            and r[4].value == k2,
            ctrl_rd=_h(ctrl & f),
            ctrl_boot_rd=_h(self.scr_boot & f),
            rsvd=_h((ctrl | self.scr_boot) & ~f),
            key_match=r[2].value == k,
            key2_match=r[4].value == k2,
            key_sha=word_digest([k]),
            key2_sha=word_digest([k2]),
        )

    # ---------------------------------------------------------- step 9: IRQ entry

    async def _irq_entry(self) -> None:
        p = self.plan
        r = await self._run(
            [
                kp.wr(pl.A_ENTRY, p.entry_aligned),
                kp.rd(pl.A_ENTRY),
                kp.wr(pl.A_ENTRY, p.entry_unaligned),
                kp.rd(pl.A_ENTRY),
                kp.wr(pl.A_ENTRY, pl.WORD_MASK),
                kp.rd(pl.A_ENTRY),
                kp.wr(pl.A_ENTRY_LOCK, pl.ENTRY_LOCK_BIT),
                kp.rd(pl.A_ENTRY_LOCK),
                kp.wr(pl.A_ENTRY, p.entry_v2),
                kp.rd(pl.A_ENTRY),
                kp.wr(pl.A_ENTRY_LOCK, 0),
                kp.rd(pl.A_ENTRY_LOCK),
            ]
        )
        self.entry_res = [x.value for x in r[1::2]]

    async def _w1s_zero(self) -> None:
        """A write of 0 to each write-one-to-set field while it reads 0."""
        regs = (
            ("BOOT_STATUS", pl.A_BOOT, pl.CBD_BIT),
            ("SRAM_EXEC_MODE", pl.A_EXEC_MODE, pl.EXEC_EN_BIT),
            ("IRQ_ENTRY_LOCK", pl.A_ENTRY_LOCK, pl.ENTRY_LOCK_BIT),
        )
        ops: list[kp.PokeOp] = []
        for _n, a, _b in regs:
            ops += [kp.rd(a), kp.wr(a, 0), kp.rd(a)]
        r = await self._run(ops)
        for i, (name, _a, bit) in enumerate(regs):
            pre, wr, post = r[3 * i : 3 * i + 3]
            self.chk.ctrl(
                "CSR-W1S-ZERO-PRE", pre.known and not pre.value & bit, reg=name, pre=_h(pre.value)
            )
            self.chk.ok(
                "CSR-W1S-ZERO",
                wr.flags_known
                and (wr.slv, wr.dec) == (0, 0)
                and post.known
                and not post.value & bit,
                reg=name,
                after=_h(post.value & bit),
                wr_slv=wr.slv if wr.flags_known else "X",
                wr_dec=wr.dec if wr.flags_known else "X",
            )

    async def _w1s_lane(self) -> None:
        """A byte store to lane 1 of a set write-one-to-set field: lane 0 is not strobed.

        Every outcome AXI allows (lanes merged, whole word written, or SLVERR with
        the register unchanged) keeps the bit at 1: a write of 0 to a write-one-to-set
        bit has no effect. CTRL-KMCSR-STORE-WDATA grades the strobed lane of the
        observed W data.
        """
        r = await self._run(
            [
                kp.wr(pl.A_BOOT, pl.CBD_BIT),
                kp.rd(pl.A_BOOT),
                kp.stb(pl.A_BOOT + 1, 0x01, 1),
                kp.rd(pl.A_BOOT),
                kp.rd(pl.A_ENTRY_LOCK),
                kp.stb(pl.A_ENTRY_LOCK + 1, 0x01, 1),
                kp.rd(pl.A_ENTRY_LOCK),
            ]
        )
        for name, bit, pre, st, post in (
            ("BOOT_STATUS", pl.CBD_BIT, r[1], r[2], r[3]),
            ("IRQ_ENTRY_LOCK", pl.ENTRY_LOCK_BIT, r[4], r[5], r[6]),
        ):
            self.chk.ctrl(
                "CSR-W1S-LANE-SET", pre.known and bool(pre.value & bit), reg=name, pre=_h(pre.value)
            )
            bus = self._store_wdata(st, name, "w1s-lane")
            self.chk.ok(
                "CSR-W1S-LANE",
                st.flags_known and st.dec == 0 and post.known and bool(post.value & bit),
                reg=name,
                lane_mask=_h(kp.stb_lane_mask(1, 1)),
                w_data=_h(bus),
                after=_h(post.value & bit),
                st_slv=st.slv if st.flags_known else "X",
                st_dec=st.dec if st.flags_known else "X",
            )

    # ------------------------------------------------- KM-side mailbox sticky status

    @staticmethod
    def _sticky_ops(bit: int) -> list[kp.PokeOp]:
        """KM_STATUS read, write of 0, read, write of ``bit``, read."""
        a = pl.A_MBOX_KM_STATUS
        return [kp.rd(a), kp.wr(a, 0), kp.rd(a), kp.wr(a, bit), kp.rd(a)]

    def _grade_sticky(self, name: str, bit: int, r) -> None:
        set_rd, wr0, kept_rd, w1c, clr_rd = r
        self.chk.ok(
            "KMCSR-MBOX-STICKY",
            all(x.known for x in (set_rd, kept_rd, clr_rd))
            and wr0.flags_known
            and w1c.flags_known
            and (wr0.slv, wr0.dec, w1c.slv, w1c.dec) == (0, 0, 0, 0)
            and bool(set_rd.value & bit)
            and bool(kept_rd.value & bit)
            and not clr_rd.value & bit,
            field=name,
            after_set=_h(set_rd.value & bit),
            after_w0=_h(kept_rd.value & bit),
            after_w1c=_h(clr_rd.value & bit),
        )

    async def _mbox_sticky(self) -> None:
        """KM_STATUS sticky overflow and underflow bits, from the KM side.

        Each bit is set by its real cause, kept by a write of 0 and cleared by a
        write of 1 (``km_mailbox_km.rdl`` STATUS: sticky, write 1 to clear). A
        byte store to lane 3 with every sticky bit clear keeps them 0 in every
        outcome AXI allows, whatever W data the unstrobed lanes carry;
        CTRL-KMCSR-STORE-WDATA grades the strobed lane of the observed W data.
        The host side
        uses ``s_axi`` only.
        """
        a = pl.A_MBOX_KM_STATUS
        r = await self._run([kp.rd(a), kp.stb(a + 3, 0xF0, 1), kp.rd(a)])
        bus = self._store_wdata(r[1], "KM_STATUS", "mbox-lane")
        self.chk.ok(
            "KMCSR-MBOX-LANE",
            r[0].known
            and r[2].known
            and r[1].flags_known
            and r[1].dec == 0
            and not (r[0].value | r[2].value) & pl.MBOX_KM_STICKY,
            before=_h(r[0].value & pl.MBOX_KM_STICKY),
            after=_h(r[2].value & pl.MBOX_KM_STICKY),
            w_data=_h(bus),
            st_slv=r[1].slv if r[1].flags_known else "X",
        )

        # Inbound: the host writes one word past the depth while the image polls.
        ops = [
            kp.sync(),
            kp.poll(a, pl.MBOX_KM_IN_OVF, pl.MBOX_KM_IN_OVF, _MBOX_POLL_LOADS),
            *self._sticky_ops(pl.MBOX_KM_IN_OVF),
            kp.rdblk(pl.A_MBOX_KM_RDATA, pl.MBOX_DEPTH, 0),
            kp.rd(pl.A_MBOX_KM_RDATA),
            *self._sticky_ops(pl.MBOX_KM_IN_UFL),
        ]
        h = await self.poke.post(ops)
        await self.poke.wait(h, (kp.ST_SYNC,))
        await self.poke.reply_sync(h)
        host_resp = []
        for i, w in enumerate(pl.MBOX_IN_WORDS):
            host_resp.append(
                await self.poke.mbox.write_data_raw(w, expect_error=i == pl.MBOX_DEPTH)
            )
        await self.poke.wait(h)
        r = self.poke.results(h)
        poll = r[1]
        self.chk.ctrl(
            "KMCSR-MBOX-IN-OVF-SEEN",
            poll.known and bool(poll.data[0] & pl.MBOX_KM_IN_OVF),
            status=_h(poll.data[0]),
            loads=poll.data[1],
        )
        self._grade_sticky("INBOUND_OVERFLOW", pl.MBOX_KM_IN_OVF, r[2:7])
        drained = list(r[7].data)
        ufl_rd = r[8]
        self._grade_sticky("INBOUND_UNDERFLOW", pl.MBOX_KM_IN_UFL, r[9:14])

        # Outbound: the KM writes one word past the depth with each overflow
        # response setting (km_mailbox_km.rdl CTRL.OUTBOUND_OVERFLOW_RESP: 0 =
        # SLVERR, the reset value, 1 = OKAY).
        w = pl.A_MBOX_KM_WDATA
        c = pl.A_MBOX_KM_CTRL
        out = pl.MBOX_OUT_WORDS
        ops = [kp.wr(w, x) for x in out[: pl.MBOX_DEPTH + 1]]
        ops += [kp.wr(c, pl.MBOX_KM_OVF_RESP), kp.rd(c), kp.wr(w, out[-1])]
        ops += [kp.wr(c, 0), kp.rd(c), *self._sticky_ops(pl.MBOX_KM_OUT_OVF)]
        r = await self._run(ops)
        n = pl.MBOX_DEPTH
        fill_ok = all(x.flags_known and (x.slv, x.dec) == (0, 0) for x in r[:n])
        ovf0, ctrl1, ovf1, ctrl0 = r[n], r[n + 2], r[n + 3], r[n + 5]
        self._grade_sticky("OUTBOUND_OVERFLOW", pl.MBOX_KM_OUT_OVF, r[n + 6 : n + 11])

        # The host drains the outbound FIFO and reads it once more while it is empty.
        got = []
        for _ in range(n):
            resp, data = await self.poke.mbox.read_data_raw()
            got.append((resp, data))
        ufl_resp, _ = await self.poke.mbox.read_data_raw(expect_error=True)
        r = await self._run(self._sticky_ops(pl.MBOX_KM_OUT_UFL))
        self._grade_sticky("OUTBOUND_UNDERFLOW", pl.MBOX_KM_OUT_UFL, r)

        resp_ok = (
            fill_ok
            and ovf0.flags_known
            and ovf0.slv == 1
            and ovf1.flags_known
            and ovf1.slv == 0
            and ctrl1.known
            and ctrl1.value & pl.MBOX_KM_OVF_RESP
            and ctrl0.known
            and not ctrl0.value & pl.MBOX_KM_OVF_RESP
            and ufl_rd.flags_known
            and ufl_rd.slv == 1
            and host_resp == [RESP_OKAY] * n + [RESP_SLVERR]
            and ufl_resp == RESP_SLVERR
        )
        self.chk.ok(
            "KMCSR-MBOX-RESP",
            bool(resp_ok),
            fill_okay=int(fill_ok),
            ovf_resp0_slv=ovf0.slv,
            ctrl_after_1=_h(ctrl1.value),
            ovf_resp1_slv=ovf1.slv,
            ctrl_after_0=_h(ctrl0.value),
            km_empty_read_slv=ufl_rd.slv,
            host_writes=",".join(str(x) for x in host_resp),
            host_empty_read=ufl_resp,
        )
        self.chk.ok(
            "KMCSR-MBOX-FIFO",
            drained == list(pl.MBOX_IN_WORDS[:n])
            and [d for _, d in got] == list(out[:n])
            and all(resp == 0 for resp, _ in got),
            inbound=",".join(_h(x) for x in drained),
            outbound=",".join(_h(d) for _, d in got),
        )
        await self._run(
            [kp.wr(pl.A_MBOX_KM_IRQ_STATUS, pl.MBOX_KM_IRQ_STICKY), self._raw_clear_irq()]
        )
        await self.poke.mbox.write_status(pl.MBOX_SEP_STICKY)

    async def _mbox_regs(self) -> None:
        """KM-side WRITE_SEPARATOR, IRQ_STATUS, IRQ_ENABLE and CTRL writes and stores.

        Both FIFOs are empty and CTRL reads 0 (``_mbox_sticky`` drains them).
        Every byte store goes to lane 1, where each register holds RSVD
        (``sw = r``) only. The values below are the lanes-merged goldens; a
        store whose whole-word value depends on lane 0 also allows that value,
        computed from the observed W data under the field's RDL action
        (``km_mailbox_km.rdl``):

        * WRITE_SEPARATOR.SET (``sw = rw``, "Write 1 to set ... Cleared by
          hardware when that write completes"): 0 after a write of 0 and after
          a store of 0x00 over 0; 1 after two writes of 1 and after a store of
          0x01 over 1; 0 after the next KM_WRITE_DATA write, which follows a
          full-word write of SET read back as reach
          (CTRL-KMCSR-MBOX-REG-RESET-SEP), whatever the store left. The host reads that
          word with OKAY and SEP STATUS.OUTBOUND_SEPARATOR reads 1
          (``km_mailbox_sep.rdl``: "1 if the last word read from outbound FIFO
          had the separator bit set").
        * IRQ_STATUS sticky bits (OUTBOUND_OVERFLOW, INBOUND_UNDERFLOW,
          FLUSHED_BY_SEP: "Sticky, write 1 to clear"): a store of ones over
          clear bits leaves 0; after a KM read of the empty inbound FIFO
          ("read attempted when empty") INBOUND_UNDERFLOW reads 1 and a store
          with data 0 on it and 1 on the other two keeps exactly it.
        * IRQ_ENABLE (``sw = rw``): a store of 0x00 over 0 reads 0; a store of
          0x1F over 0x1F reads 0x1F. Each full-word write before a store is read
          back and graded, so a dropped write fails.
        * CTRL response fields (``sw = rw``): a store of 0x00 over 0 reads 0; a
          store of 0x03 over 0x03 reads 0x03, each over a read-back full-word
          write. FLUSH stays 0 in the store data; a whole-word write that sets
          it from lane 0 may read FLUSH either way (it self-clears).
        """
        ws, ist = pl.A_MBOX_KM_WSEP, pl.A_MBOX_KM_IRQ_STATUS
        ie, ct = pl.A_MBOX_KM_IRQ_ENABLE, pl.A_MBOX_KM_CTRL
        s = pl.MBOX_KM_WSEP_SET
        sticky, ufl = pl.MBOX_KM_IRQ_STICKY, pl.MBOX_KM_IRQ_IN_UFL
        en, resp = pl.MBOX_KM_IRQ_EN_FIELDS, pl.MBOX_KM_CTRL_RESP
        ops = [
            kp.wr(ws, 0),
            kp.rd(ws, raw=True),
            kp.stb(ws + 1, 0x00, 1),
            kp.rd(ws, raw=True),
            kp.wr(ws, s),
            kp.wr(ws, s),
            kp.rd(ws, raw=True),
            kp.stb(ws + 1, s, 1),
            kp.rd(ws, raw=True),
            kp.wr(ws, s),
            kp.rd(ws, raw=True),
            kp.wr(pl.A_MBOX_KM_WDATA, pl.MBOX_SEP_WORD),
            kp.rd(ws, raw=True),
            kp.wr(ist, sticky, raw=True),
            kp.rd(ist, raw=True),
            kp.stb(ist + 1, sticky, 1),
            kp.rd(ist, raw=True),
            kp.rd(pl.A_MBOX_KM_RDATA, raw=True),
            kp.rd(ist, raw=True),
            kp.stb(ist + 1, sticky & ~ufl, 1),
            kp.rd(ist, raw=True),
            kp.wr(ist, sticky, raw=True),
            kp.wr(pl.A_MBOX_KM_STATUS, pl.MBOX_KM_IN_UFL, raw=True),
            kp.wr(ie, 0),
            kp.rd(ie, raw=True),
            kp.stb(ie + 1, 0x00, 1),
            kp.rd(ie, raw=True),
            kp.wr(ie, en),
            kp.rd(ie, raw=True),
            kp.stb(ie + 1, en, 1),
            kp.rd(ie, raw=True),
            kp.wr(ie, 0, raw=True),
            kp.wr(ct, 0),
            kp.rd(ct, raw=True),
            kp.stb(ct + 1, 0x00, 1),
            kp.rd(ct, raw=True),
            kp.wr(ct, resp),
            kp.rd(ct, raw=True),
            kp.stb(ct + 1, resp, 1),
            kp.rd(ct, raw=True),
            kp.wr(ct, 0, raw=True),
            self._raw_clear_irq(),
        ]
        r = await self._run(ops)
        resp_rd, word = await self.poke.mbox.read_data_raw()
        sep_status = await self.poke.mbox.read_status()
        g = self._grade_fixed
        wf = pl.MBOX_KM_WSEP_FIELDS
        chk = "KMCSR-MBOX-REG"
        reg = "WRITE_SEPARATOR"
        g(chk, reg, "wr0", r[0], r[1], 0, wf, store=False)
        g(
            chk,
            reg,
            "stb1/1/0x00",
            r[2],
            r[3],
            0,
            wf,
            store=True,
            before=r[1],
            expect_before=0,
            whole="rw",
        )
        g(chk, reg, "wr1", r[4], r[6], s, wf, store=False)
        g(chk, reg, "wr1-again", r[5], r[6], s, wf, store=False)
        g(
            chk,
            reg,
            f"stb1/1/{_h(s)}",
            r[7],
            r[8],
            s,
            wf,
            store=True,
            before=r[6],
            expect_before=s,
            whole="rw",
        )
        self.chk.ctrl(
            "KMCSR-MBOX-REG-RESET-SEP",
            r[9].flags_known
            and (r[9].slv, r[9].dec) == (0, 0)
            and r[10].known
            and r[10].value & wf == s,
            reg=reg,
            rdata=_h(r[10].value & wf),
        )
        g(chk, reg, "write-data", r[11], r[12], 0, wf, store=False, before=r[10], expect_before=s)
        sep = sep_status & pl.MBOX_SEP_OUT_SEPARATOR
        self.chk.ok(
            chk,
            resp_rd == RESP_OKAY and word == pl.MBOX_SEP_WORD and sep == pl.MBOX_SEP_OUT_SEPARATOR,
            reg=reg,
            step="host-read",
            resp=resp_rd,
            word=_h(word),
            golden_word=_h(pl.MBOX_SEP_WORD),
            sep_outbound_separator=int(bool(sep)),
        )
        reg = "IRQ_STATUS"
        g(
            chk,
            reg,
            f"stb1/1/{_h(sticky)}",
            r[15],
            r[16],
            0,
            sticky,
            store=True,
            before=r[14],
            expect_before=0,
        )
        g(
            chk,
            reg,
            f"stb1/1/{_h(sticky & ~ufl)}",
            r[19],
            r[20],
            ufl,
            sticky,
            store=True,
            before=r[18],
            expect_before=ufl,
            whole="woclr",
        )
        reg = "IRQ_ENABLE"
        g(
            chk,
            reg,
            "stb1/1/0x00",
            r[25],
            r[26],
            0,
            en,
            store=True,
            before=r[24],
            expect_before=0,
            whole="rw",
        )
        g(
            chk,
            reg,
            f"stb1/1/{_h(en)}",
            r[29],
            r[30],
            en,
            en,
            store=True,
            before=r[28],
            expect_before=en,
            whole="rw",
        )
        reg = "CTRL"
        cf = pl.MBOX_KM_CTRL_FIELDS
        g(
            chk,
            reg,
            "stb1/1/0x00",
            r[34],
            r[35],
            0,
            cf,
            store=True,
            before=r[33],
            expect_before=0,
            whole="rw",
            self_clear=pl.MBOX_KM_CTRL_FLUSH,
        )
        g(
            chk,
            reg,
            f"stb1/1/{_h(resp)}",
            r[38],
            r[39],
            resp,
            cf,
            store=True,
            before=r[37],
            expect_before=resp,
            whole="rw",
            self_clear=pl.MBOX_KM_CTRL_FLUSH,
        )
        self.chk.ctrl(
            "KMCSR-MBOX-REG-WR",
            all(r[k].flags_known and (r[k].slv, r[k].dec) == (0, 0) for k in (23, 27, 32, 36)),
            regs="IRQ_ENABLE,CTRL",
        )

    async def _entry_after_park(self) -> None:
        r = await self._run([kp.rd(pl.A_ENTRY), kp.rd(pl.A_ENTRY_LOCK)])
        p = self.plan
        al, un, ff, lock1, v2_rd, lock_w0 = self.entry_res
        e0, l0, rsvd0 = self.entry_reset
        lk = pl.ENTRY_LOCK_BIT
        after, after_lock = r[0].value, r[1].value & lk
        ok = (
            e0 == pl.ENTRY_RESET
            and l0 == pl.ENTRY_LOCK_RESET
            and al == p.entry_aligned
            and un == p.entry_unaligned
            and ff == pl.WORD_MASK
            and (lock1 & lk) == lk
            and v2_rd == pl.WORD_MASK
            and (lock_w0 & lk) == lk
            and after == pl.ENTRY_RESET
            and after_lock == pl.ENTRY_LOCK_RESET
        )
        self.chk.ok(
            "CSR-ENTRY",
            ok,
            reset=_h(e0),
            lock_reset=l0,
            aligned=f"{_h(p.entry_aligned)}/{_h(al)}",
            unaligned=f"{_h(p.entry_unaligned)}/{_h(un)}",
            all_ones=_h(ff),
            lock=int((lock1 & lk) == lk),
            v2=_h(p.entry_v2),
            v2_kept=int(v2_rd == pl.WORD_MASK),
            lock_w0_kept=int((lock_w0 & lk) == lk),
            after_park=_h(after),
            after_park_lock=after_lock,
            rsvd=_h(rsvd0 | ((lock1 | lock_w0 | r[1].value) & ~lk)),
        )

    # ------------------------------------------------------- PARK with a timed hold

    async def _park(self, hold: int, *, exact: bool, label: str, during_hold=None) -> dict:
        """PARK: SW_RESET_N bit 0 low, hold ``hold`` clocks after the fall, then high.

        The release AWVALID is timed ``hold`` clocks after the ``km_sw_rst_n``
        fall. With ``exact`` and a hold shorter than the AW latency allows after
        the fall is seen, the launch uses the fall delay of an earlier PARK.
        """
        await self.poke.prepare_reset()
        if during_hold is None:
            # The SEP mailbox FIFO keeps its words across a warm reset and the
            # image reads a leftover word as a list header: start the leg empty.
            await self.poke.mbox.flush()
        w = self.watch
        w.start()
        await ClockCycles(self.dut.clk_i, 2)
        t_park, e_park = self._launch("park")
        a_park = fall = None
        rel = None
        held = during_hold is None
        for _ in range(_PARK_BOUND):
            e = await self._edge()
            if a_park is None:
                a_park = w.first_aw(e_park - 1)
            if fall is None and a_park is not None:
                fall = w.first_fall(a_park - 1)
            if fall is not None and not held:
                await during_hold()
                held = True
                continue
            target = None
            if fall is not None:
                target = fall + hold - self.lat
            elif (
                exact and a_park is not None and self.fall_delay is not None and hold - self.lat < 1
            ):
                target = a_park + self.fall_delay + hold - self.lat
            if target is not None and e >= target:
                rel = self._launch("release")
                break
        if rel is None:
            raise AssertionError(
                f"PARK {label}: no km_sw_rst_n fall within {_PARK_BOUND} clocks "
                f"(park AWVALID at {a_park})"
            )
        await t_park
        await rel[0]
        a_rel = self._learn_lat(rel[1], f"PARK {label} release")
        rise = cnt_at = None
        for _ in range(_PARK_BOUND):
            await self._edge()
            if fall is None:
                fall = w.first_fall(a_park - 1)
            if rise is None:
                rise = w.first_rise(a_rel - 1)
            if rise is not None:
                cnt_at = w.first_count_change(rise)
                if cnt_at is not None:
                    break
        if rise is None or cnt_at is None or fall is None:
            raise AssertionError(
                f"PARK {label}: fall={fall} rise={rise} first fetch={cnt_at} within "
                f"{_PARK_BOUND} clocks of the release"
            )
        await self.poke.wait_boot()
        await w.stop()
        if self.fall_delay is None:
            self.fall_delay = fall - a_park
        win = w.window(fall, a_rel)
        hold_win = w.window(fall, rise - 1)
        settled = None
        if hold_win and all(x.cnt is not None for x in hold_win):
            changes = [
                b.cyc for a, b in zip(hold_win, hold_win[1:], strict=False) if b.cnt != a.cnt
            ]
            settled = changes[-1] if changes else hold_win[0].cyc
        s_rel = w.by_cyc.get(a_rel)
        rec = {
            "label": label,
            "hold": hold,
            "a_park": a_park,
            "fall": fall,
            "fall_delay": fall - a_park,
            "a_rel": a_rel,
            "w_act": a_rel - fall,
            "rise": rise,
            "first_fetch": cnt_at - rise - 1,
            "warm_rise": w.first_warm_rise(rise - 1),
            "warm_low": any(x.wrst == 0 for x in hold_win),
            "after_fall": a_rel > fall,
            "iso_at_rel": s_rel is not None and s_rel.iso == (1, 1, 1),
            # The KM is held when the ROM fetch count settles before the reset
            # releases: two equal successive reads at least, then no change up to
            # the rise. The count is registered and the KM CPU reset follows the
            # net through the reset conditioner, so the last fetches of the running
            # KM can show one or two clocks after the fall.
            "cnt_settled": settled,
            "cnt_stable": settled is not None and settled <= rise - 2,
            "known": all(s.rst is not None and s.cnt is not None for s in win),
            "iso_seen": any(s.iso == (1, 1, 1) for s in win),
            "hold_fetches": (
                None
                if s_rel is None or s_rel.cnt is None or w.by_cyc[fall].cnt is None
                else s_rel.cnt - w.by_cyc[fall].cnt
            ),
        }
        self._grade_hold(rec, exact)
        return rec

    def _grade_hold(self, r: dict, exact: bool) -> None:
        self.chk.ctrl(
            "HOLD-PRE",
            r["after_fall"]
            and r["iso_at_rel"]
            and r["cnt_stable"]
            and r["known"]
            and r["warm_low"],
            park=r["label"],
            fall=r["fall"],
            release_aw=r["a_rel"],
            iso_isolated_at_release=r["iso_at_rel"],
            count_stable=r["cnt_stable"],
            count_settled=r["cnt_settled"],
            rise=r["rise"],
            hold_fetches=r["hold_fetches"],
            known=r["known"],
            warm_low=r["warm_low"],
        )
        if exact:
            self.chk.ctrl("HOLD-W", r["w_act"] == r["hold"], w=r["hold"], w_act=r["w_act"])
        warm_hold = None if r["warm_rise"] is None else r["warm_rise"] - r["rise"]
        self.chk.ok(
            "HOLD",
            warm_hold is not None and warm_hold >= pl.MIN_RESET_CYCLES,
            w=r["hold"],
            w_act=r["w_act"],
            warm_hold_after_release=warm_hold,
            first_fetch_after_release=r["first_fetch"],
            bound=pl.MIN_RESET_CYCLES,
            fall_delay=r["fall_delay"],
            park=r["label"],
        )

    async def _park_w(self, k: int, label: str) -> None:
        w = self.plan.park_w[k]
        await self._park(w, exact=True, label=f"{label} w={w}")

    # ----------------------------------------------------- step 11: size and alias

    async def _sram_size(self) -> None:
        p = self.plan
        ops = [kp.wr(a, t) for a, t in zip(p.size_addrs, p.size_tags, strict=True)]
        ops += [kp.rd(a) for a in p.size_addrs]
        r = await self._run(ops)
        got = [x.value for x in r[len(p.size_addrs) :]]
        own = sum(1 for g, t in zip(got, p.size_tags, strict=True) if g == t)
        alias = sum(1 for g, t in zip(got, p.size_tags, strict=True) if g != t and g in p.size_tags)
        bad = [
            f"0x{a:04x}:{_h(g)}"
            for a, g, t in zip(p.size_addrs, got, p.size_tags, strict=True)
            if g != t
        ]
        self.chk.ok(
            "SRAM-SIZE",
            own == len(p.size_tags),
            tagged=len(p.size_tags),
            walk_bits=pl.WORD_ADDR_BITS,
            drawn=len(p.size_addrs) - pl.WORD_ADDR_BITS - 1,
            own_tag=own,
            alias=alias,
            bad=bad or "none",
        )

    # ------------------------------------------------------ steps 12-16: SRAM rounds

    def _store_item(self, rnd, a: int, locked: bool, sink: dict):
        r_a = pl.region_of(a)
        bit = 1 << r_a
        ops = [
            kp.wr(pl.A_VIOL, pl.WORD_MASK),
            kp.wr(pl.A_IRQ_STATUS, pl.IRQ_FIELDS),
            kp.wr(a, rnd.store[a]),
            kp.rd(a),
            kp.rd(pl.A_VIOL),
            kp.rd(pl.A_IRQ_STATUS),
        ]
        if locked:
            ops += [
                kp.wr(pl.A_VIOL, 0),
                kp.rd(pl.A_VIOL),
                kp.wr(pl.A_VIOL, bit),
                kp.rd(pl.A_VIOL),
                kp.rd(pl.A_IRQ_STATUS),
                kp.wr(pl.A_IRQ_STATUS, pl.IRQ_SRAM_LOCK),
                kp.rd(pl.A_IRQ_STATUS),
            ]

        def fn(res) -> None:
            word, viol, irq = res[3].value, res[4].value, res[5].value
            if not locked:
                ok = word == rnd.store[a] and viol == 0
                sink[a] = ok
                self.chk.ok(
                    "SRAM-LAND",
                    ok,
                    round=rnd.index,
                    addr=f"0x{a:04x}",
                    region=r_a,
                    locked=0,
                    word="new" if word == rnd.store[a] else _h(word),
                    viol=_h(viol),
                    irq=_h(irq),
                )
                return
            v0, v_clr, irq_kept, irq_clr = (
                res[7].value,
                res[9].value,
                res[10].value,
                res[12].value,
            )
            parity = irq & (pl.IRQ_ROM_PARITY | pl.IRQ_SRAM_PARITY)
            ok = (
                word == rnd.init[a]
                and viol == bit
                and (irq & pl.IRQ_SRAM_LOCK) != 0
                and parity == 0
                and (irq & pl.IRQ_ROM_WRITE) == 0
                and v0 == bit
                and v_clr == 0
                and (irq_kept & pl.IRQ_SRAM_LOCK) != 0
                and (irq_clr & pl.IRQ_SRAM_LOCK) == 0
            )
            sink[a] = ok
            self.chk.ok(
                "SRAM-DROP",
                ok,
                round=rnd.index,
                addr=f"0x{a:04x}",
                region=r_a,
                locked=1,
                word="old" if word == rnd.init[a] else _h(word),
                viol=_h(viol),
                golden_viol=_h(bit),
                irq=int((irq & pl.IRQ_SRAM_LOCK) != 0),
                parity=int(parity != 0),
                rom_write=int((irq & pl.IRQ_ROM_WRITE) != 0),
                viol_w0=_h(v0),
                viol_w1c=_h(v_clr),
                irq_after_viol_clr=_h(irq_kept),
                irq_w1c=_h(irq_clr),
            )

        return ops, fn

    async def _sram_round(self, rnd) -> None:
        init_items = [
            ([kp.wr(a, rnd.init[a])], lambda _r: None) for a in [*rnd.addrs, *pl.R31_FIXED]
        ]
        await self._run_items(init_items)
        r = await self._run(
            [
                kp.wr(pl.A_SRAM_LOCK, rnd.m),
                kp.wr(pl.A_SRAM_LOCK, rnd.m2),
                kp.rd(pl.A_SRAM_LOCK),
                kp.wr(pl.A_SRAM_LOCK, 0),
                kp.rd(pl.A_SRAM_LOCK),
            ]
        )
        or_rd, zero_rd = r[2].value, r[4].value
        self.chk.ok(
            "SRAM-LOCK",
            or_rd == rnd.lock and zero_rd == rnd.lock,
            round=rnd.index,
            m=_h(rnd.m),
            m2=_h(rnd.m2),
            mask=_h(rnd.lock),
            or_rd=_h(or_rd),
            zero_write=_h(zero_rd),
        )
        res: dict[int, bool] = {}
        items = [
            self._store_item(rnd, a, bool((rnd.lock >> pl.region_of(a)) & 1), res)
            for a in rnd.addrs
        ]
        await self._run_items(items)
        r31_locked = bool((rnd.lock >> pl.LAST_REGION) & 1)
        r31: dict[int, bool] = {}
        await self._run_items([self._store_item(rnd, a, r31_locked, r31) for a in pl.R31_FIXED])
        if r31_locked:
            self.chk.ok(
                "SRAM-R31",
                all(r31.values()) and len(r31) == len(pl.R31_FIXED),
                round=rnd.index,
                addrs=len(pl.R31_FIXED),
                dropped=sum(r31.values()),
                viol31=int(all(r31.values())),
            )
        else:
            self.chk.ctrl(
                "SRAM-R31-TWIN",
                all(r31.values()) and len(r31) == len(pl.R31_FIXED),
                round=rnd.index,
                landed=sum(r31.values()),
            )
        locked = [a for a in rnd.addrs if (rnd.lock >> pl.region_of(a)) & 1]
        self.chk.ctrl(
            "SRAM-LAND-TWIN",
            len(locked) < len(rnd.addrs),
            round=rnd.index,
            locked_stores=len(locked),
            unlocked_stores=len(rnd.addrs) - len(locked),
        )
        self.rel_dropped = res.get(rnd.rel_addr, False)

    async def _sram_release(self, rnd) -> None:
        a = rnd.rel_addr
        r = await self._run([kp.rd(pl.A_SRAM_LOCK), kp.wr(a, rnd.rel_val), kp.rd(a)])
        locks, word = r[0].value, r[2].value
        self.chk.ctrl("SRAM-RELEASE-DROP", self.rel_dropped, round=rnd.index, addr=f"0x{a:04x}")
        self.chk.ok(
            "SRAM-RELEASE",
            locks == pl.SRAM_LOCK_RESET and word == rnd.rel_val,
            round=rnd.index,
            locks=_h(locks),
            addr=f"0x{a:04x}",
            region=pl.region_of(a),
            store_lands=int(word == rnd.rel_val),
        )

    # -------------------------------------------------- steps 17-20: reset rounds

    def _witness_reads(self, w) -> tuple[list[kp.PokeOp], list[tuple[str, int]]]:
        names = [("otp_cold", pl.OTP_COLD_FIELDS), ("cbd", pl.CBD_BIT)]
        ops = [kp.rd(pl.A_OTP_LOCK_COLD, raw=True), kp.rd(pl.A_BOOT, raw=True)]
        for k, (a, _v) in enumerate(w.sram):
            names.append((f"sram{k}", pl.WORD_MASK))
            ops.append(kp.rd(a, raw=True))
        for name, addr, mask in (
            ("irq_en", pl.A_IRQ_ENABLE, pl.IRQ_EN_FIELDS),
            ("irq_status", pl.A_IRQ_STATUS, pl.WORD_MASK),
            ("entry", pl.A_ENTRY, pl.WORD_MASK),
            ("entry_lock", pl.A_ENTRY_LOCK, pl.ENTRY_LOCK_BIT),
            ("otp_lock", pl.A_OTP_LOCK, pl.OTP_LOCK_FIELDS),
            ("cfg", pl.A_SMP_CFG, pl.CFG_FIELDS),
            ("sram_lock", pl.A_SRAM_LOCK, pl.WORD_MASK),
        ):
            names.append((name, mask))
            ops.append(kp.rd(addr, raw=True))
        return ops, names

    @staticmethod
    def _decode(res, names) -> tuple[dict[str, int | None], dict[str, int]]:
        val: dict[str, int | None] = {}
        rsvd: dict[str, int] = {}
        for r, (name, mask) in zip(res, names, strict=True):
            val[name] = (r.value & mask) if r.known else None
            rsvd[name] = (r.value & ~mask & pl.WORD_MASK) if r.known else 0
        return val, rsvd

    def _warm_reset_model(self) -> None:
        m = self.model
        m.update(
            sram_lock=pl.SRAM_LOCK_RESET,
            irq_en=pl.IRQ_ENABLE_RESET,
            irq_status=pl.IRQ_STATUS_RESET,
            entry=pl.ENTRY_RESET,
            entry_lock=pl.ENTRY_LOCK_RESET,
            otp_lock=pl.OTP_LOCK_RESET,
            cfg=pl.CFG_RESET,
        )

    async def _reset_rounds(self) -> None:
        self.model = {"otp_cold": pl.OTP_COLD_RESET, "cbd": pl.CBD_RESET}
        self._warm_reset_model()
        await self._run(
            [
                kp.disarm(),
                self._raw_clear_irq(),
                kp.wr(pl.A_IRQ_ENABLE, 0, raw=True),
            ]
        )
        for k, w in enumerate(self.plan.rounds):
            await self._reset_round(k, w)
        self.chk.ok(
            "ISO",
            self.iso_soft is not None and self.iso_soft[0] == (0, 0, 0) and self.iso_soft[1] == 0,
            soft_iso=self.iso_soft[0] if self.iso_soft else "-",
            soft_unknown=self.iso_soft[1] if self.iso_soft else "-",
            soft_clocks=self.iso_soft[2] if self.iso_soft else "-",
            park_control=int(bool(self.iso_park_seen)),
        )
        self.chk.ctrl("ISO-PARK", bool(self.iso_park_seen), park_isolated_seen=self.iso_park_seen)
        self.chk.ctrl(
            "RST-WRONG-TWIN",
            bool(self.soft_cleared_lock),
            soft_code=_h(pl.SOFT_RST_CODE),
            soft_cleared_sram_lock=self.soft_cleared_lock,
        )

    def _otp_witness(self, w) -> list[kp.PokeOp]:
        """The OTP read-lock witness writes of a round; updates the model."""
        self.model["otp_cold"] |= 1 << w.otp_cold_bit
        self.model["otp_lock"] |= 1 << w.otp_bit
        return [
            kp.wr(pl.A_OTP_LOCK_COLD, 1 << w.otp_cold_bit, raw=True),
            kp.wr(pl.A_OTP_LOCK, 1 << w.otp_bit, raw=True),
        ]

    def _pre_expect(self, w) -> dict[str, int]:
        """The pre-reset record the round expects, from the model."""
        want = dict(self.model)
        for i, (_a, v) in enumerate(w.sram):
            want[f"sram{i}"] = v
        return want

    async def _reset_round(self, k: int, w) -> None:
        m = self.model
        # Step 18: the witnesses, cold domain, then data, then warm domain.
        # IRQ_STATUS is cleared first, so an event of an earlier round does not
        # carry into this record.
        m["cbd"] = pl.CBD_BIT
        m["irq_en"] = pl.W_IRQ_ENABLE
        m["irq_status"] = pl.W_IRQ_SET
        if not m["entry_lock"]:
            m["entry"] = pl.W_ENTRY
        m["entry_lock"] = pl.ENTRY_LOCK_BIT
        m["cfg"] = pl.W_CFG & pl.CFG_FIELDS
        m["sram_lock"] |= w.sram_lock
        otp_ops = self._otp_witness(w)
        wr_ops = [
            self._raw_clear_irq(),
            *otp_ops[:1],
            kp.wr(pl.A_BOOT, pl.CBD_BIT, raw=True),
            kp.wr(pl.A_BOOT, 0, raw=True),
            *[kp.wr(a, v, raw=True) for a, v in w.sram],
            kp.wr(pl.A_IRQ_ENABLE, pl.W_IRQ_ENABLE, raw=True),
            kp.wr(pl.A_IRQ_SET, pl.W_IRQ_SET, raw=True),
            kp.wr(pl.A_ENTRY, pl.W_ENTRY, raw=True),
            kp.wr(pl.A_ENTRY_LOCK, pl.ENTRY_LOCK_BIT, raw=True),
            *otp_ops[1:],
            kp.wr(pl.A_SMP_CFG, pl.W_CFG, raw=True),
            kp.wr(pl.A_SRAM_LOCK, w.sram_lock, raw=True),
        ]
        rd_ops, names = self._witness_reads(w)
        res = await self._run(wr_ops + rd_ops)
        pre, pre_rsvd = self._decode(res[len(wr_ops) :], names)
        want = self._pre_expect(w)
        miss = {n: _h(pre[n]) for n in want if pre.get(n) != want[n] or not pre[n]}
        self.chk.ctrl(
            "RST-PRE",
            not miss,
            round=k,
            kind=w.kind,
            nonzero=int(all(pre.values())),
            mismatch=miss or "none",
            rsvd={n: _h(v) for n, v in pre_rsvd.items() if v} or "none",
        )

        poll = kp.poll(pl.A_MBOX_KM_STATUS, pl.MBOX_KM_INBOUND_EMPTY, 0, _MBOX_POLL_LOADS, raw=True)
        if w.kind == "SOFT":
            await self._round_soft(k, w, pre, poll, names)
        elif w.kind == "SOFT-WRONG":
            await self._round_wrong(k, w, pre, poll, names)
        else:
            await self._round_park_cold(k, w, pre, poll, names)

    async def _post_and_push(self, ops, word: int):
        h = await self.poke.post(ops)
        await self.poke.wait(h, (kp.ST_RUN,))
        await self.poke.mbox.post_raw_words([word])
        self.chk.info("MBOX-PUSH", word=f"0x{word:08x}", after="image_read_list")
        return h

    async def _readback(self, w, names, *, allow_unknown: bool = False):
        rd_ops, _ = self._witness_reads(w)
        # The readback ends with an IRQ_STATUS clear, so the next round starts clean.
        res = await self._run([*rd_ops, self._raw_clear_irq()], allow_unknown=allow_unknown)
        return self._decode(res[: len(rd_ops)], names)

    def _warm_fields(self, post) -> dict[str, bool]:
        return {
            "sram_lock": post["sram_lock"] == pl.SRAM_LOCK_RESET,
            "irq_en": post["irq_en"] == pl.IRQ_ENABLE_RESET,
            "irq_status": post["irq_status"] == pl.IRQ_STATUS_RESET,
            "entry": post["entry"] == pl.ENTRY_RESET,
            "entry_lock": post["entry_lock"] == pl.ENTRY_LOCK_RESET,
            "otp_lock": post["otp_lock"] == pl.OTP_LOCK_RESET,
        }

    async def _round_soft(self, k, w, pre, poll, names) -> None:
        await self.poke.prepare_reset()
        self.watch.start()
        await self._post_and_push(
            [poll, kp.wr(pl.A_SOFT_RST, pl.SOFT_RST_CODE, raw=True)], w.mbox_word
        )
        st = await self._wait_reboot()
        await self.watch.stop()
        smp = self.watch.rec
        iso_or = tuple(int(any(s.iso[i] for s in smp if s.iso[i] is not None)) for i in range(3))
        unknown = sum(1 for s in smp if None in s.iso)
        self.iso_soft = (iso_or, unknown, len(smp))
        wrst_low = sum(1 for s in smp if s.wrst == 0)
        self.chk.ctrl("RST-SOFT-WRST", wrst_low > 0, round=k, km_cpu_rst_low_clocks=wrst_low)
        depth = await self._inbound_depth()
        err = self.poke.word(kp.W_ERR)
        err_exp = (kp.ERR_HDR << 24) | (w.mbox_word & 0xFF_FFFF)
        self.chk.ok(
            "RST-SOFT-MBOX",
            st[0] == kp.ST_ERROR and err == err_exp,
            round=k,
            state=kp.STATE_NAMES.get(st[0], st[0]),
            err=_h(err),
            expected=_h(err_exp),
            word_low=_h(w.mbox_word & 0xFF_FFFF),
            sep_inbound_depth=depth,
        )
        post, rsvd = await self._readback(w, names)
        warm = self._warm_fields(post)
        cold_kept = post["otp_cold"] == pre["otp_cold"] and post["cbd"] == pl.CBD_BIT
        data_same = all(post[f"sram{i}"] == v for i, (_a, v) in enumerate(w.sram))
        cfg_ok = post["cfg"] == pl.CFG_RESET
        self.soft_cleared_lock = warm["sram_lock"] and pre["sram_lock"] != 0
        self.chk.ok(
            "RST-WARM",
            all(warm.values()) and cold_kept and data_same and cfg_ok,
            kind="soft",
            round=k,
            sram_lock=_h(post["sram_lock"]),
            irq_en=_h(post["irq_en"]),
            irq_status=_h(post["irq_status"]),
            entry=_h(post["entry"]),
            entry_lock=post["entry_lock"],
            otp_lock=_h(post["otp_lock"]),
            cfg=_h(post["cfg"]),
            otp_lock_cold=_h(post["otp_cold"]),
            cbd=post["cbd"],
            cold_kept=int(cold_kept),
            data_same=int(data_same),
            rsvd={n: _h(v) for n, v in rsvd.items() if v} or "none",
        )
        self._warm_reset_model()

    async def _round_wrong(self, k, w, pre, poll, names) -> None:
        ops = [poll]
        for c in self.plan.wrong_codes:
            if c == pl.SOFT_RST_CODE:
                raise AssertionError("a wrong SOFT_RST_CODE equals the reset code")
            ops += [
                kp.wr(pl.A_SOFT_RST, c, raw=True),
                kp.rd(pl.A_SOFT_RST, raw=True),
                kp.rd(pl.A_SRAM_LOCK, raw=True),
                kp.rd(pl.A_BOOT, raw=True),
                kp.delay(_WRONG_GAP_OPS),
            ]
        ops.append(kp.sync())
        self.watch.start()
        h = await self._post_and_push(ops, w.mbox_word)
        await self.poke.wait(h, (kp.ST_DONE,))
        await self.watch.stop()
        wrst_low = sum(1 for s in self.watch.rec if s.wrst == 0)
        wrst_unknown = sum(1 for s in self.watch.rec if s.wrst is None)
        samples = len(self.watch.rec)
        res = self.poke.results(h)
        saw_word = (res[0].data[0] & pl.MBOX_KM_INBOUND_EMPTY) == 0
        self.chk.ctrl("RST-WRONG-MBOX-SEEN", saw_word, round=k, km_status=_h(res[0].data[0]))
        for n, c in enumerate(self.plan.wrong_codes):
            code_rd = res[2 + 5 * n].value
            lock = res[3 + 5 * n].value
            cbd = res[4 + 5 * n].value & pl.CBD_BIT
            self.chk.ctrl("RST-WRONG-WR", code_rd == c, val=_h(c), soft_rst_code=_h(code_rd))
            self.chk.ok(
                "RST-WRONG",
                lock == pre["sram_lock"] and cbd == pl.CBD_BIT,
                val=_h(c),
                sram_lock=_h(lock),
                sram_lock_kept=int(lock == pre["sram_lock"]),
                cbd_kept=int(cbd == pl.CBD_BIT),
            )
        mbox_rd = res[-1].value
        post, rsvd = await self._readback(w, names)
        kept = {n: post[n] == pre[n] for n in pre}
        self.chk.ok(
            "RST-WRONG",
            all(kept.values())
            and mbox_rd == w.mbox_word
            and samples > 0
            and wrst_low == 0
            and wrst_unknown == 0,
            val="all",
            round=k,
            witnesses_kept=int(all(kept.values())),
            changed=[n for n, v in kept.items() if not v] or "none",
            mbox_word=_h(w.mbox_word),
            mbox_read=_h(mbox_rd),
            km_cpu_rst_low_clocks=wrst_low,
            km_cpu_rst_unknown=wrst_unknown,
            samples=samples,
            rsvd={n: _h(v) for n, v in rsvd.items() if v} or "none",
        )

    async def _round_park_cold(self, k, w, pre, poll, names) -> None:
        h = await self._post_and_push([poll, kp.jump(kp.ENTRY_SPIN, raw=True)], w.mbox_word)
        await self.poke.wait(h, (kp.ST_JUMP,))
        res = self.poke.results(h, partial=True)
        saw_word = bool(res) and (res[0].data[0] & pl.MBOX_KM_INBOUND_EMPTY) == 0
        self.chk.ctrl("RST-MBOX-SEEN", saw_word, round=k, kind=w.kind)
        if w.kind == "PARK":
            await self._round_park(k, w, pre, names)
        else:
            await self._round_cold(k, w, pre, names)

    async def _round_park(self, k, w, pre, names) -> None:
        held: dict[str, int] = {}

        async def during_hold() -> None:
            held["depth"] = await self._inbound_depth()
            await self.poke.mbox.flush()

        rec = await self._park(
            pl.PARK_ROUND_HOLD, exact=False, label=f"reset round {k}", during_hold=during_hold
        )
        self.iso_park_seen = rec["iso_seen"]
        post, rsvd = await self._readback(w, names)
        warm = self._warm_fields(post)
        cold_kept = post["otp_cold"] == pre["otp_cold"]
        data_same = all(post[f"sram{i}"] == v for i, (_a, v) in enumerate(w.sram))
        mbox_kept = held.get("depth") == 1
        self.chk.ok(
            "RST-WARM",
            all(warm.values()) and cold_kept and data_same and mbox_kept,
            kind="park",
            round=k,
            sram_lock=_h(post["sram_lock"]),
            irq_en=_h(post["irq_en"]),
            irq_status=_h(post["irq_status"]),
            entry=_h(post["entry"]),
            entry_lock=post["entry_lock"],
            otp_lock=_h(post["otp_lock"]),
            otp_lock_cold=_h(post["otp_cold"]),
            cold_kept=int(cold_kept),
            data_same=int(data_same),
            mbox_depth_hold=held.get("depth"),
            rsvd={n: _h(v) for n, v in rsvd.items() if v} or "none",
        )
        self.chk.ok(
            "RST-PARK-DOMAINS",
            post["cfg"] == pl.CFG_RESET and post["cbd"] == pl.CBD_BIT,
            round=k,
            cfg=_h(post["cfg"]),
            cfg_golden=_h(pl.CFG_RESET),
            cbd=post["cbd"],
        )
        self._warm_reset_model()

    async def _round_cold(self, k, w, pre, names) -> None:
        await self.poke.prepare_reset()
        self.watch.start()
        await self.pulse_rst_ni()
        depth = await self._inbound_depth()
        self.swrst.value = SW_RESET_N_RESET_DEFAULT
        await self.swrst.release("km")
        await self.poke.wait_boot()
        await self.watch.stop()
        iso_or = tuple(
            int(any(s.iso[i] for s in self.watch.rec if s.iso[i] is not None)) for i in range(3)
        )
        self.chk.info("RST-COLD-ISO", round=k, iso_seen=iso_or)
        post, rsvd = await self._readback(w, names, allow_unknown=True)
        warm = self._warm_fields(post)
        warm["cfg"] = post["cfg"] == pl.CFG_RESET
        cold = post["otp_cold"] == pl.OTP_COLD_RESET and post["cbd"] == pl.CBD_RESET
        self.chk.ok(
            "RST-COLD",
            all(warm.values()) and cold and depth == 0,
            kind="cold",
            round=k,
            sram_lock=_h(post["sram_lock"]),
            irq_en=_h(post["irq_en"]),
            irq_status=_h(post["irq_status"]),
            entry=_h(post["entry"]),
            entry_lock=post["entry_lock"],
            otp_lock=_h(post["otp_lock"]),
            cfg=_h(post["cfg"]),
            cbd=post["cbd"],
            otp_lock_cold=_h(post["otp_cold"]),
            mbox_depth=depth,
            warm_cleared=int(all(warm.values())),
            not_cleared=[n for n, v in warm.items() if not v] or "none",
            rsvd={n: _h(v) for n, v in rsvd.items() if v} or "none",
        )
        self.chk.info(
            "RST-COLD-SRAM",
            round=k,
            words=[_h(post[f"sram{i}"]) for i in range(len(w.sram))],
        )
        self.model = {"otp_cold": pl.OTP_COLD_RESET, "cbd": pl.CBD_RESET}
        self._warm_reset_model()

    async def _inbound_depth(self) -> int:
        st = await self.poke.mbox.read_status()
        return (st >> KM_STATUS_INBOUND_DEPTH_LSB) & KM_STATUS_INBOUND_DEPTH_MASK

    async def _wait_reboot(self) -> tuple[int, int]:
        """Wait for the restart of the image after SOFT, then for it to take a stale word."""
        restarted = ((kp.ST_BOOT, 0), (kp.ST_ERROR, 0))
        st = None
        for _ in range(0, _REBOOT_BOUND, 16):
            st = self.poke.state()
            if st in restarted:
                break
            await ClockCycles(self.dut.clk_i, 16)
        else:
            raise AssertionError(f"the image did not restart within {_REBOOT_BOUND} clocks: {st}")
        for _ in range(0, _REBOOT_SETTLE, 16):
            if st != (kp.ST_BOOT, 0):
                break
            await ClockCycles(self.dut.clk_i, 16)
            st = self.poke.state()
        return st
