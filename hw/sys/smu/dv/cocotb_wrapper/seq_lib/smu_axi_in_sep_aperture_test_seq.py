# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Inbound SMN traffic into the SEP aperture, on the SEP=1 wrapper.

S0..S3 are ``smu_dtp_sep_dm_dmi_test``: the TEST_DEV posture leaves SEP debug
open and the SEP debug module answers on its system bus. With SEP-scope debug
enabled the SEP inbound filter admits all inbound traffic
(``hw/sys/sep/doc/fabric.adoc``, "Traffic Filter Decode").

S4: the system bus writes SEP_REGION_SIZE 0x1100_0000 and SEP_GLOBAL_BASE_ADDR
    0x1400_0000. SEP_REGION_SIZE is read-only at 16 MiB (``sep_cpu_ctrl.rdl``),
    so the size write is ignored: the register reads back 0x0100_0000 over the
    system bus and the aperture ports settle at base 0x1400_0000 and the fixed
    size 0x0100_0000, clear of the SMC window at its reset values. Offset n of the aperture reaches SEP-local 0x1000_0000 + n
    (``fabric.adoc``, "Fabric Topology"), so it covers SEP-local 0x1000_0000
    .. 0x10FF_FFFF. The scratch SRAM is zeroed for 32768 clocks after the SEP
    reset release and an SRAM access in that time waits
    (``hw/sys/sep/doc/reset_controller.adoc``), so the leaf waits that long,
    requires ``sep_reset_n_o`` high in every cycle of the wait, and then reads
    the first and the last SRAM word over ext_in, each OKAY and zero, before
    any access writes the SRAM. This is a guard on the state S5 starts from,
    not a check of the zeroing: the wait starts well after the reset release,
    and an SRAM model whose array starts at zero reads the same.
S5: ext_in round trips into SEP SRAM (local 0x1000_0000, 256 KiB,
    ``sep_addr.h``, offset 0 of the aperture) through the crossbar's SEP port: write-then-read under
    AxID 0x00, 0xFF, 0x55 and 0xAA, under AxCACHE, AxQOS and AxREGION at 0x0
    and 0xF, AxLOCK 0 and 1 and all eight AxPROT encodings, and reads at every
    legal AxSIZE and at the eight byte offsets of a word. Each is OKAY and
    reads back what was written, the narrow reads the bytes of the last word.
S6: INCR bursts of AxLEN 0x00, 0x55, 0xAA and 0xFF write a byte pattern into
    SRAM and read it back OKAY, and the longest reads and writes back OKAY
    again while the master holds RREADY and BREADY back. A four-beat WRAP and
    a four-beat FIXED burst into SRAM are refused: the write is SLVERR and the
    pattern is unchanged, and every R beat of the read is SLVERR
    (``fabric.adoc``, "SRAM").
S7: a write to the entropy pool drain aperture terminates SLVERR
    (``fabric.adoc``: "Writes to it terminate with BRESP=SLVERR"), and a read and
    a write of SEP-local 0x10A0_8000, the first address past the mailbox pages,
    are DECERR (``fabric.adoc``, "Fabric Topology": the peripheral crossbar
    answers every other address in 0x10A0_8000 to 0x10A4_FFFF with DECERR on
    reads and writes).
S8: every aperture address bit reaches the crossbar's SEP port on both
    channels. With the base at 0x1400_0000 a byte is read and written back
    unchanged at offset 0 and at offset 2^k for each k below 24; then the base
    alone moves to 2^k for each k from 24 to 55 (2^30 + 2^24 for k = 30, clear
    of the SMC window at 0x4000_0000) and to 2^56 - 2^24, and a byte is
    touched at offset 0 of each window and at the last byte of the top one;
    the base then returns to its RDL reset value, where a byte at offset 0
    completes too. The aperture ports settle at each programmed base and at
    the fixed size. A passive tap on the SEP inbound port records every AR and
    AW address handshaken there: each walked address arrives on both channels
    and no other address does. Offset 0 of every window is the SEP SRAM base:
    it returns the first S6 pattern byte OKAY and takes the write OKAY. The
    eighteen offsets 2^k below the SRAM size each take a byte of their own
    before any of them is read, and each then returns its own byte while
    offset 0 still returns the pattern byte, so a dropped offset bit shows as
    a byte in the wrong place. Offsets 2^18 to 2^23 are outside the SRAM;
    their arrival at the SEP port is checked and their responses are
    recorded; the write-back there lands on live SEP targets, which is why
    S8 is the last step. With the base at each 2^k, the address with that base bit
    cleared is DECERR on read and write and does not arrive at the SEP port,
    so a decode that ignores the bit fails. Three more addresses outside the
    16 MiB window, the byte below the S4 base, the byte past its end and
    0x2400_0000 (inside a 0x1100_0000 window, which the fixed size rules
    out), are DECERR and do not arrive either (``hw/sys/smu/doc/index.adoc``:
    an ``ext_in`` request that matches neither aperture returns DECERR and
    reaches no subordinate).

S9 (before S8): inbound traffic reaches the external TRNG window (SEP-local
    0x1091_7000, inside the aperture) as the local crossbar's ``ext``
    initiator. No external TRNG is connected, and the integrator guide
    terminates ``ext_trng_axil`` with a DECERR slave then
    (``doc/integrator/src/smu-sep.adoc``, "External TRNG"), and the crypto demux
    answers a burst there with DECERR on every beat
    (``hw/sys/sep/doc/crypto.adoc``, "Single-Beat Access Only"), so every beat
    of every TRNG-window read is DECERR.
    A passive tap on the ext_in pins records every AR and every R beat
    (RID, RRESP, RLAST) and pairs each beat with its AR, so reads are graded
    beat by beat: each AR draws AxLEN + 1 beats closed by RLAST, and the
    tapped reads are exactly the reads offered.
    Every AxID, AxCACHE/AxQOS/AxREGION/AxLOCK corner, AxPROT encoding, AxSIZE
    and burst type ext_in offers at the TRNG window, each read of an
    eight-read train under distinct IDs held in flight, and each of sixty-four
    reads (alternately single and eight-beat bursts) launched with sixty-four
    writes over four IDs and held in flight, is DECERR on every beat. Every
    TRNG-window write (one per cell, the sixty-four held with those reads,
    sixty-four held alone and four whose W trails the first AW by 64 cycles)
    is DECERR too: the DECERR slave answers a single-beat write with DECERR
    (``smu-sep.adoc``, "External TRNG"; ``hw/sys/sep/doc/memory_map.adoc``)
    and a burst never leaves the crypto demux. One cell is not judged on its
    code: the 8-byte single beat with a non-modifiable AxCACHE (bit 1 clear)
    answers SLVERR where those two documents give DECERR for every
    single-beat access, because the 64-to-32 conversion on the TRNG path
    makes two beats of it and the burst splitter refuses a non-modifiable
    burst itself. That is open upstream as issue 4237; until it is decided
    the cell has to be refused (DECERR or SLVERR, on the write and on the
    read) and the log line ``OBSERVE-AXIIN-SEP-TRNG-NONMOD64`` records the
    code. A system-bus read and write of
    offset 0x100 of the SEP external aperture (SEP-local 0x2000_0100, between
    the eFuse SHIM control block and the execute-in-place window of
    ``hw/sys/sep/dv/models/regs/sep_external.rdl``), an address between unit
    windows that the fabric refuses (``hw/sys/sep/doc/memory_map.adoc``), each
    report a bus error. The external aperture and the eFuse SHIM at SEP-local
    0x2000_0000 are outside the 16 MiB aperture, so ext_in does not reach
    them.
