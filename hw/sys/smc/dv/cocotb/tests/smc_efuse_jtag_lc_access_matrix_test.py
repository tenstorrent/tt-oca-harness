# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Lifecycle-gated eFuse JTAG access-control matrix.

Exercises the SMC-OTP JTAG access-control policy through product ports:

  * ``tb_lc_state`` drives ``lc_state_i`` = {diff_n, diff_p} directly, and
  * the ``ej_axi`` AXI-Lite master drives ``axil_smc_otp_jtag_req_i``.

For each lifecycle state the test checks whether a JTAG-side eFuse access is
routed to the access-control error slave (SLVERR) or reaches the eFuse
controller and completes there (OKAY) with the word the leaf's image holds at
that address, the identity word for JTAG_PUBLIC_IDENTITY. Every access
waits for fuse sense first, because until sense completes the shadow window
answers SLVERR / 0xBADCAB1E to allowed and blocked requests alike.

The leaf senses its own image (``smc_efuse_jtag_lc_image``): every lock clear
and a known identity word. A read-locked register answers SLVERR with
0xBADCAB1E for the lock, the same response as the lifecycle gate, so a locked
identity window could not show the exception and a locked non-identity
register could not show an allow.

The expected matrix follows ``hw/ip/efuse/doc/architecture.adoc``
§"Lifecycle State (LC_STATE) Effects":

  * lifecycle encodings, :337-349 --
    ``TEST_DEV 0x0 | PROD 0x1 | RMA_SIP 0x2, 0x3 | RMA_CHIPLET 0x6-0x7 |
    PROD_END 0x8 | INVALID all others``;
  * the restricted set, :354-355 -- "Both variants restrict JTAG in every
    lifecycle state except TEST_DEV and RMA_CHIPLET", and :361-362 -- "In a
    restricted state, JTAG writes to eFuse registers are blocked and JTAG
    reads are blocked except for JTAG_PUBLIC_IDENTITY";
  * the access table, :367-375 -- JTAG Write *Blocked* (SLVERR response) /
    JTAG Read *Blocked* except JTAG_PUBLIC_IDENTITY / JTAG Read
    JTAG_PUBLIC_IDENTITY Allowed in the other states, every row *Blocked* in
    the LC_STATE Integrity Error column, every row Allowed in TEST_DEV and
    RMA_CHIPLET;
  * the identity exception, :383-385 -- "Even in a restricted state, JTAG
    read access to the JTAG_PUBLIC_IDENTITY register is permitted. The
    exception does not apply when the lifecycle state fails its integrity
    check";
  * the blocked response, :377-379 -- "the error slave returns an SLVERR
    response with data value `0xBADCAB1E`".

A legal differential encoding of an undefined code (the INVALID row of the
encoding table) is a restricted state, not an integrity error, so the
identity exception holds there. The seed draws that code.

