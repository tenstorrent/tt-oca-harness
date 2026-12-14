# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Seeded AXI sideband on the SMN inbound master (``m_axi``), and what its pins carried.

The inbound filter decides on four request fields only
(``hw/ip/axi_filter/doc/index.adoc``, "Match, Then Permit"): the address,
``prot[1]`` against ``allow_ns``, the source ID in ``user[3:0]`` against
``src_id`` (0 is a wildcard) and ``AxLEN`` against ``allow_burst``. A window
opened with ``allow_ns = 1`` and ``src_id = 0`` therefore admits a single-beat
access with any value of the other sideband fields while ``prot[1]`` is 1.

``sideband_pair`` draws two sets of AxUSER, AxREGION, AxQOS, AxPROT[2] and
[0], AxCACHE[3], [2] and [0] (and WUSER for a write) in which every drawn bit
is 1 in one set and 0 in the other. AxPROT[1] (NS) stays 1, the polarity the
window matches. AxCACHE[1] (modifiable) stays 1: AMBA AXI IHI 0022 Issue E
A4.4 reserves every encoding with bit 1 clear and bit 3 or 2 set. AxLOCK stays 0: an
exclusive write that a slave refuses leaves its target unchanged, so its data
result is not defined.

``sideband_access`` runs one single-beat 32-bit access with one set and
returns the fields the ``m_axi`` pins carried at the address handshake (and
the W handshake of a write), so a caller can prove the stimulus reached the
port before it grades the response. No scoreboard grades ``m_axi``: the
caller grades the response and the data.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from env.sep_axi_agent import SepAxiOp
from env.sep_seeded_rng import SepSeededRng

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, take_handshake
from seq_lib.sep_inbound_attr_seq import CACHE_MODIFIABLE, PROT_NS, legal_cache
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter, SepInboundFilterCfg
from seq_lib.sep_sram_inbound_burst_seq import capture_ax, capture_wuser

EXT = "m_axi"
# Address-channel fields compared at the handshake.
SIDEBAND_AX = ("user", "region", "qos", "prot", "cache", "lock")
# AxPROT bits drawn: [0] privileged and [2] instruction.
PROT_DRAWN = 0b101
# AxCACHE bits drawn.
CACHE_DRAWN = 0b1111 & ~CACHE_MODIFIABLE
RESP_NAME = {-1: "TIMEOUT", 0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}


def _width(name: str) -> int:
    return len(getattr(cocotb.top, f"{EXT}_{name}"))


def sideband_pair(rng: SepSeededRng, *, write: bool) -> tuple[dict[str, int], dict[str, int]]:
    """Two sideband sets for one direction; every drawn bit differs between them."""
    ch = "aw" if write else "ar"
    widths = {n: _width(f"{ch}{n}") for n in ("user", "region", "qos")}
    if write:
        widths["wuser"] = _width("wuser")
    set_a = {n: rng.getrandbits(w) for n, w in widths.items()}
    set_b = {n: ~v & ((1 << widths[n]) - 1) for n, v in set_a.items()}
    prot_a = rng.getrandbits(3) & PROT_DRAWN
    cache_a = legal_cache(rng, modifiable=True)
    set_a.update(prot=PROT_NS | prot_a, cache=cache_a, lock=0)
    set_b.update(
        prot=PROT_NS | (~prot_a & PROT_DRAWN),
        cache=CACHE_MODIFIABLE | (~cache_a & CACHE_DRAWN),
        lock=0,
    )
    return set_a, set_b


async def open_ext_window(test, start: int, end: int, *, write: bool) -> None:
    """Allow ``m_axi`` onto ``start``..``end`` (inclusive) through inbound filter entry 0.

    The rule is programmed from ``s_axi``, which does not pass through the
    filter. Every entry is cleared first so no leftover rule widens the grant.
    Close it with ``SepInboundFilter(test).disable_all()``.
    """
    filt = SepInboundFilter(test)
    await filt.disable_all()
    await filt.program_rule(
        SepInboundFilterCfg(entry=0, allow_addr=start),
        read_allowed=True,
        write_allowed=write,
        end_addr=end,
    )
    test.logger.info(
        "inbound filter entry 0 allows %s %s on 0x%08x..0x%08x",
        EXT,
        "r+w" if write else "r",
        start,
        end,
    )


@dataclass
class SidebandAccess:
    """One ``m_axi`` access with a drawn sideband set, and what came back."""

    op: str  # "rd" or "wr"
    addr: int
    sb: dict[str, int]
    wdata: int = 0
    resp: int = -1
    rdata: int = 0
    timed_out: bool = False
    ax: dict[str, int] | None = None
    wuser: list[int] | None = None

    @property
    def resp_name(self) -> str:
        return RESP_NAME.get(self.resp, str(self.resp))

    def presented(self) -> dict[str, int] | None:
        """The compared address-channel fields at the handshake, or None if none was seen."""
        return None if self.ax is None else {f: self.ax[f] for f in SIDEBAND_AX}

    def missing(self) -> str | None:
        """Why the pins did not carry the drawn set, or None when they did."""
        want = {f: self.sb[f] for f in SIDEBAND_AX}
        seen = self.presented()
        wuser_ok = self.op == "rd" or self.wuser == [self.sb["wuser"]]
        if seen == want and wuser_ok:
            return None
        txt = f"{self.op} 0x{self.addr:08x}: {'aw' if self.op == 'wr' else 'ar'}={seen}"
        if self.op == "wr":
            txt += f" wuser={self.wuser}"
        return f"{txt}, drawn {self.sb}"

    def describe(self) -> str:
        sb = " ".join(f"{k}=0x{v:x}" for k, v in self.sb.items())
        data = f"wdata=0x{self.wdata:08x}" if self.op == "wr" else f"rdata=0x{self.rdata:08x}"
        return f"{EXT} {self.op} 0x{self.addr:08x} {sb} {data} resp={self.resp_name}"


async def sideband_access(
    test, op: str, addr: int, sb: dict[str, int], *, wdata: int = 0
) -> SidebandAccess:
    """One single-beat 32-bit ``m_axi`` access carrying ``sb``.

    ``op`` is "rd" or "wr". Returns the response, the read data and the fields
    the pins carried at the handshake.
    """
    acc = SidebandAccess(op, addr, sb, wdata=wdata)
    write = op == "wr"
    ax_task = cocotb.start_soon(capture_ax("aw" if write else "ar", EXT))
    w_task = cocotb.start_soon(capture_wuser(EXT)) if write else None
    attrs = {k: sb[k] for k in ("lock", "cache", "qos", "region", "wuser") if k in sb}
    seq = SepAxiAccessSeq(
        f"ext_sideband_{op}",
        op=SepAxiOp.WRITE if write else SepAxiOp.READ,
        addr=addr,
        wdata=wdata,
        length=4,
        size=2,
        user=sb["user"],
        prot=sb["prot"],
        attrs=attrs,
    )
    await test.start_ext_seq(seq)
    acc.ax = take_handshake(ax_task)
    acc.wuser = take_handshake(w_task) if w_task is not None else None
    acc.resp = seq.resp_code
    acc.timed_out = seq.timed_out
    acc.rdata = seq.rdata & 0xFFFF_FFFF
    return acc