S10: sixteen reads and sixteen writes, each under its own ID, are launched into SEP
    SRAM before the first response is taken, with RREADY and BREADY held back;
    every read returns the word written under its ID and every write is OKAY.
S11: the SEP debug module's system bus opens SMC inbound filter entry 0, and
    ext_in reads the SMC's VERSION_LO at its global address. The system bus
    then programs the SMC iDMA through the SEP view of the SMC window, with SMC
    outbound filter entry 0 passing all, to
    copy a block from SEP SRAM, through the crossbar's SMC-to-SEP route, to an
    address outside both apertures, which the crossbar sends to ``ext_out``.
    The destination in the bench responder holds the block ext_in wrote. A
    second copy brings the block back from ``ext_out`` into SEP SRAM over the
    same route, where ext_in reads it, and a system-bus write and read then
    leave on ``ext_out`` from the SEP, where the responder holds the word.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, with_timeout
from ocah_axi_vip import (
    RESP_DECERR,
    RESP_OKAY,
    RESP_SLVERR,
    AxiTimingProfile,
    resp_name,
    worst_resp,
)

from seq_lib.smu_addr_map import (
    INBOUND0_END,
    INBOUND0_FILTER_CONFIG,
    INBOUND0_START,
    OUTBOUND0_END,
    OUTBOUND0_FILTER_CONFIG,
    OUTBOUND0_START,
    SMC_CHIP_CONFIG_VERSION_LO,
    SMC_CHIP_CONFIG_VERSION_LO_RESET,
    c_header_u32,
    smc_addr,
)
from seq_lib.smu_axi_helpers import AXI_TIMEOUT_NS, make_smu_axi_master
from seq_lib.smu_axi_out_addr_len_size_test_seq import DMA_CONFIG_ENABLE_ND
from seq_lib.smu_boundary_regs import smc_base_config_u32
from seq_lib.smu_compose_helpers import hier, sample
from seq_lib.smu_dtp_sep_dm_dmi_test_seq import (
    DMI_OP_READ,
    DMI_OP_WRITE,
    smu_dtp_sep_dm_dmi_test_seq,
)
from seq_lib.smu_dtp_sep_dm_sba_test_seq import (
    OUTBOUND_CFG_OPEN,
    OUTBOUND_END_ADDR,
    OUTBOUND_FILTER_CONFIG,
    OUTBOUND_START_ADDR,
    SBA_POLLS,
    SBADDRESS0_ADDR,
    SBCS_ADDR,
    SBCS_SBACCESS_32,
    SBCS_SBBUSY,
    SBCS_SBERROR_MASK,
    SBCS_SBERROR_SHIFT,
    SBCS_SBERROR_W1C,
    SBCS_SBREADONADDR,
    SBDATA0_ADDR,
    SEP_GLOBAL_BASE_ADDR,
    SEP_GLOBAL_BASE_RESET,
    SEP_REGION_SIZE_ADDR,
    SEP_REGION_SIZE_RESET,
    smu_dtp_sep_dm_sba_test_seq,
)
from seq_lib.smu_filter_helpers import PASS_ALL_END, PASS_RW_CONFIG
from seq_lib.smu_tb_pins import smc_primary_reset, smu_scope

_SEP_ADDR_H = Path(__file__).resolve().parents[6] / "hw/sys/sep/regs/gen/c/sep_addr.h"
SRAM_LOCAL = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_SRAM_BASE_ADDR")
SRAM_SIZE = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_SRAM_SIZE")
ENTROPY_POOL_LOCAL = c_header_u32(_SEP_ADDR_H, "SEP_TOP_ENTROPY_POOL_BASE_ADDR")
SEP_EXTERNAL_LOCAL = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_EXTERNAL_BASE_ADDR")
TRNG_LOCAL = c_header_u32(_SEP_ADDR_H, "SEP_TOP_TRNG_BASE_ADDR")
TRNG_WINDOW = c_header_u32(_SEP_ADDR_H, "SEP_TOP_TRNG_SIZE")
SMC_LOCAL_BASE = smc_base_config_u32("SMC_BASE_CONFIG__LOCAL_BASE__BASE_reset")
DMA_REGS = {
    name: smc_addr(f"SMC_TOP_DMA_CTRL_{name}_BASE_ADDR")
    for name in (
        "CONFIG",
        "DST_ADDRESS_LO",
        "DST_ADDRESS_HI",
        "SRC_ADDRESS_LO",
        "SRC_ADDRESS_HI",
        "LENGTH_LO",
        "LENGTH_HI",
        "DST_STRIDE_LO",
        "DST_STRIDE_HI",
        "SRC_STRIDE_LO",
        "SRC_STRIDE_HI",
        "NUM_REPETITIONS_LO",
        "NUM_REPETITIONS_HI",
        "NEXT_ID_0",
        "DONE_0",
    )
}
DMA_LENGTH = 0x100
DMA_DST = 0x0200_0000
DMA_BACK_OFFSET = 0x800
# A SEP address in the SMU aperture at its sep_cpu_ctrl reset value, which the
# SEP sends out on the SMN (``hw/sys/sep/doc/fabric.adoc``).
SEP_EGRESS = (
    c_header_u32(
        _SEP_ADDR_H.parent / "blocks" / "sep_cpu_ctrl.h",
        "SEP_CPU_CTRL__SMU_GLOBAL_BASE_ADDR__ADDR_reset",
    )
    + 0x1000_6000
)
DMA_POLLS = 64

