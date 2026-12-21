# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Monitors for the fabric observation taps of tb_top.

Each tap is a read-only copy of a DUT net that tb_top brings out on
``<prefix>_<ch><field>_o`` ports (docs/SEP_TB_ARCH.adoc, observation-probe
list; port comments in tb/sep_tb_signal_list.svh). A monitor records every
handshake of the channels it watches: VALID and READY high on a rising edge of
``clk_i``, sampled in the read-only phase.

Taps:

========== ================ ==================================================
Name       Prefix           Channels and fields
========== ================ ==================================================
PR-OUT     ``pr_out``       aw, ar: addr id user cache prot len size burst;
                            w: data strb last user
PR-SMC     ``pr_smc``       aw, ar as PR-OUT; w: data strb last
PR-EXT     ``pr_ext``       as PR-SMC (32-bit address)
PR-EXT-RSP ``pr_ext``       b: resp id; r: resp id last data (the PR-EXT
                            replies)
PR-OUT-RSP ``pr_out``       b: resp id; r: resp id last data (the PR-OUT replies,
                            from the outbound responder)
PR-TRNG    ``pr_trng``      aw, ar: addr prot; w: data strb (TRNG AXI-Lite
                            passthrough port)
PR-TRNG-   ``pr_trng``      b: resp; r: resp data (the PR-TRNG replies, after
RSP                         the bench TRNG responder force)
PR-DMACSR  ``pr_dmacsr``    aw, ar: addr
PR-CPU-LSU ``pr_cpu_lsu``   aw, ar: prot (raw CPU LSU request; graded)
PR-CPU-    ``pr_cpu_lsu``   aw, ar: addr burst lock cache qos region (the same
LSU-ATTR                    raw LSU request; 0 on the CPU stub build)
PR-CPU-IFU ``pr_cpu_ifu``   ar: prot (raw CPU IFU request; graded)
PR-DMA-RAW ``pr_dma_raw``   aw, ar: addr prot (raw DMA master request; graded)
PR-INFLT   ``pr_inflt``     aw, ar: addr user (global, out of the inbound filter)
PR-ALIAS   ``pr_alias_in``, aw, ar: addr cache prot (input and output of the
           ``pr_alias_out`` local-master alias remap)
PR-XEXT    ``xbar_ext_in``  aw, ar: addr (approved probe)
PR-CSR     ``sys_csr_axil`` aw, ar: addr (approved probe)
PR-SRAM    ``pr_sram``      req: addr we wdata strb (req high); rsp: rdata
                            (rvalid high)
PR-ROM     ``pr_rom``       as PR-SRAM
PR-ROM-    ``pr_rom_macro`` req: addr (macro req high, out of the memory_interface);
MACRO                       rsp: rdata (the clock after a req beat)
PR-SRAM-   `pr_sram_macro`  req: addr we wmask (macro req high, out of the
MACRO                       memory_interface; addr is the word index, wmask the
                            bit write mask)
PR-TCM     ``pr_tcm``       iccm, dccm: clken wren addr wdata wecc (any clken
                            bit high); iccm_rsp, dccm_rsp: rdata recc (the
                            clock after a beat with a read bank, clken & ~wren)
PR-IFU     ``pr_ifu``       ar: addr id len size; r: resp id last (IFU request
                            before the IFU demux; 0 on the CPU stub build)
PR-IFU-    ``pr_ifu_xbar``  as PR-IFU (IFU demux local crossbar port; 0 on the
XBAR                        CPU stub build)
PR-LSU-ROM ``pr_lsu_rom``   aw, ar: addr id len size; w: strb last;
                            b: resp id; r: resp id last (LSU demux ROM port)
