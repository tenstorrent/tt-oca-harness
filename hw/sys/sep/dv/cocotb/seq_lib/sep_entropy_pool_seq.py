# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Entropy-pool aperture driver (sep_entropy_pool_aperture_test).

64-bit AXI-Lite drain of the fabric Entropy Pool target
(``hw/sys/sep/doc/memory_map.adoc`` EPOOL). Live offsets: status ``0x00``,
irq-cause ``0x08``, pop ``0x10``; every other in-window offset and every write
is SLVERR (``hw/sys/sep/doc/fabric.adoc``).
"""

from __future__ import annotations

from env.sep_axi_agent import SepAxiOp
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import agg_from_pic, window
from sep_reg_meta import EDN, ENTROPY_SOURCE, RegBlock, sym

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_bringup_seq import EDN_CTRL, EDN_CTRL_AUTO, ESRC_CTRL

# Aperture from hw/sys/sep/doc/memory_map.adoc EPOOL. Occupancy and pool_low are graded
# from the live status / aggregator flags, not from a FIFO watermark.
POOL_BASE = window("EPOOL").base
POOL_STATUS = sym("ENTROPY_POOL_STATUS_REG_ADDR")
POOL_IRQ_CAUSE = sym("ENTROPY_POOL_IRQ_CAUSE_REG_ADDR")
POOL_POP = sym("ENTROPY_POOL_DATA_REG_ADDR")
if (POOL_STATUS, POOL_IRQ_CAUSE, POOL_POP) != (
    POOL_BASE,
    POOL_BASE + sym("ENTROPY_POOL_IRQ_CAUSE_REG_OFFSET"),
    POOL_BASE + sym("ENTROPY_POOL_DATA_REG_OFFSET"),
):
    raise RuntimeError("entropy-pool RDL addresses do not match the EPOOL window")
# Occupancy ceiling used only as the CHK-WRITE-SLVERR room bound: a 32-entry FIFO
# of 64-bit words (hw/sys/sep/doc/trng.adoc:35-37). The live STATUS.level /
# pool_edn_req_o compare grades fullness, not this constant.
FIFO_DEPTH = 32
# DV unit in core cycles for the fill-stall poll cap (STALL_POLL_CAP) and the
# CHK-STALL-DURATION hold. Not a specification value; the stall flag is the
# verdict, and this unit only sizes the wait and the hold.
STALL_THRESH = 4096

RESP_OKAY = 0
RESP_SLVERR = 2

# STATUS and IRQ_CAUSE field geometry from the SEP_ENTROPY_POOL RDL export.
_POOL = RegBlock("SEP_ENTROPY_POOL")
ST_LEVEL_MASK = _POOL.field_mask("STATUS", "fifo_level")
ST_LEVEL_LSB = _POOL.field_lsb("STATUS", "fifo_level")
ST_POOL_LOW = _POOL.field_mask("STATUS", "pool_low")
ST_FILL_STALL = _POOL.field_mask("STATUS", "fill_stall")
ST_POOL_ERROR = _POOL.field_mask("STATUS", "pool_error")
CAUSE_POOL_LOW = _POOL.field_mask("IRQ_CAUSE", "pool_low")
CAUSE_FILL_STALL = _POOL.field_mask("IRQ_CAUSE", "fill_stall")
CAUSE_POOL_ERROR = _POOL.field_mask("IRQ_CAUSE", "pool_error")


def pool_level(status: int) -> int:
    """STATUS.fifo_level of a pool STATUS read."""
    return (status & ST_LEVEL_MASK) >> ST_LEVEL_LSB


def pool_flag(status: int, mask: int) -> int:
    """One single-bit STATUS field as 0/1."""
    return 1 if status & mask else 0


IRQ_POOL_LOW = agg_from_pic("Entropy pool low")
IRQ_FILL_STALL = agg_from_pic("Entropy pool fill stall")

# Live register offsets from the RDL, and the address bits that the live
# decode does not use: every bit above the highest live offset, up to the top
# of the 4 KB EPOOL window. Each live offset with one such bit set is a
# high-bit mirror; a decode that ignores that bit for that register aliases it
# to the live register. hw/sys/sep/doc/entropy_pool.adoc:49-50 makes every
# unmapped offset answer SLVERR with zero data, so every mirror is walked.
LIVE_OFFS = (
    POOL_STATUS - POOL_BASE,
    POOL_IRQ_CAUSE - POOL_BASE,
    POOL_POP - POOL_BASE,
)
MIRROR_BITS = tuple(range(max(LIVE_OFFS).bit_length(), (window("EPOOL").size - 1).bit_length()))
_ALIAS_UNMAPPED = tuple(off | (1 << b) for off in LIVE_OFFS for b in MIRROR_BITS)
# Upper 32-bit word of each live register.
# hw/sys/sep/regs/blocks/sep_entropy_pool/sep_entropy_pool.rdl declares every register
# `regwidth = 64; accesswidth = 64;`, so a 32-bit beat at +4 is not a legal
# access to that register and must be refused without a side effect.
HALF_UPPER = (
    ("status", POOL_STATUS + 4),
    ("irq-cause", POOL_IRQ_CAUSE + 4),
    ("data", POOL_POP + 4),
)
# Unique-dead offset: 0x18 is the unused [4:3]=11 code below the mirror bits,
# so it is neither a live offset nor a high-bit mirror. A decode that maps that
# code to a live register answers OKAY only there. It is walked every seed.
_UNIQUE_DEAD = (0x18,)

# Legal disable: MODULE_ENABLE=0, every other CTRL field at its reset (including
# SHA256_WHITENING_ENABLE=1). A hand-cleared multi-bit field is an alert.
ESRC_CTRL_DISABLE = ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=0)
# EDN_CTRL.EDN_ENABLE is mubi4 and resets to mubi-false. MODULE_ENABLE=0 does
# not drop AUTO-mode EDN acks while CSRNG still has a seed, so fill-stall
# needs EDN_ENABLE=False to leave the pool request outstanding without ack.
# Every other field keeps its AUTO bring-up value.
_EDN_ENABLE = EDN.fields("CTRL")["EDN_ENABLE"]
EDN_CTRL_DISABLE = (EDN_CTRL_AUTO & ~_EDN_ENABLE["bm"]) | (
    (_EDN_ENABLE["reset"] << _EDN_ENABLE["bp"]) & _EDN_ENABLE["bm"]
)


class SepEntropyPoolCfg:
    """RANDCFG: extra accepted pops.

    Every seed walks ``alias_offs`` (every high-bit mirror of each live
    register) and the unique-dead offset (``unmapped_offs``). The
    seed only picks the extra pop count.
    """

    def __init__(self, seed: int) -> None:
        self.seed = seed
        rng = SepSeededRng(seed)
        self.extra_pops = rng.randrange(1, 5)
        self.alias_offs = _ALIAS_UNMAPPED
        self.unmapped_offs = _UNIQUE_DEAD

    def summary(self) -> str:
        aliases = ",".join(f"0x{o:x}" for o in self.alias_offs)
        return (
            f"seed={self.seed} extra_pops={self.extra_pops} "
            f"alias=[{aliases}] "
            f"extra_dead=[{','.join(f'0x{o:x}' for o in self.unmapped_offs)}]"
        )


class SepEntropyPool(SepAxiRegDriver):
    """64-bit beats on the pool aperture; ESRC_CTRL writes stay 32-bit.

    ``nbytes=4`` issues one 32-bit beat (AxSIZE=2) at ``addr`` instead.
    ``allow_timeout=True`` on a read returns the sequence with ``timed_out`` set
    and ``resp_code`` -1 when the read does not answer, for the caller to grade.
    It also leaves the read response ungraded by the scoreboard, so the caller
    grades both ``timed_out`` and ``resp_code``.
    """

    _DRIVER_TAG = "POOL"

    async def access(
        self,
        addr: int,
        *,
        write: bool = False,
        wdata: int = 0,
        expect_error: bool = False,
        nbytes: int = 8,
        allow_timeout: bool = False,
    ) -> SepAxiAccessSeq:
        if nbytes not in (4, 8):
            raise ValueError(f"pool access is 4 or 8 bytes, not {nbytes}")
        seq = SepAxiAccessSeq(
            f"pool_{'wr' if write else 'rd'}{'' if nbytes == 8 else '32'}_0x{addr:08x}",
            op=SepAxiOp.WRITE if write else SepAxiOp.READ,
            addr=addr,
            wdata=wdata,
            length=nbytes,
            size=None if nbytes == 8 else 2,
            expect_error=expect_error,
            allow_ungraded_read_resp=allow_timeout,
            allow_timeout=allow_timeout,
        )
        await self.test.start_seq(seq)
        return seq

    async def status(self) -> int:
        seq = await self.access(POOL_STATUS)
        if seq.resp_code != RESP_OKAY:
            raise AssertionError(f"pool status resp={seq.resp_code}, expected OKAY")
        return seq.rdata

    async def irq_cause(self) -> int:
        seq = await self.access(POOL_IRQ_CAUSE)
        if seq.resp_code != RESP_OKAY:
            raise AssertionError(f"pool irq-cause resp={seq.resp_code}, expected OKAY")
        return seq.rdata

    async def disable_esrc(self) -> None:
        await self._wr(ESRC_CTRL, ESRC_CTRL_DISABLE)

    async def enable_esrc(self) -> None:
        await self._wr(ESRC_CTRL, ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=1))

    async def disable_edn(self) -> None:
        await self._wr(EDN_CTRL, EDN_CTRL_DISABLE)

    async def enable_edn(self) -> None:
        await self._wr(EDN_CTRL, EDN_CTRL_AUTO)


def _selftest() -> None:
    assert POOL_BASE == 0x1095_0000
    assert FIFO_DEPTH == 32
    assert STALL_THRESH == 4096
    assert LIVE_OFFS == (0x00, 0x08, 0x10)
    assert MIRROR_BITS == tuple(range(5, 12))
    assert len(_ALIAS_UNMAPPED) == len(LIVE_OFFS) * len(MIRROR_BITS) == 21
    assert {0x20, 0x28, 0x30, 0x100, 0x400, 0x800, 0x200, 0x208, 0x810} <= set(_ALIAS_UNMAPPED)
    cfg = SepEntropyPoolCfg(1)
    assert cfg.alias_offs == _ALIAS_UNMAPPED
    assert cfg.unmapped_offs == (0x18,)
    assert not set(cfg.unmapped_offs) & set(_ALIAS_UNMAPPED)
    assert 1 <= cfg.extra_pops <= 4
    # Every seed walks the full alias set.
    for pinned in (1, 2, 3):
        pinned_cfg = SepEntropyPoolCfg(pinned)
        assert pinned_cfg.alias_offs == _ALIAS_UNMAPPED
    # Disable keeps whitening at reset-1 and only clears MODULE_ENABLE.
    assert ENTROPY_SOURCE.value("CTRL") & ~0x2 == ESRC_CTRL_DISABLE
    assert EDN_CTRL_DISABLE == 0x9669
    assert (EDN_CTRL_DISABLE & ~0xF) == (EDN_CTRL_AUTO & ~0xF)


_selftest()