# Offset n of the aperture reaches SEP-local SEP_INBOUND_LOCAL_BASE + n
# (hw/sys/sep/doc/fabric.adoc, "Fabric Topology"), and SEP_REGION_SIZE is
# read-only at its reset value, 16 MiB (sep_cpu_ctrl.rdl). The base is 16 MiB
# aligned, so the window is [WIN_BASE, WIN_BASE + 16 MiB) onto SEP-local
# 0x1000_0000 .. 0x10FF_FFFF. Other leaves import these names.
SEP_INBOUND_LOCAL_BASE = 0x1000_0000
WIN_BASE = 0x1400_0000
WIN_SIZE = SEP_REGION_SIZE_RESET
# The value S4 writes to SEP_REGION_SIZE, which has to be ignored.
SIZE_WRITE = 0x1100_0000
# The first address past the mailbox pages, which the peripheral crossbar
# answers with DECERR on reads and writes (fabric.adoc, "Fabric Topology").
UNOWNED_LOCAL = 0x10A0_8000
# The scratch SRAM is zeroed one word per clock for 32768 clocks after the SEP
# reset release (hw/sys/sep/doc/reset_controller.adoc); the margin is a bench
# choice.
SRAM_ZERO_WORDS = 32768
SRAM_ZERO_MARGIN = 1024
# The byte S8 writes at SRAM offset 2^k is this plus k: eighteen values, none
# the S6 pattern byte offset 0 holds.
OFFSET_MARK_BASE = 0x80
# The SMC window at its reset values (smc_base_config.h); the SEP and SMC
# ranges must not overlap (hw/sys/smu/doc/index.adoc).
SMC_WIN_BASE = smc_base_config_u32("SMC_BASE_CONFIG__GLOBAL_BASE__BASE_reset")
SMC_WIN_SIZE = smc_base_config_u32("SMC_BASE_CONFIG__REGION_SIZE__SIZE_reset")
AXI_BURST_FIXED = 0
AXI_BURST_INCR = 1
AXI_BURST_WRAP = 2
IDS = (0x00, 0xFF, 0x55, 0xAA)
QUALIFIERS = (
    {"cache": 0x0, "qos": 0x0, "region": 0x0, "lock": 0},
    {"cache": 0xF, "qos": 0xF, "region": 0xF, "lock": 1},
)
BURST_LENS = (0x00, 0x55, 0xAA, 0xFF)
# Cycles the master holds RREADY and BREADY low before each response beat.
RESP_BACKPRESSURE_CYCLES = 4
# First byte of the S6 pattern written under response backpressure.
STALL_PATTERN_BASE = 0x77
# The S6 WRAP and FIXED bursts: four 8-byte beats from the third word of the
# pattern, so the WRAP burst starts inside its 32-byte window, with a payload
# the pattern does not contain.
NON_INCR_BEATS = 4
NON_INCR_OFFSET = 16
NON_INCR_PAYLOAD_BASE = 0xC0
TRAIN = 16
# Cycles the master holds RREADY and BREADY low once a train is launched, long
# enough for the queued responses to fill every buffer back to the SEP port.
TRAIN_HOLD_CYCLES = 600
HELD = 64
# RREADY and BREADY stay low this long after each train starts
# (the VIP's pause countdown), then every response is taken.
HELD_HOLD_CYCLES = 20000
HELD_WAIT_NS = 4 * AXI_TIMEOUT_NS
# A bench choice: every held access has to complete whatever the number of
# AXI IDs in flight, and four IDs keep sixteen accesses on each.
HELD_IDS = 4
# Bit positions of the valid, ready and address fields of the SEP inbound port
# (`smu` net sep_smn_inbound_axi_req/resp): the pulp AXI4 request and response
# structs (vendor/pulp-platform/axi include/axi/typedef.svh) with a 56-bit
# address, 64-bit data, 6-bit ID and 12-bit user; the tap refuses to run on any
# other width.
SEP_IN_REQ_BITS = 302
SEP_IN_RESP_BITS = 110
SEP_IN_AW_VALID = 192
SEP_IN_AW_ADDR = 240
SEP_IN_AR_VALID = 1
SEP_IN_AR_ADDR = 43
SEP_IN_AW_READY = 109
SEP_IN_AR_READY = 108
SEP_IN_ADDR_BITS = 56
W_LAG_CYCLES = 64
W_LAG_WRITES = 4
# The TRNG-window offset of the one cell S9 does not judge on its error code:
# an 8-byte single beat whose AxCACHE is non-modifiable (bit 1 clear). An
# address of its own keeps its R beat and its write response apart from the
# cells graded DECERR.
NONMOD64_OFFSET = 0x80
AXI_CACHE_MODIFIABLE = 0x2


def _read_beats(addr: int, nbytes: int, size: int) -> int:
    """Beats of a read of ``nbytes`` from ``addr`` at AxSIZE ``size`` (AMBA AXI, A3.4)."""
    lane = 1 << size
    return (nbytes + addr % lane + lane - 1) // lane


def _split_bursts(
    ars: list[tuple[int, int, int]], beats: list[tuple[int, int, int]]
) -> tuple[list[tuple[int, tuple[int, ...]]], list[str]]:
    """Pair R beats with the AR each belongs to.

    ``ars`` holds (arid, araddr, arlen) and ``beats`` (rid, rresp, rlast), each
    in handshake order. Beats under one ID return in the order of that ID's
    ARs (AMBA AXI, A5.3). Returns (araddr, per-beat RRESP) for every AR, and
    every departure from AxLEN + 1 beats closed by RLAST on the last one.
    """
    queues: dict[int, list[tuple[int, int]]] = {}
    for arid, araddr, arlen in ars:
        queues.setdefault(arid, []).append((araddr, arlen + 1))
    by_id: dict[int, list[tuple[int, int]]] = {}
    for rid, rresp, rlast in beats:
        by_id.setdefault(rid, []).append((rresp, rlast))
    bursts: list[tuple[int, tuple[int, ...]]] = []
    errors: list[str] = []
    for rid in sorted(set(queues) | set(by_id)):
        stream = by_id.get(rid, [])
        pos = 0
        for araddr, want in queues.get(rid, []):
            got = stream[pos : pos + want]
            pos += len(got)
            lasts = [last for _, last in got]
            if len(got) != want or lasts != [0] * (want - 1) + [1]:
                errors.append(f"id 0x{rid:x} addr 0x{araddr:x}: {want} beats wanted, rlast {lasts}")
            bursts.append((araddr, tuple(code for code, _ in got)))
        if pos != len(stream):
            errors.append(f"id 0x{rid:x}: {len(stream) - pos} R beats with no AR")
    return bursts, errors


def sep_global(local: int) -> int:
    """The global address at which the WIN_BASE aperture reaches SEP-local ``local``.

    A SEP-local address outside the 16 MiB the aperture covers has no global address: it is
    refused here, so that a request meant for the SEP cannot be answered by the SMU crossbar
    instead and still be graded.
    """
    offset = local - SEP_INBOUND_LOCAL_BASE
    if not 0 <= offset < WIN_SIZE:
        raise AssertionError(
            f"SEP-local 0x{local:x} is not reachable inbound: the aperture covers "
            f"0x{SEP_INBOUND_LOCAL_BASE:x} .. 0x{SEP_INBOUND_LOCAL_BASE + WIN_SIZE - 1:x}"
        )
    return WIN_BASE + offset