PR-LSU-    ``pr_lsu_xbar``  as PR-LSU-ROM (LSU demux local crossbar port)
XBAR
PR-XBAR-   ``pr_xbar_tcm``  as PR-LSU-ROM, 6-bit ID (crossbar cpu_tcm target,
TCM                         net cpu_tcm_axi_req; contract name xbar_tcm_req)
PR-DBG-SB  ``pr_dbg_sb``    as PR-LSU-ROM plus aw, ar prot, w data and r data
                            (debug-module system-bus master after its alias
                            remap)
PR-DBG-IN  ``pr_dbg_in``    aw, ar: addr (debug-module system-bus master before
                            its local alias remap; 0 on the CPU-stub build)
PR-DBG-IN- ``pr_dbg_in``    aw, ar: addr burst lock cache qos (the same request
ATTR                        as PR-DBG-IN; 0 on the CPU-stub build)
PR-DBG-OUT ``pr_dbg_out``   aw, ar: addr (the same master after the remap)
========== ================ ==================================================

Bank fields of PR-TCM are packed with bank 0 in the low bits (port comments
in tb/sep_tb_signal_list.svh). A PR-TCM beat also keeps the bit string of each
field, and ``TapBeat.lane`` reads one bank of it, so a bank the request did not
enable can hold X without hiding the enabled bank.

A field that resolves to X or Z is recorded as None, so a check that needs a
known value fails on it instead of reading 0. A VALID or READY that resolves to
X or Z while the monitor runs fails the leaf with ``TAP-XZ FAIL``, so a check
that counts no handshake cannot pass on an unknown handshake. Verilator is
2-state; the X checks of the leaves therefore run on VCS.

``since``, ``count`` and ``addrs`` raise ``TapIdleError`` when the monitor took
no sample after the mark (not started, or stopped at the mark), so a zero-count
check cannot pass on a monitor that never ran. The guard does not show that the
record covers the whole stimulus: a stopped tap holds beats up to its ``stop``
clock (``stop_clk``), so a caller stops a tap only after the stimulus it grades. They raise
``MonitorLifeError`` (env/sep_monitor_life.py) when the monitor task ended
without ``stop``, or when the mark is from an earlier run of the tap, so a
count or absence check cannot pass on a record that a dead task left partial.
``stop`` raises the same error when the task ended before it.

Usage::

    tap = SepFabricTap("PR-OUT")
    tap.start()
    mark = tap.mark()
    ...stimulus...
    beats = tap.since(mark, "aw")
    await tap.stop()
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from sep_monitor_life import MonitorLife
from sep_monitor_life import MonitorLifeError as MonitorLifeError

_AXI_FULL = ("addr", "id", "user", "cache", "prot", "len", "size", "burst")
_W_FIELDS = ("data", "strb", "last")
_W_FIELDS_USER = ("data", "strb", "last", "user")
_AXI_SHAPE = ("addr", "id", "len", "size")
_AXI_PORT = {
    "aw": _AXI_SHAPE,
    "ar": _AXI_SHAPE,
    "w": ("strb", "last"),
    "b": ("resp", "id"),
    "r": ("resp", "id", "last"),
}
_AXI_ATTR_DBG = ("addr", "burst", "lock", "cache", "qos")
_AXI_ATTR_LSU = (*_AXI_ATTR_DBG, "region")
_TCM_REQ = ("clken", "wren", "addr", "wdata", "wecc")
_TCM_RSP = ("rdata", "recc")

