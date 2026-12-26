# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_xbar_aperture_edge_burst_test (SMU_AXI_FAB_020).

DV-TESTCASE-CONTRACT: SMU_AXI_FAB_020 ANCHOR: smu_xbar_aperture_edge_burst_test
DV-TESTCASE-CONTRACT-REVISION: 2 RECORD-SHA256: d3d2b1b1138370575009ab91c9d20024f4bf86acac92fd6021a8d4394a3a5dc7
DV-TESTCASE-CONTRACT-SOURCE: hw/sys/smu/dv/ai/dv_vplan_gen/SMU_AXI_FAB_VPLAN_DETAIL.md @ artifact_revision 4 ENV: cocotb

The SMU crossbar decodes an inbound transaction on its first address: an
aperture covers [base, base + size) in a 57-bit sum, base included and
base + size excluded (``hw/sys/smu/doc/index.adoc``, "SMU aperture decode and
routing"). A burst is one transaction with one address and ARLEN + 1 beats
(IHI 0022 A3.4.1), so a burst whose later beats leave the window still goes
whole to the subordinate its first address selects.

Both aperture sizes are read-only at 16 MiB (``hw/sys/sep/doc/fabric.adoc``,
"Address Remapping"; ``hw/sys/smc/doc/memmap.adoc``, "Generated Register
Blocks"), so every edge of this leaf is the edge of a 16 MiB window: the SEP
window is moved with SEP_GLOBAL_BASE_ADDR alone, the SMC window stays at its
reset base (GLOBAL_BASE has to be aligned to 16 MiB), and each other size
this leaf offers to a size register is graded as ignored.
Offset n of the SEP window reaches SEP-local 0x1000_0000 + n.

A burst must not cross a 4 KiB boundary (IHI 0022 A3.4.1). Both SMC edges are
16 MiB aligned, and SEP_GLOBAL_BASE_ADDR is a multiple of 4 KiB
(``sep_cpu_ctrl.rdl``), so no legal burst crosses an SMC or a SEP edge: the
S4, S9, S10 and S11 bursts end on the edge, their last beat being the last
word below it, and the S5 bursts end at the SEP end.

S1:  sensing, SMC inbound filter entry 0 over the whole space over JTAG2AXI,
     the SEP debug module active; every crossbar subordinate counter sampled.
S2:  SEP base written 0x0400_FFFF, read back and decoded as B=0x0400_F000
     (end E=0x0500_F000); SEP_REGION_SIZE offered
     0x1000_0840 and read back; a word written and read at B, a read at B-8,
     single write and read at E-8, single read and write at E, a read 8 bytes
     below the end the offered size would have given.
S3:  SEP base 0x0400_1000: a write at the base over ext_in, then the SEP-local
     SRAM word at 0x1000_0000 over the system bus.
S4:  S2 placement: INCR read and write of 8 beats from E-64, ending on E.
S5:  WRAP read ARLEN 15 from E-16; FIXED read and write ARLEN/AWLEN 3 at E-8.
S6:  SEP base 0xFF_FFFF_FF00_0000 (end 2^56): INCR read and write of 8 beats
     from 0xFF_FFFF_FFFF_FFC0.
S7:  SEP base 0x1_0000_0000; SEP_REGION_SIZE offered 0x8000_0000: reads at
     B+0x4000_0008 (ARID 0x5C) and B+0x4000_0000 (ARID 0x3A), a write at
     B+0x4000_0008 (AWID 0xA3), and a read of the last word of the 16 MiB window.
S8:  SEP back to the S2 placement; the SMC REGION_SIZE offered 0x400 over
     JTAG2AXI and read back; a read at SMC base + 0x400.
S9:  SEP base 0x3F00_0000 (SEP end = SMC base 0x4000_0000): singles at
     0x3FFF_FFF8 and 0x4000_0000, the SMC word at 0x4000_0000 (CORE0 watchdog
     CTRL), its KEY written, 8-beat INCR read and write from 0x3FFF_FFC0, the SMC
     word again; then KEY, a CTRL write of WDOGCOREAWAKE and its read-back.
S10: SEP base 0x4100_0000 (SMC end): reads at 0x40FF_FFF8 and 0x4100_0000, an
     8-beat INCR read from 0x40FF_FFC0.
S11: SEP base 0x0400_F000: singles at 0x40FF_FFF8 and 0x4100_0000, 8-beat INCR
     read and write from 0x40FF_FFC0; rst_cold_ni, then one ext_in read into
     each reset window.
S12: every wait has a finite bound and fails the test on expiry with the last
     channel state.

The per-beat response codes of a burst whose later beats leave the window and the
response the SEP gives at the last words of its window are OBS lines without a
verdict. The data word of a crossbar DECERR, which index.adoc states, is logged
here and graded by smu_xbar_decerr_burst_response_test. The SEP base must be a multiple of
4 KiB and a 16 MiB-aligned one is recommended, not required
(``sep_cpu_ctrl.rdl``), and the bases not aligned to 16 MiB are logged. Aperture bases and probe addresses are stimulus;
the sizes are the RDL reset values and register addresses come from the
generated SEP and SMC headers. Every ext_in handshake is sampled on the pins each clk_smu_i cycle;
the crossbar subordinate counters, the sep_in AR tap and the sep_in / smc_in
channel levels on the AXI checker instances are read passively from the bench
top. No force or deposit.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from ocah_axi_vip import PROT_NONSECURE, RESP_DECERR, RESP_OKAY, clear_profile

from seq_lib.smu_addr_map import SMC_CHIP_CONFIG_VERSION_LO, c_header_u32, smc_addr, wdt_u32
from seq_lib.smu_axi_helpers import make_smu_axi_master
from seq_lib.smu_boundary_regs import smc_base_config_u32
from seq_lib.smu_dtp_sep_dm_dmi_test_seq import DMI_OP_READ, DMI_OP_WRITE
from seq_lib.smu_dtp_sep_dm_sba_test_seq import (
    SBADDRESS0_ADDR,
    SBCS_ADDR,
    SBCS_SBACCESS_64,
    SBCS_SBERROR_W1C,
    SBCS_SBREADONADDR,
    SBDATA0_ADDR,
    SBDATA1_ADDR,
    SEP_GLOBAL_BASE_ADDR,
    SEP_GLOBAL_BASE_RESET,
    SEP_REGION_SIZE_ADDR,
    SEP_REGION_SIZE_RESET,
)
from seq_lib.smu_dtp_sep_ic_reset_effect_test_seq import CAPTURE_POLL_CLK, CAPTURE_POLL_LIMIT
from seq_lib.smu_filter_helpers import SMC_APERTURE_LOCAL_BASE
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    J2A_OP_READ,
    J2A_OP_WRITE,
    J2A_STATUS_BUSY,
    J2A_STATUS_SUCCESS,
    SMC_DBG_AXSIZE_4B,
    WDT_KEY_MAGIC,
    Jtag2AxiScanPort,
    jtag2axi_start,
    jtag2axi_status,
)
from seq_lib.smu_tb_pins import smc_primary_reset
from seq_lib.smu_xbar_decerr_burst_response_test_seq import (
    _ExtInMonitor,
    _hx,
    _kv,
    _rn,
    _val,
)
from seq_lib.smu_xbar_reset_held_target_test_seq import smu_xbar_reset_held_target_test_seq

_SEP_ADDR_H = Path(__file__).resolve().parents[6] / "hw/sys/sep/regs/gen/c/sep_addr.h"
_SEP_CPU_CTRL_H = _SEP_ADDR_H.parent / "blocks" / "sep_cpu_ctrl.h"
SRAM_LOCAL = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_SRAM_BASE_ADDR")
SCRATCH_COLD_LOCAL = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_BASE_ADDR")

SMC_REGION_SIZE_REG = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
SMC_GLOBAL_BASE_RESET = smc_base_config_u32("SMC_BASE_CONFIG__GLOBAL_BASE__BASE_reset")
SMC_REGION_SIZE_RESET = smc_base_config_u32("SMC_BASE_CONFIG__REGION_SIZE__SIZE_reset")

# Offset n of the SEP aperture reaches SEP-local SEP_APERTURE_LOCAL_BASE + n (fabric.adoc,
# "Address Remapping").
SEP_APERTURE_LOCAL_BASE = 0x1000_0000
# Both sizes are read-only: the windows are 16 MiB wide wherever they are placed.
SEP_SIZE = SEP_REGION_SIZE_RESET
SMC_SIZE = SMC_REGION_SIZE_RESET
# Aperture bases and probe addresses. SEP_B0 is 4 KiB aligned and not 16 MiB aligned; S2
# writes it with every bit below the SEP_GLOBAL_BASE_ADDR field set, which read as zero.
SEP_B0 = 0x0400_F000
SEP_BASE_LOW_BITS = (
    1 << c_header_u32(_SEP_CPU_CTRL_H, "SEP_CPU_CTRL__SEP_GLOBAL_BASE_ADDR__ADDR_bp")
) - 1
SEP_B0_WRITTEN = SEP_B0 | SEP_BASE_LOW_BITS
SEP_END0 = SEP_B0 + SEP_SIZE
# The size S2 offers the read-only SEP_REGION_SIZE; were it taken, OFFERED_PROBE would decode
# inside the aperture.
SEP_SIZE_OFFERED = 0x1000_0840
OFFERED_PROBE = SEP_B0 + SEP_SIZE_OFFERED - 8
SEP_B_REBASE = 0x0400_1000
REBASE_PROBE = SEP_B_REBASE + (SRAM_LOCAL - SEP_APERTURE_LOCAL_BASE)
SEP_B_CARRY = 0xFF_FFFF_FF00_0000
CARRY_ADDR = 0xFF_FFFF_FFFF_FFC0
SEP_B_WIDE = 0x1_0000_0000
# The size S7 offers; were it taken, WIDE_PAST and WIDE_EDGE would route to sep_in.
SEP_SIZE_WIDE_OFFERED = 0x8000_0000
WIDE_PAST = SEP_B_WIDE + 0x4000_0008
WIDE_EDGE = SEP_B_WIDE + 0x4000_0000
WIDE_LAST = SEP_B_WIDE + SEP_SIZE - 8
# GLOBAL_BASE "must be aligned to REGION_SIZE (16MB)" (smc_base_config.rdl), so the SMC window
# stays at its reset base. SMC_SIZE_OFFERED is the size S8 offers the read-only REGION_SIZE;
# were it taken, SMC_OFFERED_END would decode outside the aperture.
SMC_B = SMC_GLOBAL_BASE_RESET
SMC_SIZE_OFFERED = 0x400
SMC_OFFERED_END = SMC_B + SMC_SIZE_OFFERED
SMC_END = SMC_B + SMC_SIZE
# The read into the SEP reset window after rst_cold_ni targets cold scratch register 0: an SRAM
# access waits for the 32768-clock zeroing that follows the reset release (sep
# reset_controller.adoc, "sep_reset_no").
COLD_SEP_PROBE = SEP_GLOBAL_BASE_RESET + (SCRATCH_COLD_LOCAL - SEP_APERTURE_LOCAL_BASE)
# SMC_B is the SMC local base, the CORE0 watchdog CTRL. KEY unlocks the next write to CTRL, so
# with KEY written before the S9 write burst a write that reached CTRL would change it. The burst
# ends on the last word below SMC_B and no beat addresses CTRL: the unchanged word shows only
# that no write reached CTRL, and a beat routed to another SMC address is caught by the smc_in
# counters of the burst, not by this word.
SMC_WDT_CTRL = (
    SMC_B
    - SMC_APERTURE_LOCAL_BASE
    + smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_CTRL_BASE_ADDR")
)
SMC_WDT_KEY = (
    SMC_B
    - SMC_APERTURE_LOCAL_BASE
    + smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_KEY_BASE_ADDR")
)
# A KEY-unlocked write of WDOGCOREAWAKE changes CTRL: the live control of the unchanged word.
# WDOGIP0 is status and is masked from the compare.
WDT_COREAWAKE = wdt_u32("WDT__CTRL__WDOGCOREAWAKE_bm")
WDT_CTRL_CFG_MASK = sum(
    wdt_u32(f"WDT__CTRL__{f}_bm")
    for f in ("WDOGSCALE", "WDOGRSTEN", "WDOGZEROCMP", "WDOGENALWAYS", "WDOGCOREAWAKE")
)
SEP_B_BELOW = SMC_B - SEP_SIZE
SEP_B_ABOVE = SMC_END
ADDR_SPACE = 1 << 56

AXI_BURST_FIXED = 0
AXI_BURST_INCR = 1
AXI_BURST_WRAP = 2
BURST_NAMES = {AXI_BURST_FIXED: "FIXED", AXI_BURST_INCR: "INCR", AXI_BURST_WRAP: "WRAP"}
SIZE_8B = 3
SIZE_4B = 2
BEAT_BYTES = 8

BASE_WORD = 0x5E0E_0838_A5E0_0838
REBASE_WORD = 0x5E0A_1000_C0DE_1000
WIDE_WORD = 0xA3A3_0008_A3A3_0008
# clk_smu_i edges between a refused size write and the sample of the size port.
REFUSE_SETTLE = 64

# Cycle and poll bounds of the waits.
XFER_BOUND = 20_000
MON_BOUND = 8
PORT_BOUND = 200

COUNTS = (
    "sep_xbar_in_aw_count_o",
    "sep_xbar_in_ar_count_o",
    "smc_xbar_in_ar_count_o",
    "smc_xbar_in_aw_count_o",
    "smu_axi_out_write_count_o",
    "smu_axi_out_read_count_o",
)
SEP_AW, SEP_AR, SMC_AR, SMC_AW, OUT_W, OUT_R = COUNTS
MARKERS = (
    "SETUP_OK",
    "SEP_EDGES",
    "SEP_REBASE",
    "SEP_PAST_END",
    "WRAP_FIXED",
    "CARRY",
    "WIDE_SEP",
    "SMC_PHASE_SET",
    "SEP_BELOW",
    "SMC_BELOW",
    "SMC_PAST_END",
    "COLD_RESET_BASELINE",
)
STEPS = tuple(f"S{i}" for i in range(1, 12))

# Channels of the crossbar target ports, read from the ports of their AXI checker instances.
_PORT_CHANNELS = {
    "ar": ("arvalid", "arready", ("araddr", "arlen", "arburst", "arsize")),
    "aw": ("awvalid", "awready", ("awaddr", "awlen", "awburst", "awsize")),
    "w": ("wvalid", "wready", ("wlast",)),
    "r": ("rvalid", "rready", ("rlast", "rresp")),
    "b": ("bvalid", "bready", ("bresp",)),
}
_PORT_INSTANCES = {"sep_in": "u_xbar_sep_in_axi_sva", "smc_in": "u_xbar_smc_in_axi_sva"}


class _PortMonitor:
    """Handshakes on one crossbar target port, sampled at each clk_smu_i edge."""

    def __init__(self, dut, inst: str, ext: _ExtInMonitor) -> None:
        self.dut = dut
        self.ext = ext
        handle = getattr(dut, inst)
        self.events: dict[str, list[dict]] = {ch: [] for ch in _PORT_CHANNELS}
        self.levels: dict[str, tuple] = {}
        self.last_hs: dict[str, dict] = {}
        self._pins = {
            ch: (
                getattr(handle, valid),
                getattr(handle, ready),
                {f: getattr(handle, f) for f in fields},
            )
            for ch, (valid, ready, fields) in _PORT_CHANNELS.items()
        }
        self._task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        clk = self.dut.clk_smu_i
        while True:
            await RisingEdge(clk)
            levels = {}
            for ch, (valid, ready, fields) in self._pins.items():
                v, r = _val(valid), _val(ready)
                levels[ch] = (v, r)
                if v == 1 and r == 1:
                    event = {"cyc": self.ext.cyc}
                    event.update({f: _val(h) for f, h in fields.items()})
                    self.events[ch].append(event)
                    self.last_hs[ch] = event
            self.levels = levels

    def mark(self) -> dict[str, int]:
        return {ch: len(evs) for ch, evs in self.events.items()}

    def since(self, mark: dict[str, int], ch: str) -> list[dict]:
        return self.events[ch][mark[ch] :]

    def state(self) -> str:
        return f"valid_ready={self.levels} last_handshake={self.last_hs}"


def _ax(events: list[dict], pre: str) -> list[tuple]:
    """(address, len, burst, size) of each AR or AW handshake."""
    return [
        (
            _hx(e[f"{pre}addr"]),
            e[f"{pre}len"],
            BURST_NAMES.get(e[f"{pre}burst"], "X"),
            e[f"{pre}size"],
        )
        for e in events
    ]


def _overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[1] != 0 and b[1] != 0 and a[0] < b[0] + b[1] and b[0] < a[0] + a[1]


class smu_xbar_aperture_edge_burst_test_seq(smu_xbar_reset_held_target_test_seq):
    """ext_in bursts and singles at SEP and SMC aperture edges, adjacent apertures and the carry."""

    def __init__(self, test) -> None:
        super().__init__(test)
        self.pmon: dict[str, _PortMonitor] = {}
        self.obs: dict[str, dict] = {}

    # ------------------------------------------------------------------ helpers

    def _state(self) -> str:
        ports = " ".join(f"{n}:{m.state()}" for n, m in self.pmon.items())
        return f"{self.mon.state()} nets={self._nets()} {ports}"

    def _pre(self, name: str, observed: dict, expected: dict) -> None:
        """A precondition compare; a failure is recorded and the run goes on."""
        try:
            self.sb.expect_eq(name, _kv(observed), _kv(expected))
        except AssertionError as exc:
            self.failures.append(str(exc))

    async def _sba_read64(self, addr: int, label: str) -> int:
        await self._dmi_op(
            SBCS_ADDR,
            SBCS_SBACCESS_64 | SBCS_SBREADONADDR | SBCS_SBERROR_W1C,
            DMI_OP_WRITE,
            f"{label}_sbcs",
        )
        await self._dmi_op(SBADDRESS0_ADDR, addr, DMI_OP_WRITE, f"{label}_addr")
        await self._sba_wait(label)
        high = await self._dmi_op(SBDATA1_ADDR, 0, DMI_OP_READ, f"{label}_d1")
        low = await self._dmi_op(SBDATA0_ADDR, 0, DMI_OP_READ, f"{label}_d0")
        return (high << 32) | low

    async def _place_sep(self, tag: str, base: int, written: int | None = None) -> dict:
        """Move the SEP aperture with SEP_GLOBAL_BASE_ADDR, never overlapping the SMC window.

        ``written`` is the value written when it differs from ``base``, the value it reads
        as. SEP_REGION_SIZE is read-only and is not written here. Returns the ports and the
        system-bus readback of both CSRs.
        """
        written = base if written is None else written
        dut = self.dut
        cur = self._ports()
        smc = (cur["smc_base"], cur["smc_size"])
        if _overlap((base, SEP_SIZE), smc) or base + SEP_SIZE > ADDR_SPACE:
            raise AssertionError(
                f"{tag}: SEP window (0x{base:x}, 0x{SEP_SIZE:x}) overlaps the SMC window "
                f"(0x{smc[0]:x}, 0x{smc[1]:x}) or leaves the space"
            )
        if cur["sep_base"] != written:
            await self._sba_write64(SEP_GLOBAL_BASE_ADDR, written, f"{tag}_sep_base")
        await self._until(
            f"{tag}_sep_base_port",
            lambda: _val(dut.sep_xbar_global_base_o) == base,
            PORT_BOUND,
            fatal=False,
        )
        ports = self._ports()
        rb_base = await self._sba_read64(SEP_GLOBAL_BASE_ADDR, f"{tag}_rb_base")
        rb_size = await self._sba_read64(SEP_REGION_SIZE_ADDR, f"{tag}_rb_size")
        placed = {
            "port": (_hx(ports["sep_base"]), _hx(ports["sep_size"])),
            "readback": (_hx(rb_base), _hx(rb_size)),
        }
        self._info(
            f"{tag} SEP aperture written=0x{written:x} base=0x{base:x} size=0x{SEP_SIZE:x} "
            f"placed={placed}"
        )
        return placed

    async def _sep_size_refused(self, tag: str, value: int) -> dict:
        """Offer the read-only SEP_REGION_SIZE a value: the size port and the readback.

        ``_sba_write64`` ends in ``_sba_wait``, which fails the run on ``sberror``, so the
        write completed without an error. The port is sampled REFUSE_SETTLE clk_smu_i edges
        later and after the readback, so a write that took would have reached it.
        """
        await self._sba_write64(SEP_REGION_SIZE_ADDR, value, f"{tag}_sep_size_offer")
        await ClockCycles(self.dut.clk_smu_i, REFUSE_SETTLE)
        readback = await self._sba_read64(SEP_REGION_SIZE_ADDR, f"{tag}_sep_size_rb")
        held = {"port": _hx(self._ports()["sep_size"]), "readback": _hx(readback)}
        self._info(f"{tag} SEP_REGION_SIZE offered 0x{value:x} held={held}")
        return held

    @staticmethod
    def _held_want(size: int) -> dict:
        return {"port": _hx(size), "readback": _hx(size)}

    @staticmethod
    def _placed_want(base: int) -> dict:
        return {"port": (_hx(base), _hx(SEP_SIZE)), "readback": (_hx(base), _hx(SEP_SIZE))}

    async def _fabric_sized(self, addr: int, data: int, size: int, wstrb: int, label: str) -> int:
        """One JTAG2AXI write; samples it until it leaves busy, bounded."""
        port = Jtag2AxiScanPort(self._ptap_scan, self.jtag)
        access = await jtag2axi_start(port, J2A_OP_WRITE, addr, data, wstrb=wstrb, size=size)
        used = 0
        while True:
            status, _ = await jtag2axi_status(port, access)
            used += 1
            if status != J2A_STATUS_BUSY:
                break
            if used >= CAPTURE_POLL_LIMIT:
                self._site(
                    "op_capture", label, CAPTURE_POLL_LIMIT, "captures", used, f"op={status}", True
                )
            await ClockCycles(self.dut.clk_smu_i, CAPTURE_POLL_CLK)
        self._site("op_capture", label, CAPTURE_POLL_LIMIT, "captures", used, f"op={status}", False)
        return status

    async def _txn(
        self,
        label: str,
        *,
        write: bool,
        addr: int,
        beats: int,
        xid: int,
        burst: int = AXI_BURST_INCR,
        size: int = SIZE_8B,
        payload: bytes | None = None,
    ) -> dict:
        """One ext_in transaction; every handshake it caused on ext_in, sep_in and smc_in."""
        mon = self.mon
        c0 = self._counts()
        mk = mon.mark()
        pmk = {name: m.mark() for name, m in self.pmon.items()}
        if write:
            if payload is None:
                payload = bytes((xid + i) & 0xFF for i in range(beats * (1 << size)))
            event = self.master.init_write(
                addr, payload, size=size, prot=PROT_NONSECURE, burst=burst, awid=xid
            )
        else:
            event = self.master.init_read(
                addr, beats * (1 << size), size=size, prot=PROT_NONSECURE, burst=burst, arid=xid
            )
        await self._until(label, event.is_set, XFER_BOUND)
        if write:
            seen = lambda: any(e["bid"] == xid for e in mon.since(mk, "b"))  # noqa: E731
        else:
            seen = lambda: any(  # noqa: E731
                e["rid"] == xid and e["rlast"] == 1 for e in mon.since(mk, "r")
            )
        await self._until(f"{label}_monitor", seen, MON_BOUND)
        c1 = self._counts()
        t = {
            "label": label,
            "addr": addr,
            "xid": xid,
            "burst": burst,
            "len": beats - 1,
            "aw": mon.since(mk, "aw"),
            "w": mon.since(mk, "w"),
            "b": [e for e in mon.since(mk, "b") if e["bid"] == xid],
            "ar": mon.since(mk, "ar"),
            "r": [e for e in mon.since(mk, "r") if e["rid"] == xid],
            "d": {n: self._delta(c0, c1, n) for n in COUNTS},
            "tap_addr": _val(self.dut.sep_xbar_in_ar_addr_o),
            "aw_addr": _val(self.dut.sep_xbar_in_aw_addr_o),
        }
        for name, m in self.pmon.items():
            t[f"{name}_ar"] = _ax(m.since(pmk[name], "ar"), "ar")
            t[f"{name}_aw"] = _ax(m.since(pmk[name], "aw"), "aw")
            t[f"{name}_w"] = len(m.since(pmk[name], "w"))
        self._info(
            f"TXN {label} {'write' if write else 'read'} addr=0x{addr:014x} id=0x{xid:x} "
            f"burst={BURST_NAMES[burst]} len={beats - 1} deltas={t['d']} "
            f"sep_in_ar={t['sep_in_ar']} sep_in_aw={t['sep_in_aw']} smc_in_ar={t['smc_in_ar']} "
            f"smc_in_aw={t['smc_in_aw']} r={[(_rn(e['rresp']), _hx(e['rlast'])) for e in t['r']]} "
            f"b={[_rn(e['bresp']) for e in t['b']]} tap_addr={_hx(t['tap_addr'])} "
            f"aw_addr={_hx(t['aw_addr'])}"
        )
        return t

    @staticmethod
    def _moved(t: dict, *names: str) -> dict:
        """The deltas of ``names`` and the sum of the deltas of every other counter of COUNTS."""
        rest = [v for n, v in t["d"].items() if n not in names]
        others = "X" if "X" in rest else sum(abs(v) for v in rest)
        return {**{n: t["d"][n] for n in names}, "others": others}

    @staticmethod
    def _moved_want(**deltas: int) -> dict:
        return {**deltas, "others": 0}

    @staticmethod
    def _rd_shape(t: dict) -> dict:
        r = t["r"]
        return {
            "beats": len(r),
            "rlast_at": [i for i, e in enumerate(r) if e["rlast"] != 0],
            "x_beats": sum(1 for e in r if None in (e["rresp"], e["rlast"], e["rid"])),
            "ext_ar": len(t["ar"]),
        }

    @staticmethod
    def _rd_want(arlen: int) -> dict:
        return {"beats": arlen + 1, "rlast_at": [arlen], "x_beats": 0, "ext_ar": 1}

    @staticmethod
    def _wr_shape(t: dict) -> dict:
        w, b = t["w"], t["b"]
        wlast_cyc = w[-1]["cyc"] if w else None
        return {
            "w_hs": len(w),
            "wlast_at": [i for i, e in enumerate(w) if e["wlast"] != 0],
            "b_hs": len(b),
            "b_before_wlast": sum(1 for e in b if wlast_cyc is None or e["cyc"] <= wlast_cyc),
            "x_b": sum(1 for e in b if e["bresp"] is None),
        }

    @staticmethod
    def _wr_want(awlen: int) -> dict:
        return {"w_hs": awlen + 1, "wlast_at": [awlen], "b_hs": 1, "b_before_wlast": 0, "x_b": 0}

    @staticmethod
    def _codes(t: dict) -> str:
        if t["r"]:
            return ",".join(_rn(e["rresp"]) for e in t["r"])
        return ",".join(_rn(e["bresp"]) for e in t["b"]) or "none"

    @staticmethod
    def _resp(t: dict) -> list[str]:
        return [_rn(e["rresp"]) for e in t["r"]] if t["r"] else [_rn(e["bresp"]) for e in t["b"]]

    def _word(self, t: dict) -> int | None:
        if not t["r"] or t["r"][0]["rdata"] is None:
            return None
        return (t["r"][0]["rdata"] >> (8 * (t["addr"] % BEAT_BYTES))) & 0xFFFF_FFFF

    def _resp_line(self, tag: str, t: dict) -> str:
        return f"{tag}:{BURST_NAMES[t['burst']]}/len{t['len']}=[{self._codes(t)}]"

    # ------------------------------------------------------------------ steps

    async def _s1_setup(self) -> None:
        dut = self.dut
        sb = self.sb
        await self.cfg.reset_done.wait()
        self.mon = _ExtInMonitor(dut)
        self.pmon = {
            name: _PortMonitor(dut, inst, self.mon) for name, inst in _PORT_INSTANCES.items()
        }
        await RisingEdge(dut.clk_smu_i)
        self._step("S1", "sensing, SMC inbound filter entry 0, SEP debug module, counters")
        self._info(f"SEED: RANDOM_SEED={self.seed} (every value of this leaf is directed)")
        sb.expect_eq("S1 SEP=1 build with the crossbar elaborated", _val(dut.sep_enabled_o), 1)
        idcode = await self._jtag_bringup("s1")
        lc, dbg = await self._posture("s1")
        security = _val(dut.tb_smc_jtag2axi_security_disable)
        statuses = await self._program_inbound0("s1")
        dmactive = await self._activate_debug_module("s1")
        self.ports = self._ports()
        setup = {
            "idcode": _hx(idcode),
            "dbg_disable": dbg,
            "j2a_security_disable": security,
            "inbound0_status": statuses,
            "dmactive": dmactive,
            "ports": tuple(_hx(v) for v in self.ports.values()),
        }
        self._info(f"S1 setup {_kv(setup)} lc_state={_hx(lc)} counters={self._counts()}")
        self._pre(
            "S1 setup access path open, apertures at their RDL reset",
            setup,
            {
                "idcode": _hx(DTP_DEFAULT_IDCODE),
                "dbg_disable": 0,
                "j2a_security_disable": 0,
                "inbound0_status": [J2A_STATUS_SUCCESS] * 3,
                "dmactive": 1,
                "ports": tuple(
                    _hx(v)
                    for v in (
                        SEP_GLOBAL_BASE_RESET,
                        SEP_REGION_SIZE_RESET,
                        SMC_GLOBAL_BASE_RESET,
                        SMC_REGION_SIZE_RESET,
                    )
                ),
            },
        )
        self.master = await make_smu_axi_master(dut, dut.clk_smu_i, smc_primary_reset(dut))
        clear_profile(self.master.driver)
        self._ctrl("SETUP_OK")
        self.steps["S1"] = True

    async def _s2_sep_edges(self) -> None:
        self._step(
            "S2", "SEP base written 0x0400_FFFF, size offered 0x1000_0840; singles at B, E-8 and E"
        )
        placed = await self._place_sep("S2", SEP_B0, written=SEP_B0_WRITTEN)
        held = await self._sep_size_refused("S2", SEP_SIZE_OFFERED)
        self.log.info(
            "OBS-SEP-NOALIGN-LEGAL: written=0x%x base=0x%x size=0x%x base_aligned_to_size=%s "
            "end=0x%x end_4k_aligned=%s port=%s readback=%s (sep_cpu_ctrl.rdl requires a 4 KiB-"
            "aligned base and recommends a 16 MiB-aligned one)",
            SEP_B0_WRITTEN,
            SEP_B0,
            SEP_SIZE,
            SEP_B0 % SEP_SIZE == 0,
            SEP_END0,
            SEP_END0 % 0x1000 == 0,
            placed["port"],
            placed["readback"],
        )
        wr_b = await self._txn(
            "S2_write_base",
            write=True,
            addr=SEP_B0,
            beats=1,
            xid=0x1C,
            payload=BASE_WORD.to_bytes(8, "little"),
        )
        rd_b = await self._txn("S2_read_base", write=False, addr=SEP_B0, beats=1, xid=0x1D)
        rd_below = await self._txn(
            "S2_read_below_base", write=False, addr=SEP_B0 - 8, beats=1, xid=0x1E
        )
        e8 = SEP_END0 - 8
        # A zero payload: SEP-local 0x10FF_FFF8 is not SRAM.
        wr_e8 = await self._txn(
            "S2_write_e8", write=True, addr=e8, beats=1, xid=0x20, payload=bytes(8)
        )
        rd_e8 = await self._txn("S2_read_e8", write=False, addr=e8, beats=1, xid=0x21)
        rd_e = await self._txn("S2_read_e", write=False, addr=SEP_END0, beats=1, xid=0x22)
        wr_e = await self._txn("S2_write_e", write=True, addr=SEP_END0, beats=1, xid=0x23)
        rd_off = await self._txn(
            "S2_read_offered_end", write=False, addr=OFFERED_PROBE, beats=1, xid=0x24
        )
        self.log.info(
            "OBS-SEP-LAST-WORD-RESP: write_0x%x=[%s] read_0x%x=[%s] rdata=%s (SEP-local 0x%x) "
            "smu_axi_out_deltas write=(%s,%s) read=(%s,%s)",
            e8,
            ",".join(self._resp(wr_e8)),
            e8,
            ",".join(self._resp(rd_e8)),
            [_hx(e["rdata"]) for e in rd_e8["r"]],
            SEP_APERTURE_LOCAL_BASE + SEP_SIZE - 8,
            wr_e8["d"][OUT_R],
            wr_e8["d"][OUT_W],
            rd_e8["d"][OUT_R],
            rd_e8["d"][OUT_W],
        )
        self.obs["s2"] = {
            "placed": placed,
            "size_held": held,
            "base_write": (self._moved(wr_b, SEP_AW), _hx(wr_b["aw_addr"]), self._resp(wr_b)),
            "base_read": (
                self._moved(rd_b, SEP_AR),
                self._resp(rd_b),
                [_hx(e["rdata"]) for e in rd_b["r"]],
            ),
            "below_base_read": (self._moved(rd_below), self._resp(rd_below)),
            "e8_write": (self._moved(wr_e8, SEP_AW), _hx(wr_e8["aw_addr"])),
            "e8_read": (self._moved(rd_e8, SEP_AR), _hx(rd_e8["tap_addr"])),
            "e_read": (self._moved(rd_e), self._resp(rd_e)),
            "e_write": (self._moved(wr_e), self._resp(wr_e)),
            "offered_end_read": (self._moved(rd_off), self._resp(rd_off)),
        }
        self._ctrl("SEP_EDGES")
        self.steps["S2"] = True

    async def _s3_rebase(self) -> None:
        self._step("S3", "SEP base 0x0400_1000; write at the base, SEP-local SRAM read")
        placed = await self._place_sep("S3", SEP_B_REBASE)
        wr = await self._txn(
            "S3_write_rebase",
            write=True,
            addr=REBASE_PROBE,
            beats=1,
            xid=0x30,
            payload=REBASE_WORD.to_bytes(8, "little"),
        )
        local = await self._sba_read64(SRAM_LOCAL, "S3_sram_local")
        self._info(
            f"S3 write at 0x{REBASE_PROBE:x} bresp={self._resp(wr)}; SEP-local SRAM "
            f"0x{SRAM_LOCAL:x} reads 0x{local:016x}, written 0x{REBASE_WORD:016x}"
        )
        s2 = self.obs["s2"]
        self._grade(
            "CHK-SEP-NOALIGN",
            {
                "s2_placed": s2["placed"],
                "s2_size_held": s2["size_held"],
                "s2_e8_counted_at_sep": s2["e8_write"][0][SEP_AW],
                "s2_e_counted": s2["e_read"][0]["others"] + s2["e_write"][0]["others"],
                "s2_offered_end_read": s2["offered_end_read"],
                "s3_placed": placed,
                "s3_write": (self._moved(wr, SEP_AW), _hx(wr["aw_addr"])),
                "s3_sram_local": _hx(local),
            },
            {
                "s2_placed": self._placed_want(SEP_B0),
                "s2_size_held": self._held_want(SEP_SIZE),
                "s2_e8_counted_at_sep": 1,
                "s2_e_counted": 0,
                "s2_offered_end_read": (self._moved_want(), [_rn(RESP_DECERR)]),
                "s3_placed": self._placed_want(SEP_B_REBASE),
                "s3_write": (self._moved_want(**{SEP_AW: 1}), _hx(REBASE_PROBE)),
                "s3_sram_local": _hx(REBASE_WORD),
            },
            "0x0400_FFFF written to SEP_GLOBAL_BASE_ADDR reads back and decodes as 0x0400_F000; "
            "at that base SEP_REGION_SIZE and sep_xbar_region_size_o keep "
            "0x0100_0000 after 0x1000_0840 is offered, E-8 routes, E does not and the word 8 "
            "bytes below the offered end answers DECERR at no port; with base 0x0400_1000 the "
            "word written at the base is at SEP-local SRAM 0x1000_0000; OBS-SEP-NOALIGN-LEGAL "
            "logged",
        )
        self._ctrl("SEP_REBASE")
        self.steps["S3"] = True

    async def _s4_sep_past_end(self) -> None:
        self._step("S4", "S2 placement; INCR read and write of 8 beats from E-64")
        placed = await self._place_sep("S4", SEP_B0)
        start = SEP_END0 - 64
        rd = await self._txn("S4_incr_read", write=False, addr=start, beats=8, xid=0x40)
        # A zero payload: the burst lands on SEP-local 0x10FF_FFC0, which is not SRAM.
        wr = await self._txn(
            "S4_incr_write", write=True, addr=start, beats=8, xid=0x41, payload=bytes(64)
        )
        self.log.info(
            "OBS-PAST-END-SEP-RESP: %s %s (beats past E: %d of 8) "
            "smu_axi_out_deltas read=(%s,%s) write=(%s,%s)",
            self._resp_line("read", rd),
            self._resp_line("write", wr),
            sum(1 for k in range(8) if start + 8 * k >= SEP_END0),
            rd["d"][OUT_R],
            rd["d"][OUT_W],
            wr["d"][OUT_R],
            wr["d"][OUT_W],
        )
        self._grade(
            "CHK-SEP-PAST-END",
            {
                "placed": placed,
                "rd_counters": self._moved(rd, SEP_AR),
                "rd_tap_addr": _hx(rd["tap_addr"]),
                "rd_sep_in_ar": rd["sep_in_ar"],
                "rd_shape": self._rd_shape(rd),
                "wr_counters": self._moved(wr, SEP_AW),
                "wr_aw_addr": _hx(wr["aw_addr"]),
                "wr_sep_in_aw": wr["sep_in_aw"],
                "wr_sep_in_w": wr["sep_in_w"],
                "wr_shape": self._wr_shape(wr),
                "bid": [_hx(e["bid"]) for e in wr["b"]],
            },
            {
                "placed": self._placed_want(SEP_B0),
                "rd_counters": self._moved_want(**{SEP_AR: 1}),
                "rd_tap_addr": _hx(start),
                "rd_sep_in_ar": [(_hx(start), 7, "INCR", SIZE_8B)],
                "rd_shape": self._rd_want(7),
                "wr_counters": self._moved_want(**{SEP_AW: 1}),
                "wr_aw_addr": _hx(start),
                "wr_sep_in_aw": [(_hx(start), 7, "INCR", SIZE_8B)],
                "wr_sep_in_w": 8,
                "wr_shape": self._wr_want(7),
                "bid": [_hx(0x41)],
            },
            "INCR ARLEN/AWLEN 7 from E-64: one AR and one AW at sep_in with the first address, 8 R "
            "beats with RLAST on the last only and RID=ARID, 8 W beats and one B with BID=AWID, no "
            "other counter",
        )
        self._ctrl("SEP_PAST_END")
        self.steps["S4"] = True

    async def _s5_wrap_fixed(self) -> None:
        self._step("S5", "WRAP read ARLEN 15 from E-16; FIXED read and write of 4 beats at E-8")
        e16, e8 = SEP_END0 - 16, SEP_END0 - 8
        wrap = await self._txn(
            "S5_wrap_read", write=False, addr=e16, beats=16, xid=0x50, burst=AXI_BURST_WRAP
        )
        frd = await self._txn(
            "S5_fixed_read", write=False, addr=e8, beats=4, xid=0x51, burst=AXI_BURST_FIXED
        )
        fwr = await self._txn(
            "S5_fixed_write",
            write=True,
            addr=e8,
            beats=4,
            xid=0x52,
            burst=AXI_BURST_FIXED,
            payload=bytes(32),
        )
        self.log.info(
            "OBS-WRAP-FIXED-RESP: %s %s %s (WRAP container [0x%x, 0x%x) ends at E=0x%x)",
            self._resp_line("wrap_read", wrap),
            self._resp_line("fixed_read", frd),
            self._resp_line("fixed_write", fwr),
            SEP_END0 - 128,
            SEP_END0,
            SEP_END0,
        )
        self._grade(
            "CHK-WRAP-FIXED",
            {
                "wrap_counters": self._moved(wrap, SEP_AR),
                "wrap_sep_in_ar": wrap["sep_in_ar"],
                "wrap_shape": self._rd_shape(wrap),
                "fixed_rd_counters": self._moved(frd, SEP_AR),
                "fixed_rd_sep_in_ar": frd["sep_in_ar"],
                "fixed_rd_shape": self._rd_shape(frd),
                "fixed_wr_counters": self._moved(fwr, SEP_AW),
                "fixed_wr_sep_in_aw": fwr["sep_in_aw"],
                "fixed_wr_shape": self._wr_shape(fwr),
                "fixed_wr_bid": [_hx(e["bid"]) for e in fwr["b"]],
            },
            {
                "wrap_counters": self._moved_want(**{SEP_AR: 1}),
                "wrap_sep_in_ar": [(_hx(e16), 15, "WRAP", SIZE_8B)],
                "wrap_shape": self._rd_want(15),
                "fixed_rd_counters": self._moved_want(**{SEP_AR: 1}),
                "fixed_rd_sep_in_ar": [(_hx(e8), 3, "FIXED", SIZE_8B)],
                "fixed_rd_shape": self._rd_want(3),
                "fixed_wr_counters": self._moved_want(**{SEP_AW: 1}),
                "fixed_wr_sep_in_aw": [(_hx(e8), 3, "FIXED", SIZE_8B)],
                "fixed_wr_shape": self._wr_want(3),
                "fixed_wr_bid": [_hx(0x52)],
            },
            "WRAP ARLEN 15: one AR at sep_in, 16 beats with RLAST on the last only; FIXED read 4 "
            "beats, FIXED write 4 W beats and one B; no other counter",
        )
        self._ctrl("WRAP_FIXED")
        self.steps["S5"] = True

    async def _s6_carry(self) -> None:
        self._step("S6", "SEP base 0xFF_FFFF_FF00_0000, end 2^56; 8 beats to 2^56")
        placed = await self._place_sep("S6", SEP_B_CARRY)
        rd = await self._txn("S6_carry_read", write=False, addr=CARRY_ADDR, beats=8, xid=0x60)
        wr = await self._txn(
            "S6_carry_write", write=True, addr=CARRY_ADDR, beats=8, xid=0x61, payload=bytes(64)
        )
        self.log.info(
            "OBS-CARRY-RESP: %s %s (base+size=0x%x; SEP-local 0x%x) "
            "smu_axi_out_deltas read=(%s,%s) write=(%s,%s)",
            self._resp_line("read", rd),
            self._resp_line("write", wr),
            SEP_B_CARRY + SEP_SIZE,
            SEP_APERTURE_LOCAL_BASE + CARRY_ADDR - SEP_B_CARRY,
            rd["d"][OUT_R],
            rd["d"][OUT_W],
            wr["d"][OUT_R],
            wr["d"][OUT_W],
        )
        self._grade(
            "CHK-CARRY-BURST",
            {
                "placed": placed,
                "rd_counters": self._moved(rd, SEP_AR),
                "rd_tap_addr": _hx(rd["tap_addr"]),
                "rd_sep_in_ar": rd["sep_in_ar"],
                "rd_shape": self._rd_shape(rd),
                "wr_counters": self._moved(wr, SEP_AW),
                "wr_aw_addr": _hx(wr["aw_addr"]),
                "wr_shape": self._wr_shape(wr),
            },
            {
                "placed": self._placed_want(SEP_B_CARRY),
                "rd_counters": self._moved_want(**{SEP_AR: 1}),
                "rd_tap_addr": _hx(CARRY_ADDR),
                "rd_sep_in_ar": [(_hx(CARRY_ADDR), 7, "INCR", SIZE_8B)],
                "rd_shape": self._rd_want(7),
                "wr_counters": self._moved_want(**{SEP_AW: 1}),
                "wr_aw_addr": _hx(CARRY_ADDR),
                "wr_shape": self._wr_want(7),
            },
            "with base+size = 2^56 the INCR read and write from 0xFF_FFFF_FFFF_FFC0 reach sep_in "
            "(not answered by the crossbar), 8 beats with RLAST on the last only, one B",
        )
        self._ctrl("CARRY")
        self.steps["S6"] = True

    async def _s7_wide_sep(self) -> None:
        self._step("S7", "SEP base 0x1_0000_0000, size offered 0x8000_0000; probes past 16 MiB")
        placed = await self._place_sep("S7", SEP_B_WIDE)
        held = await self._sep_size_refused("S7", SEP_SIZE_WIDE_OFFERED)
        rd = await self._txn("S7_read_past", write=False, addr=WIDE_PAST, beats=1, xid=0x5C)
        wr = await self._txn(
            "S7_write_past",
            write=True,
            addr=WIDE_PAST,
            beats=1,
            xid=0xA3,
            payload=WIDE_WORD.to_bytes(8, "little"),
        )
        edge = await self._txn("S7_read_edge", write=False, addr=WIDE_EDGE, beats=1, xid=0x3A)
        last = await self._txn("S7_read_last", write=False, addr=WIDE_LAST, beats=1, xid=0x3B)
        self.log.info(
            "OBS-WIDE-SEP-RDATA: read_0x%x rdata=%s read_0x%x rdata=%s read_0x%x=[%s] rdata=%s",
            WIDE_PAST,
            [_hx(e["rdata"]) for e in rd["r"]],
            WIDE_EDGE,
            [_hx(e["rdata"]) for e in edge["r"]],
            WIDE_LAST,
            ",".join(self._resp(last)),
            [_hx(e["rdata"]) for e in last["r"]],
        )
        self._grade(
            "CHK-WIDE-SEP",
            {
                "placed": placed,
                "size_held": held,
                "past_rd": (
                    self._moved(rd),
                    self._resp(rd),
                    [_hx(e["rid"]) for e in rd["r"]],
                ),
                "past_wr": (
                    self._moved(wr),
                    self._resp(wr),
                    [_hx(e["bid"]) for e in wr["b"]],
                ),
                "edge_rd": (
                    self._moved(edge),
                    self._resp(edge),
                    [_hx(e["rid"]) for e in edge["r"]],
                ),
                "last_rd": (
                    self._moved(last, SEP_AR),
                    _hx(last["tap_addr"]),
                    [_hx(e["rid"]) for e in last["r"]],
                ),
            },
            {
                "placed": self._placed_want(SEP_B_WIDE),
                "size_held": self._held_want(SEP_SIZE),
                "past_rd": (self._moved_want(), [_rn(RESP_DECERR)], [_hx(0x5C)]),
                "past_wr": (self._moved_want(), [_rn(RESP_DECERR)], [_hx(0xA3)]),
                "edge_rd": (self._moved_want(), [_rn(RESP_DECERR)], [_hx(0x3A)]),
                "last_rd": (self._moved_want(**{SEP_AR: 1}), _hx(WIDE_LAST), [_hx(0x3B)]),
            },
            "SEP_REGION_SIZE and sep_xbar_region_size_o keep 0x0100_0000 after 0x8000_0000 is "
            "offered: B+0x4000_0008 and B+0x4000_0000 answer DECERR with the ID echoed and reach "
            "no crossbar subordinate, and the last word of the 16 MiB window reaches sep_in",
        )
        self._ctrl("WIDE_SEP")
        self.steps["S7"] = True

    async def _s8_smc_phase(self) -> None:
        self._step("S8", "SEP back to 0x0400_F000; SMC REGION_SIZE offered 0x400")
        sep = await self._place_sep("S8", SEP_B0)
        size_status = await self._fabric_sized(
            SMC_REGION_SIZE_REG, SMC_SIZE_OFFERED, SMC_DBG_AXSIZE_4B, 0x0F, "s8_smc_region_size"
        )
        await ClockCycles(self.dut.clk_smu_i, REFUSE_SETTLE)
        rb_status, rb_size = await self._fabric(
            J2A_OP_READ, SMC_REGION_SIZE_REG, 0, "s8_smc_region_size_rb"
        )
        self.ports = self._ports()
        probe = await self._txn(
            "S8_read_offered_end", write=False, addr=SMC_OFFERED_END, beats=1, xid=0x80
        )
        self.obs["s8"] = {
            "sep_placed": sep,
            "j2a_status": (size_status, rb_status),
            "smc_size_readback": _hx(rb_size),
            "smc_ports": (_hx(self.ports["smc_base"]), _hx(self.ports["smc_size"])),
            "offered_end_read": self._moved(probe, SMC_AR),
        }
        self._info(
            f"S8 {_kv(self.obs['s8'])}; REGION_SIZE is read-only (smc_base_config.rdl) and a "
            "write to a read-only register answers OKAY with no effect (memmap.adoc, "
            f'"Generated Register Blocks"); read at 0x{SMC_OFFERED_END:x} '
            f"resp={self._resp(probe)}"
        )
        self._grade(
            "CHK-SMC-SIZE-HELD",
            self.obs["s8"],
            {
                "sep_placed": self._placed_want(SEP_B0),
                "j2a_status": (J2A_STATUS_SUCCESS, J2A_STATUS_SUCCESS),
                "smc_size_readback": _hx(SMC_SIZE),
                "smc_ports": (_hx(SMC_B), _hx(SMC_SIZE)),
                "offered_end_read": self._moved_want(**{SMC_AR: 1}),
            },
            "REGION_SIZE reads back 0x0100_0000 and the SMC base and size ports keep their reset "
            "values after 0x400 is offered over JTAG2AXI, both accesses answer OKAY, and the read "
            "at the SMC base + 0x400 is counted once at smc_in and at no other counter",
        )
        self._ctrl("SMC_PHASE_SET")
        self.steps["S8"] = True

    async def _s9_sep_below(self) -> None:
        self._step("S9", "SEP base 0x3F00_0000 so the SEP end is the SMC base 0x4000_0000")
        placed = await self._place_sep("S9", SEP_B_BELOW)
        w3f8 = await self._txn(
            "S9_write_3f8", write=True, addr=SMC_B - 8, beats=1, xid=0x90, payload=bytes(8)
        )
        r3f8 = await self._txn("S9_read_3f8", write=False, addr=SMC_B - 8, beats=1, xid=0x91)
        r400 = await self._txn("S9_read_400", write=False, addr=SMC_B, beats=1, xid=0x92)
        word0 = await self._txn(
            "S9_smc_word_before", write=False, addr=SMC_WDT_CTRL, beats=1, xid=0x93, size=SIZE_4B
        )
        key = await self._txn(
            "S9_smc_wdt_key",
            write=True,
            addr=SMC_WDT_KEY,
            beats=1,
            xid=0x97,
            size=SIZE_4B,
            payload=WDT_KEY_MAGIC.to_bytes(4, "little"),
        )
        # The last beat is the last word below the SMC base, a 4 KiB boundary.
        start = SMC_B - 8 * BEAT_BYTES
        brd = await self._txn("S9_incr_read", write=False, addr=start, beats=8, xid=0x94)
        bwr = await self._txn("S9_incr_write", write=True, addr=start, beats=8, xid=0x95)
        word1 = await self._txn(
            "S9_smc_word_after", write=False, addr=SMC_WDT_CTRL, beats=1, xid=0x96, size=SIZE_4B
        )
        live_key = await self._txn(
            "S9_smc_live_key",
            write=True,
            addr=SMC_WDT_KEY,
            beats=1,
            xid=0x98,
            size=SIZE_4B,
            payload=WDT_KEY_MAGIC.to_bytes(4, "little"),
        )
        live_wr = await self._txn(
            "S9_smc_live_ctrl",
            write=True,
            addr=SMC_WDT_CTRL,
            beats=1,
            xid=0x99,
            size=SIZE_4B,
            payload=WDT_COREAWAKE.to_bytes(4, "little"),
        )
        live_rd = await self._txn(
            "S9_smc_live_readback", write=False, addr=SMC_WDT_CTRL, beats=1, xid=0x9A, size=SIZE_4B
        )
        live_word = self._word(live_rd)
        self.obs["s9"] = {
            "placed": placed,
            "w3f8": self._moved(w3f8, SEP_AW),
            "r3f8": self._moved(r3f8, SEP_AR),
            "r400": self._moved(r400, SMC_AR),
            "brd": brd,
            "bwr": bwr,
            "words": (self._word(word0), self._word(word1)),
            "word_resp": (self._resp(word0), self._resp(word1)),
            "key_resp": self._resp(key),
            "live": (
                self._resp(live_key),
                self._resp(live_wr),
                self._resp(live_rd),
                None if live_word is None else _hx(live_word & WDT_CTRL_CFG_MASK),
            ),
            "single_resp": (self._resp(w3f8), self._resp(r3f8), self._resp(r400)),
        }
        self._info(
            f"S9 SMC word at 0x{SMC_WDT_CTRL:x} before={_hx(self._word(word0))} "
            f"after={_hx(self._word(word1))} resp={self.obs['s9']['word_resp']} "
            f"key resp={self.obs['s9']['key_resp']}; live control KEY, CTRL=0x{WDT_COREAWAKE:x} "
            f"write and read-back (resp, resp, resp, configuration bits)={self.obs['s9']['live']}"
        )
        self._ctrl("SEP_BELOW")
        self.steps["S9"] = True

    async def _s10_smc_below(self) -> None:
        self._step("S10", "SEP base 0x4100_0000, the SMC end")
        placed = await self._place_sep("S10", SEP_B_ABOVE)
        r7f8 = await self._txn("S10_read_7f8", write=False, addr=SMC_END - 8, beats=1, xid=0xA0)
        r800 = await self._txn("S10_read_800", write=False, addr=SMC_END, beats=1, xid=0xA1)
        start = SMC_END - 8 * BEAT_BYTES
        brd = await self._txn("S10_incr_read", write=False, addr=start, beats=8, xid=0xA2)
        s9 = self.obs["s9"]
        self.log.info(
            "OBS-ADJ-RESP: S9 %s %s write_0x%x=[%s] read_0x%x=[%s] read_0x%x=[%s] "
            "smc_word=[%s]; S10 %s read_0x%x=[%s] read_0x%x=[%s]",
            self._resp_line("sep_below_read", s9["brd"]),
            self._resp_line("sep_below_write", s9["bwr"]),
            SMC_B - 8,
            ",".join(s9["single_resp"][0]),
            SMC_B - 8,
            ",".join(s9["single_resp"][1]),
            SMC_B,
            ",".join(s9["single_resp"][2]),
            ";".join(",".join(r) for r in s9["word_resp"]),
            self._resp_line("smc_below_read", brd),
            SMC_END - 8,
            ",".join(self._resp(r7f8)),
            SMC_END,
            ",".join(self._resp(r800)),
        )
        self._grade(
            "CHK-ADJACENT-SINGLES",
            {
                "sep_below_placed": s9["placed"],
                "sep_below_write_below_smc_base": s9["w3f8"],
                "sep_below_read_below_smc_base": s9["r3f8"],
                "sep_below_read_smc_base": s9["r400"],
                "smc_below_placed": placed,
                "smc_below_read_below_smc_end": self._moved(r7f8, SMC_AR),
                "smc_below_read_smc_end": self._moved(r800, SEP_AR),
            },
            {
                "sep_below_placed": self._placed_want(SEP_B_BELOW),
                "sep_below_write_below_smc_base": self._moved_want(**{SEP_AW: 1}),
                "sep_below_read_below_smc_base": self._moved_want(**{SEP_AR: 1}),
                "sep_below_read_smc_base": self._moved_want(**{SMC_AR: 1}),
                "smc_below_placed": self._placed_want(SEP_B_ABOVE),
                "smc_below_read_below_smc_end": self._moved_want(**{SMC_AR: 1}),
                "smc_below_read_smc_end": self._moved_want(**{SEP_AR: 1}),
            },
            "with adjacent apertures each edge access is counted at exactly the port the "
            "arithmetic selects",
        )
        brd9, bwr9 = s9["brd"], s9["bwr"]
        words = s9["words"]
        self._grade(
            "CHK-ADJACENT-BURST",
            {
                "sep_below_rd_counters": self._moved(brd9, SEP_AR),
                "sep_below_rd_sep_in_ar": brd9["sep_in_ar"],
                "sep_below_rd_shape": self._rd_shape(brd9),
                "sep_below_wr_counters": self._moved(bwr9, SEP_AW),
                "sep_below_wr_shape": self._wr_shape(bwr9),
                "smc_wdt_key_resp": s9["key_resp"],
                "smc_word_same": words[0] is not None and words[0] == words[1],
                "smc_word_resp": s9["word_resp"],
                "smc_ctrl_live_control": s9["live"],
                "smc_below_rd_counters": self._moved(brd, SMC_AR),
                "smc_below_rd_smc_in_ar_len": [a[1] for a in brd["smc_in_ar"]],
                "smc_below_rd_shape": self._rd_shape(brd),
            },
            {
                "sep_below_rd_counters": self._moved_want(**{SEP_AR: 1}),
                "sep_below_rd_sep_in_ar": [(_hx(SMC_B - 8 * BEAT_BYTES), 7, "INCR", SIZE_8B)],
                "sep_below_rd_shape": self._rd_want(7),
                "sep_below_wr_counters": self._moved_want(**{SEP_AW: 1}),
                "sep_below_wr_shape": self._wr_want(7),
                "smc_wdt_key_resp": [_rn(RESP_OKAY)],
                "smc_word_same": True,
                "smc_word_resp": ([_rn(RESP_OKAY)], [_rn(RESP_OKAY)]),
                "smc_ctrl_live_control": (
                    [_rn(RESP_OKAY)],
                    [_rn(RESP_OKAY)],
                    [_rn(RESP_OKAY)],
                    _hx(WDT_COREAWAKE),
                ),
                "smc_below_rd_counters": self._moved_want(**{SMC_AR: 1}),
                "smc_below_rd_smc_in_ar_len": [7],
                "smc_below_rd_shape": self._rd_want(7),
            },
            "a burst ending on the edge of the adjacent aperture is counted only at the port of its first "
            "address with ARLEN+1 beats and RLAST last; with the CORE0 watchdog KEY written OKAY "
            "before the write burst, its CTRL word at 0x4000_0000 reads OKAY and unchanged, and a "
            "KEY-unlocked CTRL write of WDOGCOREAWAKE then reads back changed",
        )
        self._ctrl("SMC_BELOW")
        self.steps["S10"] = True

    async def _s11_smc_past_end(self) -> None:
        dut = self.dut
        self._step("S11", "SEP back at 0x0400_F000; SMC edge singles and bursts, rst_cold_ni")
        placed = await self._place_sep("S11", SEP_B0)
        r7f8 = await self._txn("S11_read_7f8", write=False, addr=SMC_END - 8, beats=1, xid=0xB0)
        w7f8 = await self._txn(
            "S11_write_7f8", write=True, addr=SMC_END - 8, beats=1, xid=0xB1, payload=bytes(8)
        )
        r800 = await self._txn("S11_read_800", write=False, addr=SMC_END, beats=1, xid=0xB2)
        w800 = await self._txn(
            "S11_write_800", write=True, addr=SMC_END, beats=1, xid=0xB3, payload=bytes(8)
        )
        start = SMC_END - 8 * BEAT_BYTES
        brd = await self._txn("S11_incr_read", write=False, addr=start, beats=8, xid=0xB4)
        # A zero payload: the burst is forwarded whole to the SMC.
        bwr = await self._txn(
            "S11_incr_write", write=True, addr=start, beats=8, xid=0xB5, payload=bytes(64)
        )
        self.log.info(
            "OBS-PAST-END-SMC-RESP: %s %s singles read_0x%x=[%s] write_0x%x=[%s]",
            self._resp_line("read", brd),
            self._resp_line("write", bwr),
            SMC_END - 8,
            ",".join(self._resp(r7f8)),
            SMC_END - 8,
            ",".join(self._resp(w7f8)),
        )
        self._grade(
            "CHK-SMC-PAST-END",
            {
                "placed": placed,
                "rd_counters": self._moved(brd, SMC_AR),
                "rd_smc_in_ar_len": [(a[1], a[2]) for a in brd["smc_in_ar"]],
                "rd_shape": self._rd_shape(brd),
                "wr_counters": self._moved(bwr, SMC_AW),
                "wr_smc_in_aw_len": [(a[1], a[2]) for a in bwr["smc_in_aw"]],
                "wr_smc_in_w": bwr["smc_in_w"],
                "wr_shape": self._wr_shape(bwr),
                "bid": [_hx(e["bid"]) for e in bwr["b"]],
            },
            {
                "placed": self._placed_want(SEP_B0),
                "rd_counters": self._moved_want(**{SMC_AR: 1}),
                "rd_smc_in_ar_len": [(7, "INCR")],
                "rd_shape": self._rd_want(7),
                "wr_counters": self._moved_want(**{SMC_AW: 1}),
                "wr_smc_in_aw_len": [(7, "INCR")],
                "wr_smc_in_w": 8,
                "wr_shape": self._wr_want(7),
                "bid": [_hx(0xB5)],
            },
            "INCR ARLEN/AWLEN 7 from 0x40FF_FFC0 up to the SMC end: one AR and one AW at smc_in, 8 "
            "beats with RLAST on the last only and RID=ARID, 8 W beats and one B with BID=AWID, "
            "no other counter",
        )
        s2 = self.obs["s2"]
        self._grade(
            "CHK-END-EXCL",
            {
                "sep_base_write": s2["base_write"],
                "sep_base_read": s2["base_read"],
                "sep_below_base_read": s2["below_base_read"],
                "sep_e8_write": s2["e8_write"],
                "sep_e8_read": s2["e8_read"],
                "sep_e_read": s2["e_read"],
                "sep_e_write": s2["e_write"],
                "smc_last_read": self._moved(r7f8, SMC_AR),
                "smc_last_write": self._moved(w7f8, SMC_AW),
                "smc_end_read": (self._moved(r800), self._resp(r800)),
                "smc_end_write": (self._moved(w800), self._resp(w800)),
            },
            {
                "sep_base_write": (
                    self._moved_want(**{SEP_AW: 1}),
                    _hx(SEP_B0),
                    [_rn(RESP_OKAY)],
                ),
                "sep_base_read": (
                    self._moved_want(**{SEP_AR: 1}),
                    [_rn(RESP_OKAY)],
                    [_hx(BASE_WORD)],
                ),
                "sep_below_base_read": (self._moved_want(), [_rn(RESP_DECERR)]),
                "sep_e8_write": (self._moved_want(**{SEP_AW: 1}), _hx(SEP_END0 - 8)),
                "sep_e8_read": (self._moved_want(**{SEP_AR: 1}), _hx(SEP_END0 - 8)),
                "sep_e_read": (self._moved_want(), [_rn(RESP_DECERR)]),
                "sep_e_write": (self._moved_want(), [_rn(RESP_DECERR)]),
                "smc_last_read": self._moved_want(**{SMC_AR: 1}),
                "smc_last_write": self._moved_want(**{SMC_AW: 1}),
                "smc_end_read": (self._moved_want(), [_rn(RESP_DECERR)]),
                "smc_end_write": (self._moved_want(), [_rn(RESP_DECERR)]),
            },
            "base included, base+size excluded: the SEP base word is written and read back OKAY "
            "and B-8 answers DECERR; E-8 and 0x40FF_FFF8 are counted once at their port, and E "
            "and 0x4100_0000 answer DECERR with no counter moving",
        )
        self._ctrl("SMC_PAST_END")

        await self._cold_reset()
        reset_ports = self._ports()
        sep_rd = await self._txn(
            "S11_cold_sep_read", write=False, addr=COLD_SEP_PROBE, beats=1, xid=0xB6
        )
        smc_addr_reset = SMC_GLOBAL_BASE_RESET + (
            SMC_CHIP_CONFIG_VERSION_LO - SMC_APERTURE_LOCAL_BASE
        )
        smc_rd = await self._txn(
            "S11_cold_smc_read", write=False, addr=smc_addr_reset, beats=1, xid=0xB7, size=SIZE_4B
        )
        self._info(
            f"S11 after rst_cold_ni ports={reset_ports} sep_read={self._resp(sep_rd)} "
            f"smc_read={self._resp(smc_rd)} xbar_rst={_hx(_val(dut.obs_xbar_rst_n_o))}"
        )
        self._pre(
            "S11 rst_cold_ni restores both apertures and one ext_in read reaches each window",
            {
                "ports": tuple(_hx(v) for v in reset_ports.values()),
                "sep_read": self._moved(sep_rd, SEP_AR),
                "smc_read": self._moved(smc_rd, SMC_AR),
            },
            {
                "ports": tuple(
                    _hx(v)
                    for v in (
                        SEP_GLOBAL_BASE_RESET,
                        SEP_REGION_SIZE_RESET,
                        SMC_GLOBAL_BASE_RESET,
                        SMC_REGION_SIZE_RESET,
                    )
                ),
                "sep_read": self._moved_want(**{SEP_AR: 1}),
                "smc_read": self._moved_want(**{SMC_AR: 1}),
            },
        )
        self._ctrl("COLD_RESET_BASELINE")
        self.steps["S11"] = True

    def _fences(self) -> None:
        names = [n for n, _ in self.markers]
        cycles = [c for _, c in self.markers]
        increasing = all(a < b for a, b in zip(cycles, cycles[1:]))
        self._info(f"NONVAC markers={self.markers}")
        self._grade(
            "CHK-NONVAC",
            {"order": names, "strictly_increasing": increasing, "steps": sorted(self.steps)},
            {"order": list(MARKERS), "strictly_increasing": True, "steps": sorted(STEPS)},
            "ordered markers " + " < ".join(f"{n}@{c}" for n, c in self.markers),
        )
        for rec in self.sites:
            self._info(
                f"TIMEOUT-PATH {rec['kind']} {rec['label']}: bound={rec['bound']} {rec['unit']} "
                f"used={rec['used']} {'EXPIRED' if rec['expired'] else 'ok'} on_expiry=fail "
                f"last={rec['last']}"
            )
        expired = [s["label"] for s in self.sites if s["expired"]]
        unbounded = [s["label"] for s in self.sites if not s["bound"]]
        no_last = [s["label"] for s in self.sites if not s["last"]]
        self._grade(
            "CHK-TIMEOUT-PATHS",
            {
                "expired": expired,
                "unbounded": unbounded,
                "without_last_state": no_last,
            },
            {
                "expired": [],
                "unbounded": [],
                "without_last_state": [],
            },
            f"every handshake, system-bus, JTAG2AXI, port and reset wait ({len(self.sites)}) has "
            "a finite bound, a fail-on-expiry path and a last state, and none expired",
        )

    async def run(self) -> None:
        await self._s1_setup()
        await self._s2_sep_edges()
        await self._s3_rebase()
        await self._s4_sep_past_end()
        await self._s5_wrap_fixed()
        await self._s6_carry()
        await self._s7_wide_sep()
        await self._s8_smc_phase()
        await self._s9_sep_below()
        await self._s10_smc_below()
        await self._s11_smc_past_end()
        self._step("S12", f"{len(self.sites)} bounded waits recorded")
        self._fences()
        if self.failures:
            raise AssertionError(f"{len(self.failures)} checker compare(s) failed: {self.failures}")
