# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Constants and helpers shared by the SEP fabric and remap tests.

* AXI response codes (IHI 0022 A3.4.4) and their names, with -1 for a
  response that never arrived.
* ``granule8``: the 8-byte filter granule that holds an address, as a
  ``(start, end)`` pair inside the filter address field.
* ``OUTBOUND_MBX_MAGIC``: the console and verdict magic words that the bench
  outbound responder decodes, read from ``tb/sep_outbound_mbx.sv`` so the two
  cannot drift.
* ``OTHERS_SOURCE_ID``: the AxUSER value of ``OTHERS``, the whole field zero
  (``hw/sys/sep/doc/fabric.adoc``, Transaction Routing: "``OTHERS`` (AxUSER
  zero)").
* ``outbound_ns`` and ``outbound_user``: AxPROT[1] of a request as it leaves on
  the SMU, AP or STEE path, and the whole AxUSER of the AP and STEE paths
  (``hw/sys/sep/doc/fabric.adoc``, ``sep-outbound-attributes-table``).
* ``SEP_SOURCE_ID``: SEP's source ID on the SMU path, 0xF
  (``doc/integrator/src/smu-composition.adoc``, outbound attributes table).
* ``SepSrcIdGrade`` and ``draw_src_users``: the grade of the SMU-path source
  ID against ``SEP_SOURCE_ID`` and of the reserved AxUSER[11:4] against 0, and
  the issued AxUSER pair that shows the replacement. The grade reads
  AxUSER[3:0] under the "Source ID carrier" record
  (``hw/sys/sep/dv/docs/SEP_TB_ARCH.adoc``, ``sep-standin-src-id-carrier``).
* ``lsu_attrs``: the AW/AR attributes of one CPU-LSU access on the no_cpu
  ``s_axi`` splice.
* ``lsu_kw``: the driver ``init_read`` / ``init_write`` keyword arguments of
  one 4-byte CPU-LSU access, built on ``lsu_attrs``.