# name -> (prefix, {channel: fields}, kind)
TAPS: dict[str, tuple[str, dict[str, tuple[str, ...]], str]] = {
    "PR-OUT": ("pr_out", {"aw": _AXI_FULL, "ar": _AXI_FULL, "w": _W_FIELDS_USER}, "axi"),
    "PR-SMC": ("pr_smc", {"aw": _AXI_FULL, "ar": _AXI_FULL, "w": _W_FIELDS}, "axi"),
    "PR-EXT": ("pr_ext", {"aw": _AXI_FULL, "ar": _AXI_FULL, "w": _W_FIELDS}, "axi"),
    "PR-EXT-RSP": ("pr_ext", {"b": ("resp", "id"), "r": ("resp", "id", "last", "data")}, "axi"),
    "PR-OUT-RSP": (
        "pr_out",
        {"b": ("resp", "id"), "r": ("resp", "id", "last", "data")},
        "axi",
    ),
    "PR-TRNG": (
        "pr_trng",
        {"aw": ("addr", "prot"), "ar": ("addr", "prot"), "w": ("data", "strb")},
        "axi",
    ),
    "PR-TRNG-RSP": ("pr_trng", {"b": ("resp",), "r": ("resp", "data")}, "axi"),
    "PR-DMACSR": ("pr_dmacsr", {"aw": ("addr",), "ar": ("addr",)}, "axi"),
    "PR-CPU-LSU": ("pr_cpu_lsu", {"aw": ("prot",), "ar": ("prot",)}, "axi"),
    "PR-CPU-LSU-ATTR": ("pr_cpu_lsu", {"aw": _AXI_ATTR_LSU, "ar": _AXI_ATTR_LSU}, "axi"),
    "PR-CPU-IFU": ("pr_cpu_ifu", {"ar": ("prot",)}, "axi"),
    "PR-DMA-RAW": ("pr_dma_raw", {"aw": ("addr", "prot"), "ar": ("addr", "prot")}, "axi"),
    "PR-INFLT": ("pr_inflt", {"aw": ("addr", "user"), "ar": ("addr", "user")}, "axi"),
    "PR-ALIAS-IN": (
        "pr_alias_in",
        {"aw": ("addr", "cache", "prot"), "ar": ("addr", "cache", "prot")},
        "axi",
    ),
    "PR-ALIAS-OUT": (
        "pr_alias_out",
        {"aw": ("addr", "cache", "prot"), "ar": ("addr", "cache", "prot")},
        "axi",
    ),
    "PR-XEXT": ("xbar_ext_in", {"aw": ("addr",), "ar": ("addr",)}, "axi"),
    "PR-CSR": ("sys_csr_axil", {"aw": ("addr",), "ar": ("addr",)}, "axi"),
    "PR-SRAM": ("pr_sram", {"req": ("addr", "we", "wdata", "strb"), "rsp": ("rdata",)}, "mem"),
    "PR-ROM": ("pr_rom", {"req": ("addr", "we", "wdata", "strb"), "rsp": ("rdata",)}, "mem"),
    "PR-ROM-MACRO": ("pr_rom_macro", {"req": ("addr",), "rsp": ("rdata",)}, "macro"),
    "PR-SRAM-MACRO": ("pr_sram_macro", {"req": ("addr", "we", "wmask")}, "macro"),
    "PR-TCM": (
        "pr_tcm",
        {"iccm": _TCM_REQ, "iccm_rsp": _TCM_RSP, "dccm": _TCM_REQ, "dccm_rsp": _TCM_RSP},
        "tcm",
    ),
    "PR-IFU": ("pr_ifu", {"ar": _AXI_SHAPE, "r": ("resp", "id", "last")}, "axi"),
    "PR-IFU-XBAR": ("pr_ifu_xbar", {"ar": _AXI_SHAPE, "r": ("resp", "id", "last")}, "axi"),
    "PR-LSU-ROM": ("pr_lsu_rom", dict(_AXI_PORT), "axi"),
    "PR-LSU-XBAR": ("pr_lsu_xbar", dict(_AXI_PORT), "axi"),
    "PR-XBAR-TCM": ("pr_xbar_tcm", dict(_AXI_PORT), "axi"),
    "PR-DBG-SB": (
        "pr_dbg_sb",
        {
            **_AXI_PORT,
            "aw": (*_AXI_SHAPE, "prot"),
            "ar": (*_AXI_SHAPE, "prot"),
            "w": ("data", "strb", "last"),
            "r": ("data", "resp", "id", "last"),
        },
        "axi",
    ),
    "PR-DBG-IN": ("pr_dbg_in", {"aw": ("addr",), "ar": ("addr",)}, "axi"),
    "PR-DBG-IN-ATTR": ("pr_dbg_in", {"aw": _AXI_ATTR_DBG, "ar": _AXI_ATTR_DBG}, "axi"),
    "PR-DBG-OUT": ("pr_dbg_out", {"aw": ("addr",), "ar": ("addr",)}, "axi"),
}