class smu_axi_in_sep_aperture_test_seq(smu_dtp_sep_dm_sba_test_seq):
    """Inbound SMN traffic across the SEP aperture, programmed over the SEP debug bus."""

    def __init__(self, test) -> None:
        super().__init__(test)
        self.steps: dict[str, bool] = {}

    def _global(self, local: int) -> int:
        return sep_global(local)

    async def _ax(self, master, *, write: bool, addr: int, payload, label: str, **attrs):
        if write:
            event = master.init_write(addr, payload, **attrs)
        else:
            event = master.init_read(addr, payload, **attrs)
        try:
            await with_timeout(event.wait(), AXI_TIMEOUT_NS, "ns")
        except Exception as exc:
            raise AssertionError(f"TIMEOUT {label} addr=0x{addr:x} attrs={attrs}: {exc}") from exc
        raw = event.data
        resp = worst_resp(getattr(raw, "resp", None))
        data = bytes(getattr(raw, "data", b""))
        rid = getattr(raw, "id", None)
        return resp, data, rid

    async def _window(self, jtag, base: int, size: int | None = None) -> None:
        """Program the aperture base; a ``size`` other than the fixed one is written first.

        SEP_REGION_SIZE is read-only, so such a write has to be ignored: the register has to
        read back its reset value over the system bus and the size port has to stay there.
        The fixed size itself is not written.
        """
        size_written = size is not None and size != SEP_REGION_SIZE_RESET
        if size_written:
            await self._sba_write64(jtag, SEP_REGION_SIZE_ADDR, size)
            readback = await self._sba_read64(jtag, SEP_REGION_SIZE_ADDR)
            self._log(
                f"SEP_REGION_SIZE reads back 0x{readback:x} over the system bus after the "
                f"write of 0x{size:x}"
            )
            if readback != SEP_REGION_SIZE_RESET:
                raise AssertionError(
                    f"SEP_REGION_SIZE reads back 0x{readback:x} after the write of 0x{size:x}, "
                    f"want the read-only 0x{SEP_REGION_SIZE_RESET:x}"
                )
        await self._sba_write64(jtag, SEP_GLOBAL_BASE_ADDR, base)
        # The base port follows the later write, so the size port is sampled
        # after any effect of the size write would have reached it.
        settled = (
            await self._port_settles("sep_global_base_o", base),
            await self._port_settles("sep_region_size_o", SEP_REGION_SIZE_RESET),
        )
        self._log(
            f"SEP aperture ports base=0x{settled[0]:x} size=0x{settled[1]:x} after base "
            f"0x{base:x}" + (f" and size write 0x{size:x}" if size_written else "")
        )
        if settled != (base, SEP_REGION_SIZE_RESET):
            raise AssertionError(
                f"SEP aperture ports settled at 0x{settled[0]:x}/0x{settled[1]:x}, want base "
                f"0x{base:x} and the fixed size 0x{SEP_REGION_SIZE_RESET:x}"
            )

    async def _sram_zero_wait(self, master) -> None:
        """Guard the state S5 starts from: SEP out of reset and the SRAM ends reading zero.

        The wait is as long as the scratch SRAM zeroing that follows the SEP reset release.
        It starts well after that release, and an SRAM model whose array starts at zero
        reads the same, so this does not grade the zeroing; it stops the leaf when the SEP
        reset falls in the wait or the SRAM is not in the state the later steps assume.
        """
        wait = SRAM_ZERO_WORDS + SRAM_ZERO_MARGIN
        low = 0
        for _ in range(wait):
            low += sample(self.dut.sep_reset_n_o, "sep_reset_n_o") != 1
            await ClockCycles(self.dut.clk_smu_i, 1)
        low += sample(self.dut.sep_reset_n_o, "sep_reset_n_o") != 1
        # The first ext_in accesses read the first and the last word the
        # zeroing wrote, before any access writes the SRAM.
        zeroed = {}
        for name, local in (("first", SRAM_LOCAL), ("last", SRAM_LOCAL + SRAM_SIZE - 8)):
            resp, data, _ = await self._ax(
                master,
                write=False,
                addr=self._global(local),
                payload=8,
                size=3,
                label=f"zeroed_{name}",
            )
            zeroed[name] = (resp, data.hex())
        self._log(
            f"OBSERVATION S4 SRAM zeroing wait: {wait} clk_smu_i cycles, sep_reset_n_o low in "
            f"{low} samples; SRAM word (resp, data) after it={zeroed}"
        )
        if low or zeroed != dict.fromkeys(zeroed, (RESP_OKAY, bytes(8).hex())):
            raise AssertionError(
                f"GUARD S4 SRAM start state: sep_reset_n_o low in {low} samples of the wait, SRAM words "
                f"{zeroed}, want OKAY and zero"
            )

    async def _round_trips(self, master, sb) -> None:
        bad = []
        addr = self._global(SRAM_LOCAL)
        cells = [{"id": i} for i in IDS]
        cells += [dict(q) for q in QUALIFIERS]
        cells += [{"prot": p} for p in range(8)]
        for n, attrs in enumerate(cells):
            word = (0x5A5A_0000_5A00_0000 | n).to_bytes(8, "little")
            resp_w, _, _ = await self._ax(
                master, write=True, addr=addr, payload=word, label=f"rt_wr{n}", **attrs
            )
            resp_r, data, _ = await self._ax(
                master, write=False, addr=addr, payload=8, label=f"rt_rd{n}", **attrs
            )
            if resp_w != RESP_OKAY or resp_r != RESP_OKAY or data[:8] != word:
                bad.append((attrs, resp_w, resp_r, data[:8].hex()))
        # The last cell's word is what the narrow reads below return.
        for size in range(4):
            resp, data, _ = await self._ax(
                master, write=False, addr=addr, payload=1 << size, size=size, label=f"sz{size}"
            )
            if resp != RESP_OKAY or data[: 1 << size] != word[: 1 << size]:
                bad.append(({"size": size}, resp, data[: 1 << size].hex()))
        for offset in range(8):
            resp, data, _ = await self._ax(
                master, write=False, addr=addr + offset, payload=1, size=0, label=f"off{offset}"
            )
            if resp != RESP_OKAY or data[:1] != word[offset : offset + 1]:
                bad.append(({"offset": offset}, resp, data[:1].hex()))
        self._log(f"CHK-AXIIN-SEP-ROUND-TRIP cells={len(cells) + 12} mismatches={bad}")
        sb.expect_eq("CHK-AXIIN-SEP-ROUND-TRIP", bad, [], evidence="CHK-AXIIN-SEP-ROUND-TRIP")
        self.steps["S5"] = True

    async def _bursts(self, master, sb) -> None:
        bad = []
        base = self._global(SRAM_LOCAL)
        for length in BURST_LENS:
            beats = length + 1
            pattern = bytes((length + i) & 0xFF for i in range(beats * 8))
            resp_w, _, _ = await self._ax(
                master, write=True, addr=base, payload=pattern, size=3, label=f"incr_wr{length}"
            )
            resp_r, data, _ = await self._ax(
                master, write=False, addr=base, payload=beats * 8, size=3, label=f"incr_rd{length}"
            )
            if resp_w != RESP_OKAY or resp_r != RESP_OKAY or data != pattern:
                bad.append(("INCR", length, resp_w, resp_r))
        length = BURST_LENS[-1]
        pattern = bytes((STALL_PATTERN_BASE + i) & 0xFF for i in range((length + 1) * 8))
        master.driver.set_timing(
            AxiTimingProfile(
                r_ready_delay=RESP_BACKPRESSURE_CYCLES, b_ready_delay=RESP_BACKPRESSURE_CYCLES
            )
        )
        try:
            resp_w, _, _ = await self._ax(
                master, write=True, addr=base, payload=pattern, size=3, label="stall_wr"
            )
            resp_r, data, _ = await self._ax(
                master, write=False, addr=base, payload=len(pattern), size=3, label="stall_rd"
            )
        finally:
            master.driver.set_timing(AxiTimingProfile())
        if resp_w != RESP_OKAY or resp_r != RESP_OKAY or data != pattern:
            bad.append(("INCR under RREADY/BREADY backpressure", resp_w, resp_r))
        bad += await self._non_incr_bursts(master, base, pattern)
        self._log(f"CHK-AXIIN-SEP-BURST mismatches={bad}")
        sb.expect_eq("CHK-AXIIN-SEP-BURST", bad, [], evidence="CHK-AXIIN-SEP-BURST")
        self.steps["S6"] = True

    async def _non_incr_bursts(self, master, base: int, pattern: bytes) -> list:
        """WRAP and FIXED bursts into SRAM: SLVERR on B and on every R beat, SRAM unchanged."""
        bad = []
        seen = []
        start = base + NON_INCR_OFFSET
        nbytes = NON_INCR_BEATS * 8
        payload = bytes((NON_INCR_PAYLOAD_BASE + i) & 0xFF for i in range(nbytes))
        ars: list[tuple[int, int, int]] = []
        r_beats: list[tuple[int, int, int]] = []
        tap = cocotb.start_soon(self._ext_in_read_tap(ars, r_beats))
        try:
            for name, burst in (("WRAP", AXI_BURST_WRAP), ("FIXED", AXI_BURST_FIXED)):
                resp_w, _, _ = await self._ax(
                    master,
                    write=True,
                    addr=start,
                    payload=payload,
                    size=3,
                    burst=burst,
                    label=f"{name.lower()}_wr",
                )
                resp_r, _, _ = await self._ax(
                    master,
                    write=False,
                    addr=start,
                    payload=nbytes,
                    size=3,
                    burst=burst,
                    label=f"{name.lower()}_rd",
                )
                resp_after, data, _ = await self._ax(
                    master,
                    write=False,
                    addr=base,
                    payload=len(pattern),
                    size=3,
                    label=f"{name.lower()}_after",
                )
                seen.append((name, resp_name(resp_w), resp_name(resp_r), resp_name(resp_after)))
                if resp_w != RESP_SLVERR or resp_r != RESP_SLVERR:
                    bad.append((name, "response", resp_w, resp_r))
                if resp_after != RESP_OKAY or data != pattern:
                    bad.append((name, "SRAM changed", resp_after, data[:nbytes].hex()))
        finally:
            tap.cancel()
        bursts, tap_errors = _split_bursts(ars, r_beats)
        refused = [codes for araddr, codes in bursts if araddr == start]
        self._log(
            f"CHK-AXIIN-SEP-BURST non-INCR (burst, BRESP, RRESP, INCR readback)={seen} "
            f"tapped R beats={refused} tap errors={tap_errors}"
        )
        if tap_errors or refused != [(RESP_SLVERR,) * NON_INCR_BEATS] * 2:
            bad.append(("non-INCR R beats", refused, tap_errors))
        return bad

    async def _errors(self, master, sb) -> None:
        pool_w, _, _ = await self._ax(
            master,
            write=True,
            addr=self._global(ENTROPY_POOL_LOCAL),
            payload=bytes(8),
            size=3,
            label="pool_wr",
        )
        unowned_r, _, _ = await self._ax(
            master,
            write=False,
            addr=self._global(UNOWNED_LOCAL),
            payload=8,
            size=3,
            label="unowned_rd",
        )
        unowned_w, _, _ = await self._ax(
            master,
            write=True,
            addr=self._global(UNOWNED_LOCAL),
            payload=bytes(8),
            size=3,
            label="unowned_wr",
        )
        self._log(
            f"CHK-AXIIN-SEP-ERRORS entropy pool write resp={pool_w} "
            f"unowned read resp={unowned_r} unowned write resp={unowned_w}"
        )
        sb.expect_eq(
            "CHK-AXIIN-SEP-ERRORS",
            (pool_w, unowned_r, unowned_w),
            (RESP_SLVERR, RESP_DECERR, RESP_DECERR),
            evidence="CHK-AXIIN-SEP-ERRORS",
        )
        self.steps["S7"] = True

    async def _touch(self, master, addr: int) -> tuple[int, bytes, int]:
        """Read one byte, then write the same byte back; return both responses and the byte."""
        resp_r, data, _ = await self._ax(
            master, write=False, addr=addr, payload=1, size=0, label=f"rd@{addr:x}"
        )
        resp_w, _, _ = await self._ax(
            master,
            write=True,
            addr=addr,
            payload=data[:1] or bytes(1),
            size=0,
            label=f"wr@{addr:x}",
        )
        return resp_r, data[:1], resp_w

    async def _sep_port_tap(self, seen: dict[str, set[int]], hits: list[int] | None = None) -> None:
        """Record every AW and AR address handshaken on the SEP inbound port.

        ``hits`` takes each handshaken address in order, so a caller counts the
        arrivals of one access.
        """
        smu = smu_scope(self.dut)
        req = hier(smu, "sep_smn_inbound_axi_req")
        resp = hier(smu, "sep_smn_inbound_axi_resp")
        if (len(req), len(resp)) != (SEP_IN_REQ_BITS, SEP_IN_RESP_BITS):
            raise AssertionError(
                f"SEP inbound port is {len(req)}/{len(resp)} bits, the tap decodes "
                f"{SEP_IN_REQ_BITS}/{SEP_IN_RESP_BITS}"
            )

        def field(bits: str, lsb: int, width: int, name: str) -> int:
            text = bits[len(bits) - lsb - width : len(bits) - lsb]
            if set(text) - {"0", "1"}:
                raise AssertionError(f"X/Z on SEP inbound {name}: {text}")
            return int(text, 2)

        while True:
            await RisingEdge(self.dut.clk_smu_i)
            q = str(req.value)
            r = str(resp.value)
            for chan, valid, ready, addr in (
                ("aw", SEP_IN_AW_VALID, SEP_IN_AW_READY, SEP_IN_AW_ADDR),
                ("ar", SEP_IN_AR_VALID, SEP_IN_AR_READY, SEP_IN_AR_ADDR),
            ):
                if field(q, valid, 1, f"{chan}_valid") and field(r, ready, 1, f"{chan}_ready"):
                    arrival = field(q, addr, SEP_IN_ADDR_BITS, f"{chan}.addr")
                    seen[chan].add(arrival)
                    if hits is not None:
                        hits.append(arrival)

    async def _ext_in_read_tap(
        self, ars: list[tuple[int, int, int]], beats: list[tuple[int, int, int]]
    ) -> None:
        """Record every AR and every R beat handshaken on the ext_in pins."""
        dut = self.dut
        while True:
            await RisingEdge(dut.clk_smu_i)
            if sample(dut.ext_in_arvalid, "ext_in_arvalid") and sample(
                dut.ext_in_arready, "ext_in_arready"
            ):
                ars.append(
                    (
                        sample(dut.ext_in_arid, "ext_in_arid"),
                        sample(dut.ext_in_araddr, "ext_in_araddr"),
                        sample(dut.ext_in_arlen, "ext_in_arlen"),
                    )
                )
            if sample(dut.ext_in_rvalid, "ext_in_rvalid") and sample(
                dut.ext_in_rready, "ext_in_rready"
            ):
                beats.append(
                    (
                        sample(dut.ext_in_rid, "ext_in_rid"),
                        sample(dut.ext_in_rresp, "ext_in_rresp"),
                        sample(dut.ext_in_rlast, "ext_in_rlast"),
                    )
                )

    async def _address_bits(self, master, jtag, sb) -> None:
        touched = {}
        issued: dict[str, int] = {}
        seen: dict[str, set[int]] = {"aw": set(), "ar": set()}
        hits: list[int] = []
        tap = cocotb.start_soon(self._sep_port_tap(seen, hits))

        async def refused(addr: int) -> tuple[tuple[int, int], int]:
            """Touch an address no aperture holds: (read, write) responses and SEP arrivals."""
            before = len(hits)
            resps = (await self._touch(master, addr))[::2]
            return resps, len(hits) - before

        # Offset bits: the 24 bits the 16 MiB window spans, at the S4 base.
        await self._window(jtag, WIN_BASE)
        sram_base = ["offset 0x0"]
        marks = {}
        issued["offset 0x0"] = WIN_BASE
        for k in range(SEP_REGION_SIZE_RESET.bit_length() - 1):
            issued[f"offset 2^{k}"] = WIN_BASE + (1 << k)
            if (1 << k) < SRAM_SIZE:
                marks[f"offset 2^{k}"] = bytes([OFFSET_MARK_BASE + k])
        # Every SRAM offset 2^k first takes its own byte; offset 0 is then read,
        # still the S6 pattern byte, and each offset has to return its own
        # byte, so an offset bit the path drops shows as a byte in the wrong
        # place.
        wrote = {}
        for key, mark in marks.items():
            wrote[key], _, _ = await self._ax(
                master, write=True, addr=issued[key], payload=mark, size=0, label=f"mark {key}"
            )
        touched["offset 0x0"] = await self._touch(master, WIN_BASE)
        for key in marks:
            resp_r, data, _ = await self._ax(
                master, write=False, addr=issued[key], payload=1, size=0, label=f"read {key}"
            )
            touched[key] = (resp_r, data[:1], wrote[key])
        for key in issued:
            if key not in touched:
                touched[key] = await self._touch(master, issued[key])
        # Three addresses the fixed 16 MiB window does not hold.
        outside = {
            "below base": WIN_BASE - 1,
            "past end": WIN_BASE + SEP_REGION_SIZE_RESET,
            "old-size SRAM": WIN_BASE + SRAM_LOCAL,
        }
        missed = {key: await refused(addr) for key, addr in outside.items()}
        # Base bits: one window per base bit above the offset bits, and the
        # highest aligned base, which sets them all.
        top = (1 << SEP_IN_ADDR_BITS) - SEP_REGION_SIZE_RESET
        bases = {}
        # The address of each one-bit base with that bit cleared: outside the
        # window while the bit is decoded.
        cleared: dict[str, int] = {}
        unset = {}
        for k in range(SEP_REGION_SIZE_RESET.bit_length() - 1, SEP_IN_ADDR_BITS):
            base = 1 << k
            if base < SMC_WIN_BASE + SMC_WIN_SIZE and SMC_WIN_BASE < base + SEP_REGION_SIZE_RESET:
                base |= SEP_REGION_SIZE_RESET
            bases[f"base 2^{k}"] = base
            cleared[f"base 2^{k}"] = base ^ (1 << k)
        bases["base top"] = top
        bases["base reset"] = SEP_GLOBAL_BASE_RESET
        for key, base in bases.items():
            if base < SMC_WIN_BASE + SMC_WIN_SIZE and SMC_WIN_BASE < base + SEP_REGION_SIZE_RESET:
                raise AssertionError(f"S8 {key} 0x{base:x} overlaps the SMC window")
            await self._window(jtag, base)
            issued[key] = base
            touched[key] = await self._touch(master, base)
            sram_base.append(key)
            if key in cleared:
                probe = cleared[key]
                if SMC_WIN_BASE <= probe < SMC_WIN_BASE + SMC_WIN_SIZE:
                    raise AssertionError(f"S8 {key} probe 0x{probe:x} is in the SMC window")
                unset[key] = await refused(probe)
            if key == "base top":
                issued["top last byte"] = top + SEP_REGION_SIZE_RESET - 1
                touched["top last byte"] = await self._touch(master, issued["top last byte"])
        tap.cancel()
        arrived = {key: (addr in seen["ar"], addr in seen["aw"]) for key, addr in issued.items()}
        strays = sorted((seen["ar"] | seen["aw"]) - set(issued.values()))
        self._log(
            "OBSERVATION CHK-AXIIN-SEP-ADDRESS-BITS (read resp, byte, write resp) per walked "
            f"address {touched}"
        )
        # Offset 0 of every window is the SEP SRAM base, still holding the first
        # byte of the S6 stall pattern; every offset below the SRAM size is SRAM.
        base_want = (RESP_OKAY, bytes([STALL_PATTERN_BASE]), RESP_OKAY)
        none_want = ((RESP_DECERR, RESP_DECERR), 0)
        decoded = {key: touched[key] for key in sram_base}
        marked = {key: touched[key] for key in marks}
        marks_want = {key: (RESP_OKAY, mark, RESP_OKAY) for key, mark in marks.items()}
        absent = [key for key, both in arrived.items() if both != (True, True)]
        base_bad = [key for key, got in decoded.items() if got != base_want]
        mark_bad = {key: got for key, got in marked.items() if got != marks_want[key]}
        unset_bad = {key: got for key, got in unset.items() if got != none_want}
        self._log(
            f"CHK-AXIIN-SEP-ADDRESS-BITS {len(issued)} walked addresses; not arrived on both "
            f"channels at the SEP port={absent} strays={[hex(a) for a in strays]}; "
            f"{len(decoded)} SRAM base touches not OKAY with byte 0x{STALL_PATTERN_BASE:02x}="
            f"{base_bad}; {len(marked)} SRAM offsets not returning their own byte={mark_bad}; "
            f"{len(unset)} base-bit-cleared addresses not ((DECERR, DECERR), 0 arrivals)="
            f"{unset_bad}; outside the window ((read, write), arrivals)={missed}"
        )
        sb.expect_eq(
            "CHK-AXIIN-SEP-ADDRESS-BITS",
            (arrived, strays, decoded, marked, unset, missed),
            (
                dict.fromkeys(issued, (True, True)),
                [],
                dict.fromkeys(sram_base, base_want),
                marks_want,
                dict.fromkeys(cleared, none_want),
                dict.fromkeys(outside, none_want),
            ),
            evidence="CHK-AXIIN-SEP-ADDRESS-BITS",
        )
        self.steps["S8"] = True

    async def _sba_write_status(self, jtag, addr: int, data: int) -> int:
        """A 32-bit system-bus write; returns sberror, cleared again."""
        await self._dmi(jtag, SBCS_ADDR, SBCS_SBACCESS_32 | SBCS_SBERROR_W1C, DMI_OP_WRITE)
        await self._dmi(jtag, SBADDRESS0_ADDR, addr, DMI_OP_WRITE)
        await self._dmi(jtag, SBDATA0_ADDR, data, DMI_OP_WRITE)
        sbcs = SBCS_SBBUSY
        for _ in range(SBA_POLLS):
            sbcs = await self._dmi(jtag, SBCS_ADDR, 0, DMI_OP_READ)
            if not sbcs & SBCS_SBBUSY:
                break
        await self._dmi(jtag, SBCS_ADDR, SBCS_SBERROR_W1C, DMI_OP_WRITE)
        return (sbcs >> SBCS_SBERROR_SHIFT) & SBCS_SBERROR_MASK

    async def _sba_read_status(self, jtag, addr: int) -> int:
        """A 32-bit system-bus read; returns sberror, cleared again."""
        await self._dmi(
            jtag,
            SBCS_ADDR,
            SBCS_SBACCESS_32 | SBCS_SBREADONADDR | SBCS_SBERROR_W1C,
            DMI_OP_WRITE,
        )
        await self._dmi(jtag, SBADDRESS0_ADDR, addr, DMI_OP_WRITE)
        sbcs = SBCS_SBBUSY
        for _ in range(SBA_POLLS):
            sbcs = await self._dmi(jtag, SBCS_ADDR, 0, DMI_OP_READ)
            if not sbcs & SBCS_SBBUSY:
                break
        await self._dmi(jtag, SBCS_ADDR, SBCS_SBERROR_W1C, DMI_OP_WRITE)
        return (sbcs >> SBCS_SBERROR_SHIFT) & SBCS_SBERROR_MASK

    async def _external_initiator(self, master, jtag, sb) -> None:
        """S9: inbound traffic into the external TRNG window."""
        trng = self._global(TRNG_LOCAL)
        ars: list[tuple[int, int, int]] = []
        r_beats: list[tuple[int, int, int]] = []
        tap = cocotb.start_soon(self._ext_in_read_tap(ars, r_beats))
        cells = [(trng, {"id": i}) for i in (0x04, 0xFF, 0x00)]
        # Both qualifier corners as 8-byte single beats (the VIP's AxSIZE 3),
        # then as 4-byte ones. hw/sys/sep/doc/memory_map.adoc and
        # doc/integrator/src/smu-sep.adoc ("External TRNG") give DECERR for
        # every single-beat access. The 8-byte beat with a non-modifiable
        # AxCACHE answers SLVERR instead: the 64-to-32 conversion on the TRNG
        # path makes two beats of it, and the burst splitter refuses a
        # non-modifiable burst itself. Which code is right is open upstream
        # (issue 4237), so that cell is graded as refused and its code logged.
        nonmod64 = trng + NONMOD64_OFFSET
        cells += [
            (trng if q["cache"] & AXI_CACHE_MODIFIABLE else nonmod64, dict(q)) for q in QUALIFIERS
        ]
        cells += [(trng, {**q, "size": 2}) for q in QUALIFIERS]
        cells += [(trng, {"prot": p, "size": 2}) for p in range(8)]
        cells += [
            (trng + off, {"size": size}) for size, off in ((0, 1), (1, 2), (0, 3), (2, 4), (3, 0))
        ]
        cells += [(trng, {"size": 3, "beats": 4, "burst": AXI_BURST_INCR})]
        cells += [(trng, {"size": 3, "beats": 4, "burst": AXI_BURST_WRAP})]
        cells += [(trng, {"size": 3, "beats": 2, "burst": AXI_BURST_FIXED})]
        cells += [(trng, {"size": 3, "beats": 256, "burst": AXI_BURST_INCR})]
        # The response of each TRNG-window write, graded with the reads.
        trng_writes: list[int] = []
        nonmod64_write: list[int] = []
        # (address, beats) of every read offered; the ext_in tap supplies the
        # RRESP of each of its beats.
        issued: list[tuple[int, int]] = []
        for n, (addr, attrs) in enumerate(cells):
            attrs = dict(attrs)
            beats = attrs.pop("beats", 1)
            nbytes = beats * (1 << attrs.get("size", 3))
            for write in (True, False):
                resp, _, _ = await self._ax(
                    master,
                    write=write,
                    addr=addr,
                    payload=bytes(nbytes) if write else nbytes,
                    label=f"trng{n}{'w' if write else 'r'}",
                    **attrs,
                )
                if not write:
                    issued.append((addr, _read_beats(addr, nbytes, attrs.get("size", 3))))
                elif addr == nonmod64:
                    nonmod64_write.append(resp)
                else:
                    trng_writes.append(resp)
        # A read train under eight IDs, all in flight at once, so the SEP's
        # inbound ID remap hands out every index it has.
        master.driver.set_timing(AxiTimingProfile(r_ready_delay=TRAIN_HOLD_CYCLES))
        try:
            train = [master.init_read(trng, 4, size=2, id=16 * i + 3) for i in range(8)]
            for event in train:
                await with_timeout(event.wait(), AXI_TIMEOUT_NS, "ns")
        finally:
            master.driver.set_timing(AxiTimingProfile())
        issued += [(trng, 1)] * len(train)
        try:
            for reads in (HELD, 0):
                master.driver.set_timing(
                    AxiTimingProfile(r_ready_delay=HELD_HOLD_CYCLES, b_ready_delay=HELD_HOLD_CYCLES)
                )
                held = [
                    master.init_read(
                        trng, 4 * (1 + (i % 2) * 7), size=2, id=16 * (i % HELD_IDS) + 6
                    )
                    for i in range(reads)
                ]
                held_w = [
                    master.init_write(trng, bytes(4), size=2, id=16 * (i % HELD_IDS) + 8)
                    for i in range(HELD)
                ]
                for event in held + held_w:
                    await with_timeout(event.wait(), HELD_WAIT_NS, "ns")
                issued += [
                    (trng, _read_beats(trng, 4 * (1 + (i % 2) * 7), 2)) for i in range(reads)
                ]
                trng_writes += [worst_resp(e.data.resp) for e in held_w]
        finally:
            master.driver.set_timing(AxiTimingProfile())
        # Writes launched together whose W trails the first AW, so their address
        # phases reach the refusing slave ahead of the data.
        try:
            master.driver.set_timing(AxiTimingProfile(w_delay=W_LAG_CYCLES))
            events = [
                master.init_write(trng, bytes(4), size=2, id=16 * i + 5)
                for i in range(W_LAG_WRITES)
            ]
            for event in events:
                await with_timeout(event.wait(), AXI_TIMEOUT_NS, "ns")
            trng_writes += [worst_resp(e.data.resp) for e in events]
        finally:
            master.driver.set_timing(AxiTimingProfile())
        tap.cancel()
        bursts, tap_errors = _split_bursts(ars, r_beats)
        tapped: list[tuple[int, tuple[int, ...]]] = []
        for araddr, codes in bursts:
            if trng <= araddr < trng + TRNG_WINDOW:
                tapped.append((araddr, codes))
            else:
                tap_errors.append(f"read at 0x{araddr:x} outside the TRNG window")
        reads = Counter((a, len(c)) for a, c in tapped)
        trng_bad = [(hex(a), c) for a, c in tapped if a != nonmod64 and set(c) != {RESP_DECERR}]
        # The unjudged cell: one write response and one R beat, each an error
        # response, DECERR or SLVERR.
        nonmod64_read = [c for a, c in tapped if a == nonmod64]
        errors = ((RESP_DECERR,), (RESP_SLVERR,))
        nonmod64_refused = (
            tuple(nonmod64_write) in errors,
            len(nonmod64_read) == 1 and nonmod64_read[0] in errors,
        )
        self._log(
            "OBSERVE-AXIIN-SEP-TRNG-NONMOD64 8-byte single beat with non-modifiable AxCACHE at "
            f"the TRNG window: write resp={[resp_name(c) for c in nonmod64_write]} read beats="
            f"{[[resp_name(c) for c in beats] for beats in nonmod64_read]} (refused on write, "
            f"read)={nonmod64_refused}; the error code is recorded, not graded (issue 4237)"
        )
        # The debug module's system bus after the external initiator: offset
        # 0x100 of the SEP external aperture lies between unit windows.
        sb_err = await self._sba_read_status(jtag, SEP_EXTERNAL_LOCAL + 0x100)
        sb_werr = await self._sba_write_status(jtag, SEP_EXTERNAL_LOCAL + 0x100, 0)
        # An unconnected ext_trng_axil is terminated with a DECERR slave, which
        # answers an errored read and a single-beat write with DECERR
        # (doc/integrator/src/smu-sep.adoc, "External TRNG";
        # hw/sys/sep/doc/memory_map.adoc), and a crypto-region burst is DECERR
        # on every beat and on its write response (hw/sys/sep/doc/crypto.adoc),
        # so every R beat the ext_in tap pairs with a TRNG-window AR and every
        # TRNG-window write response is DECERR, the non-modifiable 8-byte cell
        # apart.
        write_codes = {resp_name(c): trng_writes.count(c) for c in sorted(set(trng_writes))}
        trng_beats = sum(n * k for (_, n), k in reads.items())
        self._log(
            f"CHK-AXIIN-SEP-EXTERNAL {len(tapped)} TRNG-window reads ({trng_beats} R beats) "
            f"with a beat not DECERR={trng_bad} (the non-modifiable 8-byte read apart); ext_in "
            f"tap ARs={len(ars)} "
            f"R beats={len(r_beats)} errors={tap_errors}; {len(trng_writes)} TRNG-window writes "
            f"responses={write_codes}; system-bus sberror={sb_err}/{sb_werr}"
        )
        sb.expect_eq(
            "CHK-AXIIN-SEP-EXTERNAL",
            (reads, trng_bad, tap_errors, write_codes, nonmod64_refused, sb_err != 0, sb_werr != 0),
            (
                Counter(issued),
                [],
                [],
                {resp_name(RESP_DECERR): len(trng_writes)},
                (True, True),
                True,
                True,
            ),
            evidence="CHK-AXIIN-SEP-EXTERNAL",
        )
        self.steps["S9"] = True

    async def _id_train(self, master, sb) -> None:
        """S10: reads and writes under distinct IDs in flight together."""
        base = self._global(SRAM_LOCAL) + 0x800
        words = {i: (0xC0DE_0000_0000_0000 | i).to_bytes(8, "little") for i in range(TRAIN)}
        master.driver.set_timing(
            AxiTimingProfile(r_ready_delay=TRAIN_HOLD_CYCLES, b_ready_delay=TRAIN_HOLD_CYCLES)
        )
        try:
            writes = [
                master.init_write(base + 8 * i, words[i], size=3, id=16 * i + 1)
                for i in range(TRAIN)
            ]
            for event in writes:
                await with_timeout(event.wait(), AXI_TIMEOUT_NS, "ns")
            reads = [master.init_read(base + 8 * i, 8, size=3, id=16 * i + 2) for i in range(TRAIN)]
            for event in reads:
                await with_timeout(event.wait(), AXI_TIMEOUT_NS, "ns")
        finally:
            master.driver.set_timing(AxiTimingProfile())
        bad = [i for i, event in enumerate(writes) if worst_resp(event.data.resp) != RESP_OKAY]
        bad += [
            i
            for i, event in enumerate(reads)
            if worst_resp(event.data.resp) != RESP_OKAY or bytes(event.data.data)[:8] != words[i]
        ]
        self._log(f"CHK-AXIIN-SEP-ID-TRAIN mismatches={bad}")
        sb.expect_eq("CHK-AXIIN-SEP-ID-TRAIN", bad, [], evidence="CHK-AXIIN-SEP-ID-TRAIN")
        self.steps["S10"] = True

    def _smc_view(self, local: int) -> int:
        return sample(self.dut.smc_global_base_o, "smc_global_base_o") + (local - SMC_LOCAL_BASE)

    async def _smc_dma(self, master, jtag, sb) -> None:
        """S11: an SMC iDMA copy from SEP SRAM to ext_out, launched over the SEP system bus."""
        src = self._global(SRAM_LOCAL) + 0x1000
        payload = bytes((0x5B + 3 * i) & 0xFF for i in range(DMA_LENGTH))
        resp_w, _, _ = await self._ax(
            master, write=True, addr=src, payload=payload, size=3, label="dma_src"
        )
        mem = self.test.cfg.axi_out_mem
        mem.write(DMA_DST, bytes(DMA_LENGTH))
        # SMC inbound filter entry 0 over the system bus, then ext_in reads the
        # SMC at its global address before the system bus programs the iDMA.
        for addr, value in (
            (INBOUND0_START, 0),
            (INBOUND0_END, PASS_ALL_END),
            (INBOUND0_FILTER_CONFIG, PASS_RW_CONFIG),
        ):
            await self._sba_write64(jtag, self._smc_view(addr), value)
        smc_resp, smc_word, _ = await self._ax(
            master,
            write=False,
            addr=self._smc_view(SMC_CHIP_CONFIG_VERSION_LO),
            payload=4,
            size=2,
            label="smc_version",
        )
        smc_version = int.from_bytes(smc_word[:4], "little")
        for addr, value in (
            (OUTBOUND0_START, 0),
            (OUTBOUND0_END, PASS_ALL_END),
            (OUTBOUND0_FILTER_CONFIG, PASS_RW_CONFIG),
        ):
            await self._sba_write64(jtag, self._smc_view(addr), value)
        regs = {name: self._smc_view(addr) for name, addr in DMA_REGS.items()}
        for name, value in (
            ("CONFIG", DMA_CONFIG_ENABLE_ND),
            ("DST_ADDRESS_LO", DMA_DST & 0xFFFF_FFFF),
            ("DST_ADDRESS_HI", DMA_DST >> 32),
            ("SRC_ADDRESS_LO", src & 0xFFFF_FFFF),
            ("SRC_ADDRESS_HI", src >> 32),
            ("LENGTH_LO", DMA_LENGTH),
            ("LENGTH_HI", 0),
            ("DST_STRIDE_LO", 0),
            ("DST_STRIDE_HI", 0),
            ("SRC_STRIDE_LO", 0),
            ("SRC_STRIDE_HI", 0),
            ("NUM_REPETITIONS_LO", 1),
            ("NUM_REPETITIONS_HI", 0),
        ):
            await self._sba_write(jtag, regs[name], value)
        # Reading NEXT_ID submits the programmed descriptor; it is read once.
        start_id = await self._sba_read(jtag, regs["NEXT_ID_0"])
        done = None
        for _ in range(DMA_POLLS):
            done = await self._sba_read(jtag, regs["DONE_0"])
            if done == start_id:
                break
        dst = mem.read(DMA_DST, DMA_LENGTH)
        back = src + DMA_BACK_OFFSET
        for name, value in (
            ("DST_ADDRESS_LO", back & 0xFFFF_FFFF),
            ("DST_ADDRESS_HI", back >> 32),
            ("SRC_ADDRESS_LO", DMA_DST & 0xFFFF_FFFF),
            ("SRC_ADDRESS_HI", DMA_DST >> 32),
        ):
            await self._sba_write(jtag, regs[name], value)
        back_id = await self._sba_read(jtag, regs["NEXT_ID_0"])
        back_done = None
        for _ in range(DMA_POLLS):
            back_done = await self._sba_read(jtag, regs["DONE_0"])
            if back_done == back_id:
                break
        _, returned, _ = await self._ax(
            master, write=False, addr=back, payload=DMA_LENGTH, size=3, label="dma_back"
        )
        await self._sba_write64(jtag, OUTBOUND_START_ADDR, SEP_EGRESS)
        await self._sba_write64(jtag, OUTBOUND_END_ADDR, SEP_EGRESS + 0xFFF)
        await self._sba_write(jtag, OUTBOUND_FILTER_CONFIG, OUTBOUND_CFG_OPEN)
        await self._sba_write(jtag, SEP_EGRESS, 0x0DDBA11)
        egress = await self._sba_read(jtag, SEP_EGRESS)
        held_egress = self.test.cfg.axi_out_mem.read_int(SEP_EGRESS, 4)
        after, _, _ = await self._ax(
            master, write=False, addr=src, payload=8, size=3, label="after_dma"
        )
        self._log(
            f"CHK-AXIIN-SEP-SMC-DMA start_id={start_id} done={done} src_wr={resp_w} "
            f"back_id={back_id} back_done={back_done} egress=0x{egress:x} "
            f"held_egress=0x{held_egress:x} after={after}"
        )
        sb.expect_eq(
            "CHK-AXIIN-SEP-SMC-DMA",
            (
                resp_w,
                (smc_resp, smc_version),
                done,
                dst.hex(),
                back_done,
                returned[:DMA_LENGTH].hex(),
                (egress, held_egress),
                after,
            ),
            (
                RESP_OKAY,
                (RESP_OKAY, SMC_CHIP_CONFIG_VERSION_LO_RESET),
                start_id,
                payload.hex(),
                back_id,
                payload.hex(),
                (0x0DDBA11, 0x0DDBA11),
                RESP_OKAY,
            ),
            evidence="CHK-AXIIN-SEP-SMC-DMA",
        )
        self.steps["S11"] = True

    async def run(self) -> None:
        await smu_dtp_sep_dm_dmi_test_seq.run(self)
        sb = self.test.env.scoreboard
        jtag = self.jtag
        await self._window(jtag, WIN_BASE, SIZE_WRITE)
        master = await make_smu_axi_master(
            cocotb.top, self.dut.clk_smu_i, smc_primary_reset(self.dut)
        )
        await self._sram_zero_wait(master)
        self.steps["S4"] = True
        await self._round_trips(master, sb)
        await self._bursts(master, sb)
        await self._errors(master, sb)
        await self._external_initiator(master, jtag, sb)
        await self._id_train(master, sb)
        await self._smc_dma(master, jtag, sb)
        await self._address_bits(master, jtag, sb)