The differential encoding of the input is SPEC'd at
``hw/sys/smc/doc/port_table.adoc:72``: ``lc_state_i`` is
``[2*LC_STATE_WIDTH-1:0]`` (8 bits), "Lifecycle state input, differentially
encoded", "tie to 8'hf0 if unused (encoded TEST_DEV)" -- i.e. ``{~raw, raw}``,
which for ``raw = 0x0`` is exactly ``8'hf0``. Equal halves are therefore not a
legal encoding of any state; that is the differential-integrity (sigint) case,
which ``architecture.adoc:363-365`` blocks in full, identity included; the
SIGINT row expects every access blocked.
"""

from __future__ import annotations

import random

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge, SimTimeoutError, with_timeout
from cocotb.utils import get_sim_time
from env.smc_protocol_vip_item import SmcProtocolVipKind
from env.smc_sys_axi_agent import idle_axil_master_inputs
from ocah_axi_vip import OcahAxiLiteMasterAgent
from seq_lib.smc_addr_map import smc_addr, smc_indexed_addr
from seq_lib.smc_base_test_seq import wait_fuse_sense_done
from seq_lib.smc_csr_seq_utils import SmcCsrSeq
from seq_lib.smc_efuse_image_pattern_test_seq import EfuseImage
from seq_lib.smc_efuse_vip_utils import EFUSE_SHIM_CTRL_WINDOW
from smc_base_test import smc_base_test
from smc_efuse_jtag_lc_image import word_index, write_unlocked_image

# JTAG-side eFuse (full SMC-local) addresses (PeakRDL smc_addr.h).
EFUSE_MAP_NON_ID = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_HARNESS_LOCKS_BASE_ADDR")
EFUSE_MAP_JTAG_PUBLIC_IDENTITY = smc_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_JTAG_PUBLIC_IDENTITY_BASE_ADDR"
)

# Non-identity address class (RAND-REP): the seed draws, per lifecycle image, the register the
# non-identity read probes from the map registers outside JTAG_PUBLIC_IDENTITY whose read lock
# is clear in the sensed image (a read-locked register answers for the lock, not for the
# lifecycle gate); LOCKS itself has no lock. Every element of the I2C_I3C_ID array sits under
# the one I2C_I3C_ID read lock and every SPARE element under its own, so each element is a
# candidate under its lock. The write probe stays on LOCKS with data 0 (write-set-only, so
# the map is left as sensed).
NUM_SPARE = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_NUM")
NUM_I2C_I3C_ID = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_NUM")


def _non_id_candidates(image: EfuseImage) -> list[tuple[str, int]]:
    rows = [("LOCKS", EFUSE_MAP_NON_ID)]
    for n in range(NUM_I2C_I3C_ID):
        rows.append(
            (
                f"I2C_I3C_ID{n}",
                smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_BASE_ADDR", n),
            )
        )
    rows.append(
        ("SMC_CONFIG", smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SMC_CONFIG_BASE_ADDR"))
    )
    rows.append(
        (
            "OCCP_TRANSPORT_TIMEOUT",
            smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_OCCP_TRANSPORT_TIMEOUT_BASE_ADDR"),
        )
    )
    for n in range(NUM_SPARE):
        rows.append(
            (
                f"SPARE{n}",
                smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", n),
            )
        )
    return [(name, addr) for name, addr in rows if not image.read_locked(word_index(addr))]


# architecture.adoc:377-379 -- blocked request -> error slave -> SLVERR, 0xbadcab1e.
BLOCK_SIGNATURE = 0xBADCAB1E

# architecture.adoc:337-349 "eFuse lifecycle encodings". LC_STATE_WIDTH = 4
# (port_table.adoc:72: lc_state_i is [2*LC_STATE_WIDTH-1:0] = 8 bits).
LC_TEST_DEV = 0x0
LC_PROD = 0x1
LC_RMA_SOP = 0x2
LC_RMA_SOP_ALT = 0x3
LC_RMA_CHIPLET = 0x6
LC_RMA_CHIPLET_ALT = 0x7
LC_PROD_END = 0x8
# "INVALID | All others": the codes the encoding table does not list.
LC_UNDEFINED_CODES = (0x4, 0x5, 0x9, 0xA, 0xB, 0xC, 0xD, 0xE, 0xF)

# architecture.adoc:354-355 -- JTAG is open only in TEST_DEV and RMA_CHIPLET.
LC_JTAG_OPEN = (LC_TEST_DEV, LC_RMA_CHIPLET, LC_RMA_CHIPLET_ALT)

# architecture.adoc:383-385 -- the identity exception is JTAG_PUBLIC_IDENTITY.
LC_IDENTITY_ADDRS = (EFUSE_MAP_JTAG_PUBLIC_IDENTITY,)

RESP_OKAY = 0
RESP_SLVERR = 2

# The eFuse shim window over JTAG. hw/ip/efuse/doc/interface.adoc, "Fuse Bank Control
# Interface": the SMC eFuse wrapper drives the shim's bank-control port, "merging its shim
# crossbar port with JTAG accesses to the shim window", so in a lifecycle state that allows
# JTAG a JTAG access to shim word 0 reaches the same register as the CPU path. Word 0 is
# EFUSE_BANK_INIT_TIME of the bench's shim model (efuse_shim_ctrl.rdl, init_time sw=rw),
# at the base of the shim carve-out (memmap.adoc, smc_external: "the eFuse SHIM at 0x0").
SHIM_WORD0 = EFUSE_SHIM_CTRL_WINDOW
# A value the leaf writes over JTAG; any value other than the one read before tells the
# two apart.
SHIM_PROBE_XOR = 0x5A5A_0000

# Addresses outside the three windows of the JTAG port. hw/sys/sep/doc/otp_fuse_controller.adoc:
# sep_efuse_wrapper and smc_efuse_wrapper send the eFuse register page, the supplementary fuse
# window and the shim CSR window to their targets, "and any other or blocked access answers
# SLVERR with read data 0xBADCAB1E". The addresses come from the generated map: the base of
# another unit, between the eFuse page and the shim window; the base of the first GPIO control
# block, past the slot that holds the shim window; the last word below the supplementary fuse
# window; and the first address past the slot that holds that window. The size of the shim window
# is a parameter of the integration, so no address inside the shim's own slot is read.
UNMAPPED_ADDRS = (
    ("BELOW_SHIM", smc_addr("SMC_TOP_SMC_TELEMETRY_RECEIVER_WRAP_BASE_ADDR")),
    ("ABOVE_SHIM", smc_indexed_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_GPIO_CTRL_BASE_ADDR", 0)),
    (
        "BELOW_SUPPLEMENTARY",
        smc_addr("SMC_TOP_SMC_EXTERNAL_SUPPLEMENTARY_FUSE_BASE_ADDR") - 4,
    ),
    (
        "ABOVE_SUPPLEMENTARY",
        smc_addr("SMC_TOP_SMC_EXTERNAL_SUPPLEMENTARY_FUSE_BASE_ADDR")
        + smc_addr("SMC_TOP_SMC_EXTERNAL_SUPPLEMENTARY_FUSE_SIZE"),
    ),
)


class _ShimCpuSeq(SmcCsrSeq):
    """One SEP_IN access to shim word 0 for the JTAG shim leg."""

    def __init__(self, label: str, expected: int | None = None) -> None:
        super().__init__(f"shim_cpu_{label}")
        self.label = label
        self.expected = expected
        self.rdata: int | None = None

    async def body(self) -> None:
        self.rdata = await self.csr_read(self.label, SHIM_WORD0, expected=self.expected)


# Bound for one JTAG-side AXI-Lite access. Expiry is a FAILURE, never a pass.
JTAG_ACCESS_TIMEOUT_NS = 400


def pack_lc_state(raw: int, *, sigint: bool = False) -> int:
    """Pack product ``lc_state_i = {diff_n, diff_p}`` (WIDTH=4 each).

    SPEC (``hw/sys/smc/doc/port_table.adoc:72``): differentially encoded, and
    ``8'hf0`` encodes TEST_DEV (raw 0x0), i.e. ``diff_n = ~raw``. Equal halves
    are not a legal encoding of any state and are used here to inject the
    differential-integrity error.
    """
    raw4 = int(raw) & 0xF
    diff_n = raw4 if sigint else ((~raw4) & 0xF)
    return ((diff_n & 0xF) << 4) | raw4


def expect_read_blocked(raw: int, sigint: bool, addr: int) -> bool:
    """SPEC-derived expected block outcome for a JTAG-side eFuse read."""
    if sigint:
        # architecture.adoc:363-365 blocks every JTAG write and read on an
        # integrity error, identity exception included.
        return True
    if raw in LC_JTAG_OPEN:
        return False  # architecture.adoc:371-374, "TEST_DEV, RMA_CHIPLET" column
    return addr not in LC_IDENTITY_ADDRS  # :373-374 + :383-385


def expect_write_blocked(raw: int, sigint: bool) -> bool:
    """SPEC-derived expected block outcome for a JTAG-side eFuse write.

    architecture.adoc:372 -- JTAG Write is *Blocked* in every state except
    TEST_DEV and RMA_CHIPLET and on an integrity error; there is no write
    exception for the identity registers.
    """
    if sigint:
        return True
    return raw not in LC_JTAG_OPEN


# (raw, sigint, label) rows; expect_read_blocked / expect_write_blocked give
# each row's expectation. The INVALID row's raw code is drawn from
# LC_UNDEFINED_CODES per seed (``_draw``).
LC_MATRIX = [
    (LC_TEST_DEV, False, "TEST_DEV"),
    (LC_PROD, False, "PROD"),
    (LC_RMA_SOP, False, "RMA_SOP"),
    (LC_RMA_SOP_ALT, False, "RMA_SOP_ALT"),
    (LC_RMA_CHIPLET, False, "RMA_CHIPLET"),
    (LC_RMA_CHIPLET_ALT, False, "RMA_CHIPLET_ALT"),
    (LC_PROD_END, False, "PROD_END"),
    (None, False, "INVALID"),
    (LC_TEST_DEV, True, "SIGINT"),
]

READ_CLASSES = (
    ("NON_ID", EFUSE_MAP_NON_ID),
    ("JTAG_PUBLIC_IDENTITY", EFUSE_MAP_JTAG_PUBLIC_IDENTITY),
)
OPERATIONS = ("READ_NON_ID", "READ_IDENTITY", "WRITE")

# Hierarchical decode probe. `hw/sys/smc/dv/tb/smc_public_scope.vlt` publishes
# `lc_state_smc_raw` / `lc_sigint_err` / `lc_restricted_state` READ-ONLY
# (`public_flat_rd -module "smc_efuse_wrapper"`), which is what makes this path
# resolvable under Verilator.
_LC_PROBE_PATH = ("u_dut", "u_smc", "u_smc_peripherals", "u_smc_efuse_wrapper")
_LC_PROBE_VARS = ("lc_state_smc_raw", "lc_sigint_err", "lc_restricted_state")


@pyuvm.test()
class smc_efuse_jtag_lc_access_matrix_test(smc_base_test):
    """Drive lc_state_i + JTAG eFuse accesses; assert the block/allow matrix."""

    required_evidence = (
        "CHK-EFUSE-JTAG-LC-INVALID",
        "CHK-EFUSE-JTAG-LC-PROD",
        "CHK-EFUSE-JTAG-LC-PROD_END",
        "CHK-EFUSE-JTAG-LC-RMA_CHIPLET",
        "CHK-EFUSE-JTAG-LC-RMA_CHIPLET_ALT",
        "CHK-EFUSE-JTAG-LC-RMA_SOP",
        "CHK-EFUSE-JTAG-LC-RMA_SOP_ALT",
        "CHK-EFUSE-JTAG-LC-SIGINT",
        "CHK-EFUSE-JTAG-LC-TEST_DEV",
        "CHK-EFUSE-JTAG-SHIM-ROUTE",
        "CHK-EFUSE-JTAG-UNMAPPED-ERR",
    )
    min_evidence = 11

    auto_protocol_vip = False

    run_written_file_plusargs = ("smc_efuse_hex",)

    def build_phase(self) -> None:
        super().build_phase()
        self.image = write_unlocked_image()

    def _draw(self) -> None:
        """Draw the INVALID code, the image order, the operation orders and the read register."""
        self.seed = self.random_seed()
        rng = random.Random(self.seed)
        candidates = _non_id_candidates(self.image)
        assert candidates, "no read-unlocked non-identity register in the sensed image"
        self.image_order = rng.sample(range(len(LC_MATRIX)), len(LC_MATRIX))
        self.op_order = {
            idx: rng.sample(OPERATIONS, len(OPERATIONS)) for idx in range(len(LC_MATRIX))
        }
        self.non_id = {idx: rng.choice(candidates) for idx in range(len(LC_MATRIX))}
        self.undefined_raw = rng.choice(LC_UNDEFINED_CODES)
        cocotb.log.info(
            "RAND-SEED: %d; RAND-DRAW: INVALID code 0x%x; image order %s; per image operation "
            "order and non-identity register: %s; read-unlocked candidates %s",
            self.seed,
            self.undefined_raw,
            [LC_MATRIX[i][2] for i in self.image_order],
            "; ".join(
                f"{LC_MATRIX[i][2]}: {'>'.join(self.op_order[i])} on {self.non_id[i][0]}"
                f"@0x{self.non_id[i][1]:08x}"
                for i in self.image_order
            ),
            [name for name, _ in candidates],
        )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        self.errors: list[str] = []
        self.checks = 0
        self.chk_seen: set[str] = set()
        self._draw()
        # Per-address-class outcome witness: {addr: set(blocked_bool)}. Filled
        # by every read, and required at the end to contain BOTH outcomes for at
        # least one address, so a build in which the demux never discriminates
        # cannot pass ([NO-ALWAYS-PASS-CHECKER]).
        self._read_outcomes: dict[int, set[bool]] = {}
        self._write_outcomes: set[bool] = set()

        # The wrapper decode probe must resolve before the first lifecycle step:
        # `hw/sys/smc/dv/tb/smc_public_scope.vlt` publishes the three signals
        # read-only, and an unresolvable handle means that publication or the
        # wrapper hierarchy changed.
        self._lc_probe = self._resolve_lc_probe()

        # Idle the JTAG-side eFuse master control and start at TEST_DEV.
        dut.tb_lc_state.value = pack_lc_state(LC_TEST_DEV)

        idle_axil_master_inputs(dut, "ej_axi")
        self.ejm = OcahAxiLiteMasterAgent.from_prefix(
            dut,
            "ej_axi",
            dut.clk_smc_i,
            dut.rst_primary_smc_clk_no,
            name="smc_ej_axil",
            reset_active_level=False,
        ).sequence
        await ClockCycles(dut.clk_smc_i, 5)
        await wait_fuse_sense_done()

        # smc_efuse_jtag_lc_cg samples every JTAG eFuse completion of the
        # images and of the restore.
        dut.tb_fcov_gate.value = 1
        cocotb.log.info("CTRL-FCOV-GATE: rise %d ps", get_sim_time("ps"))
        try:
            await self._walk_images()
        finally:
            # A compare that fails inside an image leaves it with the exception;
            # the gate is written after the next clock edge.
            await RisingEdge(dut.clk_smc_i)
            dut.tb_fcov_gate.value = 0
            cocotb.log.info("CTRL-FCOV-GATE: fall %d ps", get_sim_time("ps"))

        assert not self.errors, "eFuse JTAG LC access-control matrix mismatch:\n" + "\n".join(
            self.errors
        )
        # After the coverage gate falls, so the lifecycle covergroup samples only the matrix.
        await self._shim_leg()
        await self._unmapped_leg()

        # Anti-vacuity gate. The AXI response code is the discriminator, and
        # this requires it to have taken BOTH values on the same address in the
        # same run. A build whose access-control demux is stuck (always routing
        # to the error slave, or never routing to it) fails here even though
        # every individual row's expectation could still be satisfied by one of
        # the two stuck behaviours.
        discriminating = [addr for addr, outs in self._read_outcomes.items() if len(outs) == 2]
        assert discriminating, (
            "no eFuse map address was both blocked and allowed across the "
            "lifecycle images: the access-control demux never discriminated, so "
            "the matrix proves nothing "
            f"(per-address outcomes: { {hex(a): sorted(o) for a, o in self._read_outcomes.items()} })"
        )
        assert len(self._write_outcomes) == 2, (
            "JTAG eFuse writes were "
            f"{'always' if True in self._write_outcomes else 'never'} blocked "
            "across the lifecycle images: the write half of the matrix "
            "never discriminated"
        )
        missing = [
            f"CHK-EFUSE-JTAG-LC-{label}"
            for _r, _s, label in LC_MATRIX
            if f"CHK-EFUSE-JTAG-LC-{label}" not in self.chk_seen
        ]
        assert not missing, f"missing CHK evidence tokens: {missing}"

        await self.record_protocol_vip(
            SmcProtocolVipKind.JTAG,
            type(self).__name__,
            # Directed stimulus floor: the nine LC_MATRIX rows, each two reads
            # (READ_CLASSES) and one write, is 27 lc_state-driven JTAG eFuse
            # access-control checks; a floor taken from `self.checks` would
            # shrink with a run that issued fewer.
            min_csr_accesses=27,
            csr_accesses=self.checks,
            proxy=False,
            details=(
                "lc_state_i-driven JTAG eFuse access-control ROUTING matrix "
                "(block outside TEST_DEV and RMA_CHIPLET + JTAG_PUBLIC_IDENTITY "
                "exception + differential-integrity lockdown), expectations derived "
                "from hw/ip/efuse/doc/architecture.adoc:325-386; after fuse sense, "
                "blocked = SLVERR + 0xBADCAB1E from the error slave, allowed = "
                "OKAY from the eFuse controller, both outcomes observed on the "
                "same address; every allowed read returns the word the sensed image "
                "(every lock clear, a distinct word per JTAG_PUBLIC_IDENTITY, I2C_I3C_ID "
                "and SPARE address) holds at that address"
            ),
        )

    async def _walk_images(self) -> None:
        """The images in the drawn order, each with its three operations, then the restore."""
        for idx in self.image_order:
            raw, sigint, label = LC_MATRIX[idx]
            if raw is None:
                raw = self.undefined_raw
            await self._set_lc_state(raw, sigint, label)
            before = len(self.errors)
            observed: list[str] = []
            non_id_name, non_id_addr = self.non_id[idx]
            for op in self.op_order[idx]:
                if op == "READ_NON_ID":
                    # The pinned LOCKS probe and the drawn register are both read, so the
                    # non-identity class is graded on the cell every seed shares and on the
                    # drawn one.
                    for cls, addr in (("NON_ID", EFUSE_MAP_NON_ID), (non_id_name, non_id_addr)):
                        if addr == EFUSE_MAP_NON_ID and cls != "NON_ID":
                            continue
                        code = await self._check_read(
                            label, cls, addr, expect_read_blocked(raw, sigint, addr)
                        )
                        observed.append(f"{cls}:resp={code}")
                elif op == "READ_IDENTITY":
                    cls, addr = READ_CLASSES[1]
                    code = await self._check_read(
                        label, cls, addr, expect_read_blocked(raw, sigint, addr)
                    )
                    observed.append(f"{cls}:resp={code}")
                else:
                    code = await self._check_write(
                        label, EFUSE_MAP_NON_ID, expect_write_blocked(raw, sigint)
                    )
                    observed.append(f"WRITE:resp={code}")
            if len(self.errors) == before:
                token = f"CHK-EFUSE-JTAG-LC-{label}"
                cocotb.log.info(
                    "%s: lc_state_i=0x%02x (raw=0x%x sigint=%s) -- all SPEC-derived "
                    "block/allow expectations held (%s); drawn=seed %d image position %d "
                    "operation order %s non-identity register %s@0x%08x",
                    token,
                    pack_lc_state(raw, sigint=sigint),
                    raw,
                    sigint,
                    " ".join(observed),
                    self.seed,
                    self.image_order.index(idx),
                    ">".join(self.op_order[idx]),
                    non_id_name,
                    non_id_addr,
                )
                self.chk_seen.add(token)

        # Restore a benign lifecycle state.
        await self._set_lc_state(LC_TEST_DEV, False, "RESTORE")

    # --- lifecycle drive + optional white-box decode cross-check -------------

    async def _cpu_shim(self, label: str, expected: int | None = None) -> int:
        seq = _ShimCpuSeq(label, expected)
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert seq.rdata is not None, f"shim {label}: the SEP_IN read returned no data"
        return seq.rdata

    async def _shim_leg(self) -> None:
        """JTAG reads and a write of shim word 0 in TEST_DEV, each against the CPU path."""
        base = await self._cpu_shim("cpu_before")
        self.checks += 1
        rdata, code = await self._read(SHIM_WORD0)
        assert code == RESP_OKAY and rdata == base, (
            f"JTAG read of shim word 0 @0x{SHIM_WORD0:08x} in TEST_DEV: resp={code} rdata="
            f"{'none' if rdata is None else f'0x{rdata:08x}'}, expected OKAY with 0x{base:08x}, "
            "the word the CPU path reads (interface.adoc, Fuse Bank Control Interface)"
        )
        probe = base ^ SHIM_PROBE_XOR
        self.checks += 1
        code = await self._write(SHIM_WORD0, probe)
        assert code == RESP_OKAY, f"JTAG write of shim word 0 in TEST_DEV: resp={code}"
        self.checks += 1
        rdata, code = await self._read(SHIM_WORD0)
        assert code == RESP_OKAY and rdata == probe, (
            f"JTAG read of shim word 0 after the JTAG write of 0x{probe:08x}: resp={code} "
            f"rdata={'none' if rdata is None else f'0x{rdata:08x}'}"
        )
        await self._cpu_shim("cpu_probe", probe)
        self.checks += 1
        code = await self._write(SHIM_WORD0, base)
        assert code == RESP_OKAY, f"JTAG restore write of shim word 0: resp={code}"
        await self._cpu_shim("cpu_restored", base)
        self.chk_seen.add("CHK-EFUSE-JTAG-SHIM-ROUTE")
        cocotb.log.info(
            "CHK-EFUSE-JTAG-SHIM-ROUTE: in TEST_DEV, JTAG reads of shim word 0 @0x%08x answered "
            "OKAY with the CPU-path word 0x%08x and, after a JTAG write, with 0x%08x, which the "
            "CPU path then read too; the JTAG restore of 0x%08x read back on the CPU path",
            SHIM_WORD0,
            base,
            probe,
            base,
        )

    async def _unmapped_leg(self) -> None:
        """JTAG reads outside the page, supplementary and shim windows in TEST_DEV."""
        for name, addr in UNMAPPED_ADDRS:
            self.checks += 1
            rdata, code = await self._read(addr)
            assert code == RESP_SLVERR and rdata == BLOCK_SIGNATURE, (
                f"JTAG read of unmapped {name} @0x{addr:08x} in TEST_DEV: resp={code} rdata="
                f"{'none' if rdata is None else f'0x{rdata:08x}'}, expected SLVERR with "
                f"0x{BLOCK_SIGNATURE:08x} (otp_fuse_controller.adoc)"
            )
        self.chk_seen.add("CHK-EFUSE-JTAG-UNMAPPED-ERR")
        cocotb.log.info(
            "CHK-EFUSE-JTAG-UNMAPPED-ERR: in TEST_DEV, JTAG reads of %s, outside the eFuse page, "
            "the supplementary fuse window and the shim window, answered SLVERR with 0x%08x",
            ", ".join(f"{name}@0x{addr:08x}" for name, addr in UNMAPPED_ADDRS),
            BLOCK_SIGNATURE,
        )

    def _resolve_lc_probe(self):
        """Resolve the wrapper decode handle once; an unresolvable path fails."""
        node = cocotb.top
        for part in _LC_PROBE_PATH:
            nxt = getattr(node, part, None)
            assert nxt is not None, (
                f"lc-decode cross-check handle {'.'.join(_LC_PROBE_PATH)} does "
                f"not resolve (stopped at '{part}'). "
                "hw/sys/smc/dv/tb/smc_public_scope.vlt must keep publishing "
                "lc_state_smc_raw / lc_sigint_err / lc_restricted_state on "
                "smc_efuse_wrapper for this leg to run; without them the "
                "decode comparison in _set_lc_state would never execute."
            )
            node = nxt
        for var in _LC_PROBE_VARS:
            assert getattr(node, var, None) is not None, (
                f"lc-decode cross-check signal '{var}' is not published on "
                f"{'.'.join(_LC_PROBE_PATH)}"
            )
        cocotb.log.info("lc-decode cross-check ENABLED on %s", ".".join(_LC_PROBE_PATH))
        return node

    async def _set_lc_state(self, raw: int, sigint: bool, label: str) -> None:
        dut = cocotb.top
        dut.tb_lc_state.value = pack_lc_state(raw, sigint=sigint)
        # Settle the diff decode + the access-control demux spill registers.
        await ClockCycles(dut.clk_smc_i, 20)

        # Expected decode: prod is set in every state outside LC_JTAG_OPEN
        # (architecture.adoc:354-355). On an integrity error the document states only that
        # the wrapper "treats a decode integrity error as a restricted state" and
        # gives the access outcome, so that row compares the error flag alone and
        # the access checks grade the outcome; the raw and prod probes are logged.
        exp_sigint = 1 if sigint else 0
        exp_prod = None if sigint else (0 if raw in LC_JTAG_OPEN else 1)
        exp_raw = None if sigint else raw

        efw = self._lc_probe
        got_raw = int(efw.lc_state_smc_raw.value)
        got_sigint = int(efw.lc_sigint_err.value)
        got_prod = int(efw.lc_restricted_state.value)
        cocotb.log.info(
            "lc decode [%s] raw=0x%x sigint=%d prod_or_rma=%d (exp raw=%s sigint=%d prod=%s)",
            label,
            got_raw,
            got_sigint,
            got_prod,
            "not compared" if exp_raw is None else f"0x{exp_raw:x}",
            exp_sigint,
            "not compared" if exp_prod is None else exp_prod,
        )
        mismatch = got_sigint != exp_sigint
        if not sigint:
            mismatch = mismatch or (got_raw, got_prod) != (exp_raw, exp_prod)
        if mismatch:
            self.errors.append(
                f"[{label}] lc decode mismatch for raw=0x{raw:x} sigint={sigint}: "
                f"got (raw=0x{got_raw:x}, sigint={got_sigint}, prod={got_prod}) "
                f"exp (raw={exp_raw}, sigint={exp_sigint}, prod={exp_prod})"
            )

    # --- bounded JTAG accesses; expiry is a failure --------------------------

    async def _read(self, addr: int):
        """Bounded JTAG eFuse read. Returns (rdata|None, resp_code|None)."""
        event = self.ejm.init_read(address=addr, length=4)
        try:
            await with_timeout(event.wait(), JTAG_ACCESS_TIMEOUT_NS, "ns")
        except SimTimeoutError:
            return None, None
        resp = event.data
        rdata = int.from_bytes(resp.data, "little")
        return rdata, _resp_code(resp)

    async def _write(self, addr: int, data: int):
        """Bounded JTAG eFuse write. Returns resp_code|None."""
        event = self.ejm.init_write(address=addr, data=data.to_bytes(4, "little"))
        try:
            await with_timeout(event.wait(), JTAG_ACCESS_TIMEOUT_NS, "ns")
        except SimTimeoutError:
            return None
        return _resp_code(event.data)

    def _bus_state(self) -> str:
        dut = cocotb.top
        bits = []
        for sig in (
            "ej_axi_arvalid",
            "ej_axi_arready",
            "ej_axi_rvalid",
            "ej_axi_awvalid",
            "ej_axi_awready",
            "ej_axi_wvalid",
            "ej_axi_bvalid",
            "rst_primary_smc_clk_no",
        ):
            handle = getattr(dut, sig, None)
            if handle is not None:
                bits.append(f"{sig}={handle.value}")
        return " ".join(bits) if bits else "<no ej_axi handles>"

    async def _check_read(self, label: str, cls: str, addr: int, expect_block: bool) -> int | None:
        self.checks += 1
        rdata, code = await self._read(addr)

        # A timed-out access (code None) must fail before the `blocked` compare:
        # `code == RESP_SLVERR` is False for None, which is the ALLOW pass
        # condition.
        if code is None:
            self.errors.append(
                f"[{label}] {cls} read @0x{addr:08x} got NO AXI response within "
                f"{JTAG_ACCESS_TIMEOUT_NS}ns (expected "
                f"{'BLOCK (SLVERR)' if expect_block else 'ALLOW'}); "
                f"bus state: {self._bus_state()}"
            )
            return None

        # A blocked access is the err_slv SLVERR. An allowed access reaches the
        # eFuse controller and, with fuse sense complete, completes OKAY; the
        # end-of-run gate requires both codes to have been seen on the same
        # address.
        blocked = code == RESP_SLVERR
        self._read_outcomes.setdefault(addr, set()).add(blocked)
        cocotb.log.info(
            "JTAG eFuse read  [%s] %s @0x%08x -> rdata=0x%08x resp=%s blocked=%s (exp_block=%s)",
            label,
            cls,
            addr,
            rdata,
            code,
            blocked,
            expect_block,
        )
        if expect_block and not blocked:
            self.errors.append(
                f"[{label}] {cls} read @0x{addr:08x} expected BLOCK (SLVERR) but "
                f"got resp={code} rdata=0x{rdata:08x}"
            )
        elif not expect_block and blocked:
            self.errors.append(
                f"[{label}] {cls} read @0x{addr:08x} expected ALLOW but was blocked (SLVERR)"
            )
        elif not expect_block and code != RESP_OKAY:
            self.errors.append(
                f"[{label}] {cls} read @0x{addr:08x} expected ALLOW (resp=OKAY at the eFuse "
                f"controller) but got resp={code} rdata=0x{rdata:08x}"
            )
        elif not expect_block and rdata != self.image.words[word_index(addr)]:
            # The sensed image fixes every word (a distinct word per identity,
            # I2C_I3C_ID and SPARE address, LOCKS left at 0 by the write of 0);
            # the lock sentinel and a stuck data path cannot return it.
            self.errors.append(
                f"[{label}] {cls} read @0x{addr:08x} completed OKAY but data "
                f"0x{rdata:08x} != sensed word 0x{self.image.words[word_index(addr)]:08x}"
            )
        elif expect_block and rdata != BLOCK_SIGNATURE:
            # architecture.adoc:377-379: the error slave's blocked-read data.
            self.errors.append(
                f"[{label}] {cls} read @0x{addr:08x} blocked but data "
                f"0x{rdata:08x} != SPEC err-slv signature "
                f"0x{BLOCK_SIGNATURE:08x} (architecture.adoc:377-379)"
            )
        return code

    async def _check_write(self, label: str, addr: int, expect_block: bool) -> int | None:
        self.checks += 1
        # LOCKS is write-set-only: any bit this write sets locks a field for
        # the rest of the run, so the routing probe writes 0 and leaves the
        # map as sensed.
        code = await self._write(addr, 0)
        if code is None:
            self.errors.append(
                f"[{label}] write @0x{addr:08x} got NO AXI response within "
                f"{JTAG_ACCESS_TIMEOUT_NS}ns (expected "
                f"{'BLOCK (SLVERR)' if expect_block else 'ALLOW'}); "
                f"bus state: {self._bus_state()}"
            )
            return None
        # A blocked write is routed to the err_slv -> SLVERR. An allowed write
        # reaches the eFuse controller and, with fuse sense complete, completes
        # OKAY.
        blocked = code == RESP_SLVERR
        self._write_outcomes.add(blocked)
        cocotb.log.info(
            "JTAG eFuse write [%s] NON_ID @0x%08x -> resp=%s blocked=%s (exp_block=%s)",
            label,
            addr,
            code,
            blocked,
            expect_block,
        )
        if expect_block and not blocked:
            self.errors.append(
                f"[{label}] write @0x{addr:08x} expected BLOCK (SLVERR) but got resp={code}"
            )
        elif not expect_block and blocked:
            self.errors.append(
                f"[{label}] write @0x{addr:08x} expected ALLOW but was blocked (SLVERR)"
            )
        elif not expect_block and code != RESP_OKAY:
            self.errors.append(
                f"[{label}] write @0x{addr:08x} expected ALLOW (resp=OKAY at the eFuse "
                f"controller) but got resp={code}"
            )
        return code


def _resp_code(resp):
    code = getattr(resp, "resp", None)
    if code is None:
        return None
    try:
        codes = code if isinstance(code, (list, tuple)) else [code]
        return int(codes[0]) if codes else None
    except Exception:
        return None