def _val(sig) -> int | None:
    v = sig.value
    if not v.is_resolvable:
        return None
    return int(v)


def _hi(sig) -> bool:
    v = sig.value
    return v.is_resolvable and int(v) == 1


def _known(sig) -> bool:
    return sig is None or sig.value.is_resolvable


def _nonzero(sig) -> bool:
    v = sig.value
    return v.is_resolvable and int(v) != 0


class TapXZError(AssertionError):
    """A tap handshake signal resolved to X or Z."""


class TapIdleError(AssertionError):
    """A query covers a window in which the tap took no sample."""


class TapMark(int):
    """A beat index that also carries the sampled clock count and run epoch at the mark."""

    clk: int
    epoch: int | None

    def __new__(cls, index: int, clk: int, epoch: int | None = None) -> "TapMark":
        obj = super().__new__(cls, index)
        obj.clk = clk
        obj.epoch = epoch
        return obj


@dataclass
class TapBeat:
    """One handshake on one channel."""

    ch: str
    t_ps: int
    """Time of the clk_i rising edge whose read-only phase shows the beat; the
    handshake, or the macro latch of a request, happens on the next edge."""
    seq: int
    """Position of the beat in the record of the tap, all channels together."""
    fields: dict[str, int | None] = field(default_factory=dict)
    raw: dict[str, str] = field(default_factory=dict)
    """MSB-first bit strings of the fields (PR-TCM only), for ``lane``."""

    def __getattr__(self, name: str):
        try:
            return self.fields[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def lane(self, name: str, idx: int, width: int) -> int | None:
        """Lane ``idx`` of ``width`` bits of a packed field (PR-TCM banks, bank 0 low).

        None when the lane holds X or Z, or when the beat carries no bit string
        for the field. Other lanes of the field may be X: a bank the request
        did not enable can read X while the enabled bank is known.
        """
        bits = self.raw.get(name)
        if bits is None:
            return None
        n = len(bits)
        part = bits[n - (idx + 1) * width : n - idx * width]
        return int(part, 2) if part and all(c in "01" for c in part) else None

    def has_unknown(self) -> bool:
        return any(v is None for v in self.fields.values())

    def fmt(self) -> str:
        parts = []
        for k, v in self.fields.items():
            parts.append(f"{k}=" + ("X" if v is None else f"0x{v:x}"))
        return f"{self.ch}[" + " ".join(parts) + "]"


class SepFabricTap:
    """Records the handshakes of one tap until stopped."""

    def __init__(self, name: str, dut=None, *, xz_fail: bool = True) -> None:
        if name not in TAPS:
            raise KeyError(f"unknown tap {name}; known: {', '.join(TAPS)}")
        self.name = name
        # False for a log-only monitor: an edge with X or Z on VALID or READY
        # is skipped instead of failing the leaf.
        self.xz_fail = xz_fail
        self.dut = dut if dut is not None else cocotb.top
        prefix, chans, kind = TAPS[name]
        self.kind = kind
        self.beats: list[TapBeat] = []
        # Sampled clock edges since construction.
        self.clk = 0
        # Clock count at the last ``stop``; None while running or never stopped.
        self.stop_clk: int | None = None
        self._task = None
        self.life = MonitorLife(f"TAP {name}", lambda: self.clk)
        self._sigs: dict[str, tuple[object, object, dict[str, object]]] = {}
        # Response channels of the macro kinds: channel -> request channel. A
        # response beat is the field sample on the clock after a request beat
        # that reads (PR-ROM-MACRO: every request; PR-TCM: clken & ~wren).
        self._follow: dict[str, str] = {}
        for ch, names in chans.items():
            if kind == "tcm":
                if ch.endswith("_rsp"):
                    valid = None
                    self._follow[ch] = ch[: -len("_rsp")]
                    flds = {
                        n: getattr(self.dut, f"{prefix}_{ch[: -len('_rsp')]}_{n}_o") for n in names
                    }
                else:
                    valid = getattr(self.dut, f"{prefix}_{ch}_clken_o")
                    flds = {n: getattr(self.dut, f"{prefix}_{ch}_{n}_o") for n in names}
                self._sigs[ch] = (valid, None, flds)
                continue
            if kind == "macro":
                if ch == "req":
                    valid = getattr(self.dut, f"{prefix}_req_o")
                else:
                    valid = None
                    self._follow[ch] = "req"
                flds = {n: getattr(self.dut, f"{prefix}_{n}_o") for n in names}
                self._sigs[ch] = (valid, None, flds)
                continue
            if kind == "axi":
                valid = getattr(self.dut, f"{prefix}_{ch}valid_o")
                ready = getattr(self.dut, f"{prefix}_{ch}ready_o")
                flds = {n: getattr(self.dut, f"{prefix}_{ch}{n}_o") for n in names}
            elif ch == "req":
                valid = getattr(self.dut, f"{prefix}_req_o")
                ready = None
                flds = {n: getattr(self.dut, f"{prefix}_{n}_o") for n in names}
            else:
                valid = getattr(self.dut, f"{prefix}_rvalid_o")
                ready = None
                flds = {n: getattr(self.dut, f"{prefix}_{n}_o") for n in names}
            self._sigs[ch] = (valid, ready, flds)

    def _raw(self, flds: dict[str, object]) -> dict[str, str]:
        """Bit strings of the PR-TCM fields; other kinds record none."""
        if self.kind != "tcm":
            return {}
        return {n: str(s.value) for n, s in flds.items()}

    def _reads(self, ch: str, fields: dict[str, int | None]) -> bool:
        """True when a request beat of ``ch`` has a response the next clock."""
        if self.kind == "macro":
            return True
        clken, wren = fields.get("clken"), fields.get("wren")
        return clken is not None and wren is not None and (clken & ~wren) != 0

    async def _run(self) -> None:
        clk = self.dut.clk_i
        pending: set[str] = set()
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            self.clk += 1
            reads: set[str] = set()
            for ch, (valid, ready, flds) in self._sigs.items():
                if valid is None:
                    if self._follow[ch] in pending:
                        t = get_sim_time("ps")
                        self.beats.append(
                            TapBeat(
                                ch,
                                t,
                                len(self.beats),
                                {n: _val(s) for n, s in flds.items()},
                                self._raw(flds),
                            )
                        )
                    continue
                if not (_known(valid) and _known(ready)):
                    if not self.xz_fail:
                        continue
                    msg = (
                        f"TAP-XZ FAIL: {self.name} {ch} valid={valid.value} "
                        f"ready={'na' if ready is None else ready.value} "
                        f"t={get_sim_time('ps')}ps"
                    )
                    logging.getLogger("cocotb.sep_fabric_tap").error(msg)
                    raise TapXZError(msg)
                fire = _nonzero(valid) if self.kind == "tcm" else _hi(valid)
                if fire and (ready is None or _hi(ready)):
                    t = get_sim_time("ps")
                    beat = TapBeat(
                        ch,
                        t,
                        len(self.beats),
                        {n: _val(s) for n, s in flds.items()},
                        self._raw(flds),
                    )
                    self.beats.append(beat)
                    if self._reads(ch, beat.fields):
                        reads.add(ch)
            pending = reads

    def start(self) -> "SepFabricTap":
        if self._task is None:
            self.stop_clk = None
            self._task = self.life.start(self._run())
        return self

    async def stop(self) -> None:
        """Close the run; raises ``MonitorLifeError`` if the task ended before."""
        self._task = None
        self.stop_clk = self.clk
        await self.life.stop()

    def mark(self) -> "TapMark":
        """A position in the record; ``since`` returns the beats after it."""
        return TapMark(len(self.beats), self.clk, self.life.mark_epoch())

    def check_life(self, mark: int | None = None) -> None:
        """Raise ``MonitorLifeError`` unless the record is continuous from ``mark`` to now."""
        self.life.check(getattr(mark, "epoch", None))

    def _require_sampled(self, mark: int) -> None:
        self.check_life(mark)
        mark_clk = getattr(mark, "clk", 0)
        if self.clk <= mark_clk:
            raise TapIdleError(
                f"TAP FAIL: {self.name} took no sample after the mark "
                f"(running={self._task is not None} clk={self.clk} mark_clk={mark_clk} "
                f"stop_clk={self.stop_clk})"
            )

    def since(self, mark: int, ch: str | None = None) -> list[TapBeat]:
        self._require_sampled(mark)
        return [b for b in self.beats[mark:] if ch is None or b.ch == ch]

    def count(self, mark: int = 0, ch: str | None = None) -> int:
        return len(self.since(mark, ch))

    def addrs(self, mark: int = 0, ch: str | None = None) -> list[int | None]:
        return [b.fields.get("addr") for b in self.since(mark, ch)]


def write_pairs(tap: SepFabricTap) -> list[tuple[TapBeat, TapBeat | None]]:
    """Every AW of the tap with its B (None when no B came), paired by AXI ID in order."""
    open_aw: dict[int | None, list[int]] = {}
    pairs: list[list] = []
    for beat in tap.since(0):
        if beat.ch == "aw":
            open_aw.setdefault(beat.id, []).append(len(pairs))
            pairs.append([beat, None])
        elif beat.ch == "b":
            queue = open_aw.get(beat.id)
            if not queue:
                raise AssertionError(
                    f"{tap.name} B with id={beat.id} at {beat.t_ps} ps has no open AW"
                )
            pairs[queue.pop(0)][1] = beat
    return [(aw, b) for aw, b in pairs]


AXPROT_GRADING_CHK = {"lsu": "CHK-CPU-AXPROT", "ifu": "CHK-IFU-AXPROT"}


def log_axprot(
    logger, tap: "SepFabricTap", master: str, ch: str, mode: str, leaf: str | None = None
) -> None:
    """One log-only line of the AxPROT values that a master drove on a channel.

    The line names the CHK that grades the master's AxPROT, and ``leaf=<name>``
    when ``leaf`` is given because another leaf grades it.
    """
    vals = [b.prot for b in tap.beats if b.ch == ch]
    known = sorted({v for v in vals if v is not None})
    prot = f"0b{known[0]:03b}" if len(known) == 1 else ("none" if not known else "mixed")
    logger.info(
        "INFO-AXPROT: master=%s ch=%s mode=%s prot=%s count=%d distinct=%s chk=%s%s",
        master,
        ch,
        mode,
        prot,
        len(vals),
        "{" + ",".join(f"0b{v:03b}" for v in known) + ("" if None not in vals else ",X") + "}",
        AXPROT_GRADING_CHK[master],
        "" if leaf is None else f" leaf={leaf}",
    )


# AxPROT of the SEP bus masters, from ``hw/sys/sep/doc/cpu.adoc``, table
# ``sep-cpu-axprot-table``: bit 0 privileged, bit 1 non-secure, bit 2 instruction.
AXPROT_IFU_AR = 0b101  # IFU reads: privileged, secure, instruction
AXPROT_LSU = 0b001  # LSU reads and writes: privileged, secure, data
AXPROT_DMA = 0b001  # secure DMA master reads and writes: privileged, secure, data


def check_axprot(logger, chk: str, tap: "SepFabricTap", master: str, ch: str, expect: int) -> None:
    """Grade every AxPROT a master drove on one channel against ``expect``.

    Fails when the channel carried no beat, when any beat holds X or Z, or
    when any beat differs from ``expect``. Raises ``MonitorLifeError`` when
    the tap task ended without ``stop``.
    """
    tap.check_life()
    vals = [b.prot for b in tap.beats if b.ch == ch]
    bad = [v for v in vals if v != expect]
    seen = (
        "{" + ",".join("X" if v is None else f"0b{v:03b}" for v in sorted(set(vals), key=str)) + "}"
    )
    if not vals or bad:
        msg = (
            f"{chk} FAIL: master={master} ch={ch} count={len(vals)} mismatches={len(bad)} "
            f"seen={seen} expect=0b{expect:03b} (cpu.adoc, sep-cpu-axprot-table)"
        )
        logger.error(msg)
        raise AssertionError(msg)
    logger.info(
        f"{chk} PASS: master={master} ch={ch} prot={seen} count={len(vals)} expect=0b{expect:03b}"
    )


def check_axfield(
    logger,
    chk: str,
    tap: "SepFabricTap",
    master: str,
    ch: str,
    field: str,
    expect: int,
    width: int,
    cite: str,
    *,
    expect_count: int | None = None,
) -> list[str]:
    """Grade one AXI field of every beat a master drove on one channel against ``expect``.

    Logs one ``<chk> PASS|FAIL`` line per beat with the channel, field, beat
    index, address (when the tap carries it), value and expected value, then
    one summary line. Returns the failure lines: one per beat that holds X, Z
    or a value other than ``expect``, and one when the channel carried no beat
    or, when ``expect_count`` is given, a beat count other than ``expect_count``.
    The caller fails the leaf when the list is not empty; collecting instead of
    raising lets one call per field report every field of a batch. Raises
    ``MonitorLifeError`` when the tap task ended without ``stop``.
    """
    tap.check_life()

    def fmt(v: int | None) -> str:
        return "X" if v is None else f"0b{v:0{width}b}"

    want = fmt(expect)
    beats = [b for b in tap.beats if b.ch == ch]
    fails: list[str] = []
    for b in beats:
        v = b.fields[field]
        addr = b.fields.get("addr")
        line = (
            f"master={master} ch={ch} field={field} beat={b.seq} t={b.t_ps}ps"
            + ("" if "addr" not in b.fields else f" addr={'X' if addr is None else f'0x{addr:x}'}")
            + f" value={fmt(v)} expect={want}"
        )
        if v == expect:
            logger.info(f"{chk} PASS: {line}")
        else:
            msg = f"{chk} FAIL: {line} ({cite})"
            logger.error(msg)
            fails.append(msg)
    head = f"master={master} ch={ch} field={field} count={len(beats)}"
    want_n = "" if expect_count is None else f" expect_count={expect_count}"
    if expect_count is not None and len(beats) != expect_count:
        msg = f"{chk} FAIL: {head}{want_n} ({cite})"
        logger.error(msg)
        fails.append(msg)
    elif not beats:
        msg = f"{chk} FAIL: {head} expect={want} ({cite})"
        logger.error(msg)
        fails.append(msg)
    logger.info(
        f"{chk} {'FAIL' if fails else 'PASS'}: {head}{want_n} failures={len(fails)} expect={want}"
    )
    return fails


def start_taps(*names: str, dut=None) -> dict[str, SepFabricTap]:
    """Start one monitor per tap name; returns them by name."""
    return {n: SepFabricTap(n, dut).start() for n in names}


async def stop_taps(taps: dict[str, SepFabricTap]) -> None:
    for t in taps.values():
        await t.stop()