"""

from __future__ import annotations

import re
from pathlib import Path

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge
from sep_reg_meta import INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0

RESP_OKAY = 0
RESP_EXOKAY = 1
RESP_SLVERR = 2
RESP_DECERR = 3
RESP_NAME = {-1: "TIMEOUT", 0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}

# START_ADDR / END_ADDR field of a filter entry (the same in both banks).
FILTER_ADDR_MASK: int = INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.field_mask(
    "START_ADDR", "start_addr"
)


def resp_name(code: int) -> str:
    """Name of an AXI response code; ``none(<code>)`` for any other value."""
    return RESP_NAME.get(code, f"none({code})")


async def resp_user(ch: str) -> int | str:
    """BUSER, or RUSER of the RLAST beat, at the next ``s_axi`` response handshake.

    An unresolvable value (X or Z bits) returns its bit string.
    """
    top = cocotb.top
    valid = getattr(top, f"s_axi_{ch}valid")
    ready = getattr(top, f"s_axi_{ch}ready")
    user = getattr(top, f"s_axi_{ch}user")
    while True:
        await RisingEdge(top.clk_i)
        await ReadOnly()
        if valid.value == 1 and ready.value == 1 and (ch == "b" or top.s_axi_rlast.value == 1):
            v = user.value
            return int(v) if v.is_resolvable else str(v)


def user_text(v: int | str | None) -> str:
    """A captured response user as text: ``none``, 12-bit hex, or the raw bit string."""
    if v is None:
        return "none"
    return f"0x{v:03x}" if isinstance(v, int) else v


def granule8(addr: int) -> tuple[int, int]:
    """The 8-byte granule that holds ``addr``, inside the filter address field."""
    return addr & ~0x7 & FILTER_ADDR_MASK, addr | 0x7


def _outbound_mbx_magic() -> tuple[int, ...]:
    sv = Path(__file__).resolve().parents[2] / "tb" / "sep_outbound_mbx.sv"
    text = sv.read_text()
    words = []
    for name in ("Magic0", "MagicPass", "MagicFail"):
        m = re.search(
            rf"localparam\s+logic\s*\[31:0\]\s*{name}\s*=\s*32'h([0-9A-Fa-f_]+)\s*;", text
        )
        if m is None:
            raise RuntimeError(f"{sv}: localparam {name} not found")
        words.append(int(m.group(1).replace("_", ""), 16))
    return tuple(words)


OUTBOUND_MBX_MAGIC: tuple[int, ...] = _outbound_mbx_magic()


# AxUSER[3:0] carries the source ID that the filters match against src_id
# (hw/ip/axi_filter/doc/index.adoc, "Match, Then Permit", names the source ID;
# hw/sys/smc/doc/assets/smc-traffic-filters.svg names AxUSER[3:0], the
# "Source ID carrier" record in hw/sys/sep/dv/docs/SEP_TB_ARCH.adoc).
SRC_ID_MASK: int = 0xF
# OTHERS is AxUSER zero, every bit of the field (hw/sys/sep/doc/fabric.adoc,
# Transaction Routing).
OTHERS_SOURCE_ID: int = 0
# SEP's source ID on the SMU path (doc/integrator/src/smu-composition.adoc:207,
# the SEP row of the outbound attributes table).
SEP_SOURCE_ID: int = 0xF
# AxUSER[11:4] are reserved and driven as 0 on the SMU path
# (doc/integrator/src/smu-composition.adoc:212-213, under the same table).
USER_RSVD_SHIFT: int = 4


def lsu_attrs(addr: int, size: int = 2, *, write: bool = False) -> dict[str, int]:
    """AxCACHE, AxREGION, AxQOS, AxLOCK (and WUSER on a write) of one CPU-LSU access.

    The specification keys AxCACHE on the ``mrac`` side-effect bit of the region:
    0b0000 on a side-effect region and 0b1111 otherwise; AxREGION is address bits
    [31:28] (hw/sys/sep/doc/cpu.adoc:123-127). The AxCACHE value here is keyed on
    AxSIZE instead (0 for AxSIZE <= 2, 0b1111 for an 8-byte aligned AxSIZE 3):
    bench shaping, as are AxQOS 0, AxLOCK 0 and WUSER ``SEP_SOURCE_ID`` on a
    write. No CHK grades them against the specification; a check that compares
    AxCACHE compares it with the issued value, and a bench control may compare
    them as stimulus at the ``s_axi`` port (CTRL-SHIM-HALF-BUS in
    ``tests/efuse/sep_efuse_shim_response_fault_test.py``).
    The keys are the ``attrs`` keys of the SEP AXI agent sequences.
    """
    if size > 3 or (size == 3 and addr % 8):
        raise ValueError(f"no LSU access has AxSIZE {size} at 0x{addr:08x}")
    attrs = {"cache": 0xF if size == 3 else 0x0, "region": addr >> 28, "qos": 0, "lock": 0}
    if write:
        attrs["wuser"] = SEP_SOURCE_ID
    return attrs


def lsu_kw(addr: int, prot: int, write: bool = False) -> dict:
    """Driver keyword arguments of one 4-byte CPU-LSU access to ``addr``.

    AxPROT ``prot`` and AxUSER ``SEP_SOURCE_ID``; every other attribute, WUSER
    on a write included, comes from ``lsu_attrs``.
    """
    return {"size": 2, "prot": prot, "user": SEP_SOURCE_ID, **lsu_attrs(addr, write=write)}


def outbound_ns(path: str, addr: int) -> int:
    """AxPROT[1] of a request leaving on ``path`` ("smu", "ap" or "stee") at ``addr``.

    ``addr`` is the outgoing address, so the remapped one on the AP and STEE paths.
    """
    if path == "ap":
        return 1
    if path in ("smu", "stee"):
        return 1 - ((addr >> 55) & 1)
    raise ValueError(f"no NS rule for outbound path {path!r}")


def outbound_user(path: str) -> int:
    """The whole AxUSER of a request leaving on ``path`` ("ap" or "stee").

    Both paths set ``OTHERS``, AxUSER zero, so a check compares every AxUSER
    bit with it. The SMU path sets SEP's ID only in AxUSER[3:0]: grade it with
    ``SepSrcIdGrade``.
    """
    if path in ("ap", "stee"):
        return OTHERS_SOURCE_ID
    raise ValueError(f"no stated source-ID value for outbound path {path!r}")


class SepSrcIdGrade:
    """AxUSER[3:0] of the SMU-path beats of one leaf, graded against ``SEP_SOURCE_ID``.

    ``hw/sys/sep/doc/fabric.adoc`` (``sep-outbound-attributes-table``) states
    that the SMU path replaces the initiator's source ID with SEP's ID, and
    ``doc/integrator/src/smu-composition.adoc`` gives SEP's ID as 0xF. The
    grade is:

    * per beat (``note``): AxUSER[3:0] is known, is not OTHERS (0) and equals
      ``SEP_SOURCE_ID``, and the reserved AxUSER[11:4] is 0
      (``smu-composition.adoc:212-213``);
    * per leaf (``finish``): every beat carries the same AxUSER[3:0], and the
      issued AxUSER[3:0] of the beats show the replacement. A constant output
      over two distinct issued values differs from at least one of them, so it
      is a replacement and not a pass-through. An issued value counts toward
      the two only when it is neither OTHERS (0) nor ``SEP_SOURCE_ID``, since
      the output of a pass-through equals an issued ``SEP_SOURCE_ID``. An
      issued OTHERS (0) shows the replacement on its own, because the output
      is not 0.

    The source ID is AxUSER[3:0] (the "Source ID carrier" record,
    ``hw/sys/sep/dv/docs/SEP_TB_ARCH.adoc``). ``chk_line`` gives the
    ``CHK-<tag>-SRC-ID`` PASS line with the observed values of AxUSER[3:0] and
    AxUSER[11:4] only when the per-beat and per-leaf grades pass, and raises
    the FAIL line otherwise. Each caller passes its own ``min_nonzero_issued``.
    """

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.observed: list[int] = []
        self.observed_rsvd: set[int] = set()
        self.issued: set[int] = set()
        self.issued_rsvd: set[int] = set()

    def note(self, user: int | None, issued: int | None = None) -> str | None:
        """Record one beat; returns the failure reason, or None when the beat passes.

        ``issued`` is the AxUSER the initiator drove, or None when the bench
        does not drive it (a CPU or firmware access).
        """
        if user is None:
            return "AxUSER is X or Z"
        sid = user & SRC_ID_MASK
        rsvd = user >> USER_RSVD_SHIFT
        self.observed.append(sid)
        self.observed_rsvd.add(rsvd)
        if issued is not None:
            self.issued.add(issued & SRC_ID_MASK)
            self.issued_rsvd.add(issued >> USER_RSVD_SHIFT)
        if rsvd:
            return f"AxUSER[11:4]=0x{rsvd:x}; reserved, driven as 0"
        if sid == OTHERS_SOURCE_ID:
            return f"AxUSER[3:0]=0x{sid:x} is OTHERS; the SMU path sets SEP's ID"
        if sid != SEP_SOURCE_ID:
            return f"AxUSER[3:0]=0x{sid:x}; SEP's ID is 0x{SEP_SOURCE_ID:x}"
        return None

    def value(self) -> int | None:
        return self.observed[0] if self.observed else None

    def finish(self, *, min_nonzero_issued: int = 2) -> str | None:
        """Leaf-level failure reason, or None when the leaf passes.

        ``min_nonzero_issued`` is the number of distinct issued AxUSER[3:0]
        values, other than OTHERS (0) and ``SEP_SOURCE_ID``, the beats must
        carry (2 for a bench master that drives the source ID). With 0, the
        beats must include one issued OTHERS (0) instead (the secure DMA, which
        drives OTHERS).
        """
        if not self.observed:
            return "no SMU-path beat was graded"
        vals = sorted(set(self.observed))
        if len(vals) != 1:
            return f"AxUSER[3:0] differs between SMU-path beats: {_hexset(vals)}"
        if min_nonzero_issued == 0:
            proof = OTHERS_SOURCE_ID in self.issued
        else:
            other = self.issued - {OTHERS_SOURCE_ID, SEP_SOURCE_ID}
            proof = len(other) >= min_nonzero_issued
        if not proof:
            return (
                f"the SMU-path beats were issued with AxUSER[3:0] {_hexset(self.issued)}; "
                "the replacement is not visible on them"
            )
        return None

    def summary(self) -> str:
        return (
            f"beats={len(self.observed)} constant={int(len(set(self.observed)) == 1)} "
            f"not_others={int(OTHERS_SOURCE_ID not in self.observed)} "
            f"issued_src_ids={_hexset(self.issued)}"
        )

    def chk_line(self, *, min_nonzero_issued: int) -> str:
        """``CHK-<tag>-SRC-ID``: the PASS line when every graded beat carries
        ``SEP_SOURCE_ID`` and AxUSER[11:4] 0 and ``finish(min_nonzero_issued=...)``
        passes; otherwise logs the FAIL line at ERROR and raises it."""
        import logging

        vals = sorted(set(self.observed))
        why = self.finish(min_nonzero_issued=min_nonzero_issued)
        ok = vals == [SEP_SOURCE_ID] and self.observed_rsvd == {0} and why is None
        sid = f"0x{vals[0]:x}" if len(vals) == 1 else _hexset(vals)
        line = (
            f"CHK-{self.tag}-SRC-ID {'PASS' if ok else 'FAIL'}: path=smu src_id={sid} "
            f"expected=0x{SEP_SOURCE_ID:x} user_11_4={_hexset(self.observed_rsvd)} "
            f"expected_11_4=0x0 issued_11_4={_hexset(self.issued_rsvd)} "
            f"beats={len(self.observed)}"
        )
        if why is not None:
            line += f" reason={why}"
        if not ok:
            logging.getLogger("cocotb").error("%s", line)
            raise AssertionError(line)
        return line


def draw_src_users(rng) -> tuple[int, int]:
    """Two 12-bit AxUSER values for a bench master on the SMU path.

    AxUSER[3:0] of each is neither OTHERS (0) nor ``SEP_SOURCE_ID`` and the two
    differ, so the replacement is visible to ``SepSrcIdGrade``; AxUSER[11:4] of
    each is non-zero, so a path that changes only bits [3:0] shows on the upper
    bits.
    """
    ids = [v for v in range(1, 16) if v != SEP_SOURCE_ID]
    a = rng.choice(ids)
    b = rng.choice([v for v in ids if v != a])
    return ((rng.randrange(1, 256) << 4) | a, (rng.randrange(1, 256) << 4) | b)


def _hexset(vals) -> str:
    return "{" + ",".join(f"0x{v:x}" for v in sorted(vals)) + "}"
