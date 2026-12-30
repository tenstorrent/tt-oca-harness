# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP system-bus sweep of the fabric paths that leave the SEP.

S0..S3 are ``smu_dtp_sep_dm_dmi_test``: TEST_DEV leaves SEP debug open and the
debug module comes out of reset. Every later step drives the debug module's
system bus (RISC-V Debug Specification 0.13, "System Bus Access"), which takes
8-, 16-, 32- and 64-bit accesses at any address aligned to the access size and
reports a failed access as a non-zero ``sbcs.sberror``, where 0 is no error.
Neither that specification nor a document or RDL in this tree maps an AXI
SLVERR or DECERR to a value of the field, so an errored access is graded
non-zero and the value read is logged as an observation.

S4: the SMU aperture. A SEP address in ``[SMU_GLOBAL_BASE_ADDR,
    SMU_GLOBAL_BASE_ADDR + SMU_REGION_SIZE)`` (``sep_cpu_ctrl`` reset values)
    goes to the outbound filter and then to the SMN (``hw/sys/sep/doc/
    fabric.adoc``), whose crossbar sends it to ``ext_out``. With outbound
    filter entries 1 (non-secure) and 2 (secure) open over the whole 56-bit
    space, since the SMU path sends an address with bit 55 set secure and
    every other address non-secure, every access size at
    every aligned offset of one doubleword, and a write and read at every
    address bit the aperture leaves free, the bit inverted from its value in
    the probe address, are held by the bench responder and read back.
S5: the alias remap. A local-master alias region adds its offset to address
    bits [55:12] of a request inside ``[region_start, region_end)``
    (``alias_remap`` register description), and a remapped address at or above
    4 GiB leaves on the outbound path. One page at a SEP address the local
    crossbar sends to the peripheral fabric is remapped by each power of two
    from 2^32 to 2^55 in turn; each write and read reaches the responder at
    the remapped address. On a hit the region's ``cacheable`` field replaces
    the whole AxCACHE (``alias_remap.rdl``, ``cacheable``: "This field will
    override all existing axcache bits"; ``hw/sys/sep/doc/cpu.adoc``: debug
    system-bus writes carry ``0b1111`` and reads ``0b0000``, and a hit in an
    outbound alias-remap region replaces AxCACHE with the region's
    ``REGION_ATTRS.cacheable`` field), so with the field at 0x0, 0xF, 0x3,
    0x5, 0xA and 0xC the write and the read each leave with that value. The wait for the two
    address handshakes of a leg is a bench bound, not a specification value, and its expiry
    fails the leaf. An offset that wraps the page field
    moves the page into the SEP view of the SMC SPM, where a write through the
    remap reads back both through it and directly and no address handshake
    leaves on the outbound interface meanwhile. The AP and STEE output
    remaps put region 0 of their windows at a programmed 512 KiB target, and a
    write and read there reach the responder at the target.
S6: responder errors. A one-shot SLVERR and DECERR from the responder on an
    outbound read and write each come back as a non-zero ``sberror``, and
    the next access at that address completes.
S7: the SMC aperture. A SEP address in the SMC window goes straight to the
    SMC's resources (``hw/sys/sep/doc/fabric.adoc``: "Neighboring SMC
    resources are accessed through the SMC global aperture"). Every access
    size at every aligned offset of one SPM doubleword and a write and read at
    every SPM address bit read back through the SEP view of the SMC window, and
    the outbound interface, which is the default subordinate of an address no
    aperture claims (``hw/sys/smu/doc/index.adoc``) and is backed by a responder
    that stores any address, sees no address handshake during the step.
S8: the external aperture. No adopter peripheral is attached to the SEP
    extension port, whose response the SMU port table ties to DECERR when
    unused (``hw/sys/smu/doc/port_table.adoc``, ``sep_external_resp_i``); the
    eFuse SHIM control word at its base is the one target in
    ``0x2000_0000``-``0x3FFF_FFFF`` that answers
    (``hw/sys/sep/dv/models/regs/sep_external.rdl``). No external TRNG is
    connected, and the integrator guide terminates ``ext_trng_axil`` in a
    DECERR slave then (``doc/integrator/src/smu.adoc``, "External TRNG").
    Every access size, offset and free address bit of the external aperture,
    an access back below the walk's base, and every address bit and byte
    offset of the TRNG window, returns a non-zero ``sberror`` for both reads
    and writes. One read of the eFuse SHIM control word at the window base
    completes without an error first: the system bus is live and the base
    decodes to the eFuse SHIM target (``hw/sys/sep/doc/memory_map.adoc``,
    "External Window Reference Model"), so the non-zero ``sberror`` of the
    refused accesses is not that of a dead bus.
S9: the SMC aperture at a moved base. The SMC aperture the SEP output fabric
    decodes is "programmed by SMC firmware and supplied to SEP/SMU integration
    logic" (``hw/sys/sep/doc/fabric.adoc``), and ``GLOBAL_BASE`` of
    ``smc_base_config`` is software read-write and aligned to the 16 MiB
    REGION_SIZE (``smc_base_config.rdl``). The system bus writes ``GLOBAL_BASE``
    through the SMC window with the 0xAA.. and then the 0x55.. pattern aligned
    to REGION_SIZE, so every base bit the alignment leaves free is driven to
    both values on the SEP-to-SMC port. An alias region of REGION_SIZE and one
    page, at a SEP address the local crossbar sends to the peripheral fabric,
    adds the offset from it to the moved window. Before the first write
    ``smc_global_base_o`` holds the RDL reset value of ``GLOBAL_BASE``. At each
    base ``smc_global_base_o`` and the readback of ``GLOBAL_BASE`` hold the
    base, VERSION_LO reads its RDL reset value and an SPM doubleword reads back.
    A write and a read at an offset with address bits [23:21] set, and at the
    last doubleword of the window, lie between the SMC unit apertures, where an
    access answers ``DECERR`` (``hw/sys/smc/doc/memmap.adoc``, "Address Space
    Organization"). Each returns a non-zero ``sberror`` and crosses the
    SEP-to-SMC port in one address handshake at its address with one ``DECERR``
    response, so the error is the SMC's answer. The first doubleword past the
    window matches neither aperture: the SEP sends an address at or above 4 GiB
    outside the SMC aperture to the outbound path
    (``hw/sys/sep/doc/fabric.adoc``) and the crossbar forwards it to ``ext_out``
    (``hw/sys/smu/doc/index.adoc``), so a write and a read there cross the
    outbound interface, not the SEP-to-SMC port, and the responder holds the
    word. No other address handshake crosses the outbound interface meanwhile.
    The RDL reset value written back over the moved window then serves
    VERSION_LO at the original address with the alias region off.

The order in which the free address bits of the SMU aperture (S4), the SMC SPM
window (S7) and the external aperture and TRNG window (S8) are walked, and the
order of the alias offsets 2^32 to 2^55 (S5), are drawn from the seed; every
bit and offset of each list is walked in every run.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from env.smu_axi_monitor import expected_decerr
from ocah_axi_vip import resp_name

from seq_lib.smu_addr_map import (
    SMC_CHIP_CONFIG_VERSION_LO,
    SMC_CHIP_CONFIG_VERSION_LO_RESET,
    c_header_u32,
)
from seq_lib.smu_axi_smc_cool_reset_in_flight_test_seq import _Link
from seq_lib.smu_boundary_regs import smc_base_config_u32
from seq_lib.smu_dtp_sep_dm_dmi_test_seq import (
    DMI_OP_READ,
    DMI_OP_WRITE,
    pack_dmi,
    smu_dtp_sep_dm_dmi_test_seq,
)
from seq_lib.smu_dtp_sep_dm_sba_test_seq import (
    _FILTER_CTRL_H,
    _REPO_ROOT,
    _SEP_ADDR_H,
    _SEP_CPU_CTRL_H,
    OUTBOUND_CFG_OPEN,
    OUTBOUND_END_ADDR,
    OUTBOUND_FILTER_CONFIG,
    OUTBOUND_START_ADDR,
    SBA_POLLS,
    SBADDRESS0_ADDR,
    SBCS_ADDR,
    SBCS_SBBUSY,
    SBCS_SBBUSYERROR,
    SBCS_SBERROR_MASK,
    SBCS_SBERROR_SHIFT,
    SBCS_SBERROR_W1C,
    SBCS_SBREADONADDR,
    SBDATA0_ADDR,
    SBDATA1_ADDR,
    _indexed_addr,
    smu_dtp_sep_dm_sba_test_seq,
)

_ALIAS_REMAP_C = _REPO_ROOT / "hw" / "ip" / "axi_alias_remap" / "regs" / "gen" / "c"
_ALIAS_REMAP_H = _ALIAS_REMAP_C / "alias_remap.h"
_ALIAS_REMAP_ADDR_H = _ALIAS_REMAP_C / "alias_remap_addr.h"
_SMC_ADDR_H = _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "smc_addr.h"

SMU_BASE = c_header_u32(_SEP_CPU_CTRL_H, "SEP_CPU_CTRL__SMU_GLOBAL_BASE_ADDR__ADDR_reset")
SMU_SIZE = c_header_u32(_SEP_CPU_CTRL_H, "SEP_CPU_CTRL__SMU_REGION_SIZE__SIZE_reset")
ADDR_MASK = (1 << c_header_u32(_FILTER_CTRL_H, "FILTER_CTRL__END_ADDR__END_ADDR_bw")) - 1
# Entry 1 admits the non-secure traffic of the whole space, entry 2 the secure
# traffic, which the SMU path sends for an address with bit 55 set.
SECURE_ENTRY = 2
SECURE_FILTER_CONFIG = _indexed_addr(
    "SEP_TOP_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_FILTER_CONFIG_BASE_ADDR", SECURE_ENTRY
)
SECURE_START_ADDR = _indexed_addr(
    "SEP_TOP_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_START_ADDR_BASE_ADDR", SECURE_ENTRY
)
SECURE_END_ADDR = _indexed_addr(
    "SEP_TOP_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_END_ADDR_BASE_ADDR", SECURE_ENTRY
)
OUTBOUND_CFG_SECURE = OUTBOUND_CFG_OPEN & ~c_header_u32(
    _FILTER_CTRL_H, "FILTER_CTRL__FILTER_CONFIG__ALLOW_NS_bm"
)

REMAP_REGION = _indexed_addr(
    "SEP_TOP_SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_REGION_BASE_ADDR", 0
)
REMAP_START = REMAP_REGION + c_header_u32(
    _ALIAS_REMAP_ADDR_H, "ALIAS_REMAP_REGION_REGION_START_BASE_ADDR"
)
REMAP_END = REMAP_REGION + c_header_u32(
    _ALIAS_REMAP_ADDR_H, "ALIAS_REMAP_REGION_REGION_END_BASE_ADDR"
)
REMAP_ATTRS = REMAP_REGION + c_header_u32(
    _ALIAS_REMAP_ADDR_H, "ALIAS_REMAP_REGION_REGION_ATTRS_BASE_ADDR"
)
REMAP_VALID = c_header_u32(_ALIAS_REMAP_H, "ALIAS_REMAP__REMAP_REGION__REGION_ATTRS__VALID_bm")
REMAP_CACHEABLE = c_header_u32(
    _ALIAS_REMAP_H, "ALIAS_REMAP__REMAP_REGION__REGION_ATTRS__CACHEABLE_bm"
)
REMAP_CACHEABLE_BP = c_header_u32(
    _ALIAS_REMAP_H, "ALIAS_REMAP__REMAP_REGION__REGION_ATTRS__CACHEABLE_bp"
)
# alias_remap.rdl cacheable[59:56]: "This field will override all existing axcache bits."
# hw/sys/sep/doc/cpu.adoc: debug system-bus writes carry 0b1111 and reads 0b0000, and a hit in an
# outbound alias-remap region replaces AxCACHE with the region's cacheable field. 0x0 clears the
# bits the write issues and 0xF sets the bits the read leaves clear, so every bit is seen at 0
# and at 1 on both channels and an OR with the write value or an AND with the read value fails.
# 0x3 and 0x5 tell the bit positions apart: over the two legs bit 0 reads (1, 1), bit 1 (1, 0),
# bit 2 (0, 1) and bit 3 (0, 0), four different pairs, so of the 24 ways to wire four field bits
# to four AxCACHE bits only the identity returns both values (0x3 alone passes the swaps 0/1 and
# 2/3, 0x5 alone the swaps 0/2 and 1/3; a leg equal to its own bit reversal, such as 0x6, passes
# the swaps 0/3 and 1/2 and the full reversal).
# 0xA and 0xC are the complements of 0x5 and 0x3. Over the four legs every ordered pair of bit
# positions (i, j) has a leg with bit i at 0 and bit j at 1, so a bit that reads the OR or the AND
# of its field bit with another field bit differs from the field in one leg; 0x3 and 0x5 alone
# leave ten such faults undetected (for example bit 0 reading f0 | f1, since bit 0 is 1 in both).
# Enumerated fault model, single faults on the identity wiring: the 23 other permutations, each
# bit stuck at 0 or 1, inverted, taken from the issued value, ORed or ANDed with the issued value,
# copied from, XORed, ORed or ANDed with another field bit, each pair of bits shorted as OR or as
# AND, and the four whole-word forms (all inverted, issued, ORed or ANDed with the issued value):
# 111 faults, of which the six legs pass none. Not modelled: two or more of these faults at once
# other than a permutation, a bit that reads three or more field bits (for example bit 0 reading
# f0 | (f1 & ~f3), which the six legs pass), and a fault that depends on the address, the ID or
# time.
# Bench-port premise: the compare is made at smu_axi_out, behind the SMU crossbar. cpu.adoc covers
# the path to the SEP boundary ("SEP forwards AxCACHE unchanged, except that a hit in an outbound
# alias-remap region replaces it"); hw/sys/smu/doc/index.adoc and
# doc/integrator/src/smu-composition.adoc have no AxCACHE sentence, so the compare also rests on
# the SMU crossbar carrying AxCACHE to ext_out unchanged, and its failure message names that.
REMAP_CACHEABLE_LEGS = (
    ("plain", 0x0),
    ("cacheable", 0xF),
    ("low_pair", 0x3),
    ("alternate", 0x5),
    ("alternate_high", 0xA),
    ("high_pair", 0xC),
)
REMAP_OFFSET_BM = c_header_u32(_ALIAS_REMAP_H, "ALIAS_REMAP__REMAP_REGION__REGION_ATTRS__OFFSET_bm")
REMAP_PAGE = 1 << c_header_u32(_ALIAS_REMAP_H, "ALIAS_REMAP__REMAP_REGION__REGION_ATTRS__OFFSET_bp")

SEP_EXTERNAL_BASE = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_EXTERNAL_BASE_ADDR")
SEP_EXTERNAL_SIZE = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_EXTERNAL_SIZE")
EFUSE_SHIM_BASE = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_BASE_ADDR")
EFUSE_SHIM_SIZE = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_SIZE")
AP_REGION_BASE = c_header_u32(_SEP_ADDR_H, "SEP_TOP_AP_REGION_BASE_ADDR")
STEE_REGION_BASE = c_header_u32(_SEP_ADDR_H, "SEP_TOP_STEE_REGION_BASE_ADDR")
AP_REMAP_0 = _indexed_addr(
    "SEP_TOP_SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_REGION_BASE_ADDR", 0
)
STEE_REMAP_0 = _indexed_addr(
    "SEP_TOP_SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP_REGION_BASE_ADDR", 0
)
_OUTPUT_REMAP_H = _REPO_ROOT / "hw/ip/output_remap/regs/gen/c/output_remap.h"
OUTPUT_REMAP_VALID = c_header_u32(
    _OUTPUT_REMAP_H, "OUTPUT_REMAP__OUTPUT_REMAP_REGION__REGION_ATTRS__VALID_bm"
)
# Output remap region targets: 512 KiB aligned (the SEP region granularity in
# the output_remap description), above 4 GiB and apart from both apertures.
AP_TARGET = 0xA0_0000_0000
STEE_TARGET = 0x50_0008_0000
TRNG_BASE = c_header_u32(_SEP_ADDR_H, "SEP_TOP_TRNG_BASE_ADDR")
TRNG_SIZE = c_header_u32(_SEP_ADDR_H, "SEP_TOP_TRNG_SIZE")

SMC_LOCAL_BASE = smc_base_config_u32("SMC_BASE_CONFIG__LOCAL_BASE__BASE_reset")
SMC_SPM_BASE = c_header_u32(_SMC_ADDR_H, "SMC_TOP_SPM_MEMORY_BASE_ADDR")
SMC_SPM_SIZE = c_header_u32(_SMC_ADDR_H, "SMC_TOP_SPM_MEMORY_SIZE")
SMC_REGION_SIZE = smc_base_config_u32("SMC_BASE_CONFIG__REGION_SIZE__SIZE_reset")
SMC_GLOBAL_BASE_RESET = smc_base_config_u32("SMC_BASE_CONFIG__GLOBAL_BASE__BASE_reset")
SMC_GLOBAL_BASE_REG = c_header_u32(_SMC_ADDR_H, "SMC_TOP_SMC_BASE_CONFIG_GLOBAL_BASE_BASE_ADDR")
# The two complementary patterns of the 56-bit GLOBAL_BASE, aligned to REGION_SIZE.
SMC_MOVED_BASES = tuple(
    pattern & ADDR_MASK & ~(SMC_REGION_SIZE - 1)
    for pattern in (0xAA_AAAA_AAAA_AAAA, 0x55_5555_5555_5555)
)
# Offsets into the SMC window: an SPM doubleword, an address with bits [23:21] set and the last
# doubleword of the window; SMC_REGION_SIZE itself is the first offset past it. The
# generated SMC map ends the external window at offset 0x7F_FFFF (hw/sys/smc/doc/memmap.adoc) and
# places no unit between there and the end of the 16 MiB window.
SMC_SPM_OFF = SMC_SPM_BASE - SMC_LOCAL_BASE + 0x200
SMC_GAP_OFF = 0xE0_0000
SMC_LAST_OFF = SMC_REGION_SIZE - 8

# A doubleword inside the SMU aperture, clear of the firmware console word the
# bench snoops at the aperture base.
SMU_PROBE = SMU_BASE + 0x1000_0100
# A SEP page the local crossbar sends to the peripheral fabric that is neither
# in the SMC window nor in the SMU aperture, so only the alias remap moves it.
REMAP_LOCAL = 0x7000_0000
REMAP_BITS = range(32, 56)
SMU_WALK_BITS = range(3, (SMU_SIZE - 1).bit_length())
SMC_WALK_BITS = range(3, SMC_SPM_SIZE.bit_length())
EXT_WALK_BITS = range(3, SEP_EXTERNAL_SIZE.bit_length() - 1)
TRNG_WALK_BITS = range(2, TRNG_SIZE.bit_length() - 1)

# RISC-V Debug Specification 0.13, sbcs.sberror: 0 is no error; 2 is the code the
# LSU fabric sequence grades for an access to a bad address.
SB_NO_ERROR = 0
SB_BUS_ERROR = 0b010
# Bench bound, not a specification value: clk_smu_i cycles the cacheable legs wait for the AW and
# the AR handshake of one system-bus write and read at smu_axi_out. No document gives a latency
# from the debug system bus to smu_axi_out; the expiry of the bound fails the leaf.
CACHEABLE_TAP_BOUND_CYCLES = 4000
# clk_smu_i cycles after the last system-bus access of a step before the outbound tap is read,
# so an address handshake that access caused is counted.
TAP_SETTLE_CYCLES = 64


def _pattern(tag: int, nbytes: int) -> int:
    word = (0x0123_4567_89AB_CDEF ^ (tag * 0x9E37_79B9_7F4A_7C15)) & ((1 << 64) - 1)
    return word & ((1 << (8 * nbytes)) - 1)


class _CacheTap:
    """AxADDR and AxCACHE of every address handshake on the outbound interface."""

    def __init__(self, dut) -> None:
        self._if = dut.u_axi_out_if
        self._clk = dut.clk_smu_i
        self.aw: list[tuple[int, int]] = []
        self.ar: list[tuple[int, int]] = []
        self._task = cocotb.start_soon(self._watch())

    def _int(self, name: str) -> int:
        val = getattr(self._if, name).value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on u_axi_out_if.{name}: {val}")
        return int(val)

    async def _watch(self) -> None:
        while True:
            await RisingEdge(self._clk)
            for ch, log in (("aw", self.aw), ("ar", self.ar)):
                if self._int(f"{ch}valid") and self._int(f"{ch}ready"):
                    log.append((self._int(f"{ch}addr"), self._int(f"{ch}cache")))

    def stop(self) -> None:
        if not self._task.done():
            self._task.cancel()


class _SmcPortTap:
    """AxADDR of every address handshake and the code of every response on the SEP-to-SMC port.

    Only the valid and ready bits are resolved each clock, and an address or a response code only
    at its handshake, so an unknown value outside a handshake is not an error.
    """

    _WRAP = "u_dut.u_smu.u_sep_dtp_wrap"

    def __init__(self, dut) -> None:
        self._clk = dut.clk_smu_i
        self._pins = {
            ch: tuple(getattr(dut, f"alias_{ch}{pin}_w") for pin in ("valid", "ready"))
            for ch in ("aw", "ar", "b", "r")
        }
        self._addr = {ch: getattr(dut, f"alias_{ch}addr_w") for ch in ("aw", "ar")}
        self._link = _Link(
            dut,
            "sep_to_smc",
            f"{self._WRAP}.sep_ext_to_smc_axi_req",
            f"{self._WRAP}.sep_ext_to_smc_axi_resp",
        )
        self._seen: dict[str, list[str]] = {ch: [] for ch in self._pins}
        self._task = cocotb.start_soon(self._watch())

    @staticmethod
    def _int(handle, name: str) -> int:
        val = handle.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on the SEP-to-SMC port {name}: {val}")
        return int(val)

    def _payload(self, ch: str) -> str:
        if ch in self._addr:
            return hex(self._int(self._addr[ch], f"{ch}addr"))
        code = self._link.field(str(self._link.resp.value), self._link.p[f"{ch}_resp"])
        if code is None:
            raise AssertionError(f"X/Z on the SEP-to-SMC port {ch}resp")
        return resp_name(code)

    async def _watch(self) -> None:
        while True:
            await RisingEdge(self._clk)
            for ch, (valid, ready) in self._pins.items():
                if self._int(valid, f"{ch}valid") and self._int(ready, f"{ch}ready"):
                    self._seen[ch].append(self._payload(ch))

    def take(self) -> dict[str, list[str]]:
        """AWADDR, ARADDR, BRESP and RRESP of the handshakes since the last call, by channel."""
        seen = {ch: values[:] for ch, values in self._seen.items() if values}
        for values in self._seen.values():
            values.clear()
        return seen

    def stop(self) -> None:
        self._task.cancel()


class smu_sep_sba_fabric_sweep_test_seq(smu_dtp_sep_dm_sba_test_seq):
    """Sweep the SEP outbound, SMC, external and TRNG paths from the debug system bus."""

    def __init__(self, test) -> None:
        super().__init__(test)
        self.mem = test.cfg.axi_out_mem
        self._sbcs: int | None = None
        self.steps: dict[str, bool] = {
            "s4": False,
            "s5": False,
            "s6": False,
            "s7": False,
            "s8": False,
            "s9": False,
        }

    def _draw_orders(self) -> None:
        """Draw the walk order of every bit and offset list; every element is kept."""
        self.seed = self.test.random_seed()
        self.rng = random.Random(self.seed)
        self.order: dict[str, list[int]] = {}
        for name, bits in (
            ("smu_bits", SMU_WALK_BITS),
            ("remap_offsets", REMAP_BITS),
            ("smc_bits", SMC_WALK_BITS),
            ("ext_bits", EXT_WALK_BITS),
            ("trng_bits", TRNG_WALK_BITS),
        ):
            order = list(bits)
            self.rng.shuffle(order)
            self.order[name] = order
        drawn = " ".join(f"{k}={v}" for k, v in self.order.items())
        self._log(f"SEED: RANDOM_SEED={self.seed} drawn {drawn}")

    async def _post(self, jtag, addr: int, data: int) -> None:
        """One DMI write scan; the next scan collects its status."""
        await self._dmi_scan(jtag, pack_dmi(addr, data, op=DMI_OP_WRITE))

    async def _sb(self, jtag, addr: int, size: int, data: int | None = None) -> tuple[int, int]:
        """One system-bus access of 2**size bytes; returns (sberror, read data).

        A DMI write completes within a few debug-module clocks, well inside the
        next scan, so writes are posted and only the sbcs poll collects status.
        """
        sbcs = (size << 17) | (SBCS_SBREADONADDR if data is None else 0)
        if sbcs != self._sbcs:
            await self._post(jtag, SBCS_ADDR, sbcs)
            self._sbcs = sbcs
        if data is not None and size == 3:
            await self._post(jtag, SBDATA1_ADDR, (data >> 32) & 0xFFFF_FFFF)
        await self._post(jtag, SBADDRESS0_ADDR, addr)
        if data is not None:
            await self._post(jtag, SBDATA0_ADDR, data & 0xFFFF_FFFF)
        for _ in range(SBA_POLLS):
            status = await self._dmi(jtag, SBCS_ADDR, 0, DMI_OP_READ)
            if not status & SBCS_SBBUSY:
                break
        else:
            raise AssertionError(f"system-bus access 0x{addr:08x}: sbbusy never cleared")
        if status & SBCS_SBBUSYERROR:
            raise AssertionError(f"system-bus access 0x{addr:08x}: sbbusyerror")
        if ((status >> 17) & 0x7) != size or bool(status & SBCS_SBREADONADDR) != (data is None):
            raise AssertionError(f"system-bus access 0x{addr:08x}: sbcs=0x{status:08x} lost")
        err = (status >> SBCS_SBERROR_SHIFT) & SBCS_SBERROR_MASK
        if err:
            await self._dmi(jtag, SBCS_ADDR, sbcs | SBCS_SBERROR_W1C, DMI_OP_WRITE)
            return err, 0
        if data is not None:
            return 0, 0
        value = await self._dmi(jtag, SBDATA0_ADDR, 0, DMI_OP_READ)
        if size == 3:
            value |= (await self._dmi(jtag, SBDATA1_ADDR, 0, DMI_OP_READ)) << 32
        return 0, value & ((1 << (8 << size)) - 1)

    async def _sb_ok(self, jtag, addr: int, size: int, data: int) -> None:
        err, _ = await self._sb(jtag, addr, size, data)
        if err:
            raise AssertionError(f"system-bus write 0x{addr:08x}: sberror={err}")

    async def _round_trips(self, jtag, cells, backdoor) -> tuple[dict, dict]:
        """Write then read each (local address, size, tag); compare against the pattern."""
        observed, want = {}, {}
        for addr, size, tag, where in cells:
            nbytes = 1 << size
            value = _pattern(tag, nbytes)
            werr, _ = await self._sb(jtag, addr, size, value)
            rerr, rdata = await self._sb(jtag, addr, size)
            held = self.mem.read_int(where, nbytes) if backdoor else rdata
            key = f"0x{addr:08x}/{nbytes}B"
            observed[key] = (werr, rerr, rdata, held)
            want[key] = (0, 0, value, value)
        return observed, want

    @staticmethod
    def _size_cells(base: int, tag0: int):
        """Every access size, with each of address bits [2:0] set and cleared between accesses."""
        steps = ((3, 0), (0, 1), (1, 2), (2, 4), (0, 7), (1, 6), (3, 0))
        return [(base + off, size, tag0 + i, base + off) for i, (size, off) in enumerate(steps)]

    async def _smu_aperture(self, jtag, sb) -> None:
        await self._sb_ok(jtag, OUTBOUND_START_ADDR, 3, 0)
        await self._sb_ok(jtag, OUTBOUND_END_ADDR, 3, ADDR_MASK)
        await self._sb_ok(jtag, OUTBOUND_FILTER_CONFIG, 2, OUTBOUND_CFG_OPEN)
        await self._sb_ok(jtag, SECURE_START_ADDR, 3, 0)
        await self._sb_ok(jtag, SECURE_END_ADDR, 3, ADDR_MASK)
        await self._sb_ok(jtag, SECURE_FILTER_CONFIG, 2, OUTBOUND_CFG_SECURE)
        cells = self._size_cells(SMU_PROBE, 0)
        # The size cells start and end on the same 64-bit access, which is one key.
        n_size_cells = len({(addr, size) for addr, size, _tag, _where in cells})
        for bit in self.order["smu_bits"]:
            # The bit inverted from its value in SMU_PROBE: bits 8 and 28 are set there and
            # are walked cleared, every other bit is walked set.
            addr = SMU_PROBE ^ (1 << bit)
            if not SMU_BASE <= addr < SMU_BASE + SMU_SIZE:
                raise AssertionError(f"walk address 0x{addr:x} left the SMU aperture")
            cells.append((addr, 2, 100 + bit, addr))
        observed, want = await self._round_trips(jtag, cells, backdoor=True)
        if len(observed) != n_size_cells + len(SMU_WALK_BITS):
            raise AssertionError(
                f"SMU aperture walk: {len(observed)} cells, want {n_size_cells} size cells and "
                f"one per walked bit ({len(SMU_WALK_BITS)})"
            )
        self._log(f"CHK-SEP-SBA-OUT-SWEEP {len(observed)} cells {observed}")
        sb.expect_eq(
            f"CHK-SEP-SBA-OUT-SWEEP drawn smu_bits={self.order['smu_bits']}",
            observed,
            want,
            evidence="CHK-SEP-SBA-OUT-SWEEP",
        )
        self.steps["s4"] = True

    async def _remap(self, jtag, sb, tap: _CacheTap) -> None:
        await self._sb_ok(jtag, REMAP_START, 3, REMAP_LOCAL)
        await self._sb_ok(jtag, REMAP_END, 3, REMAP_LOCAL + REMAP_PAGE)
        observed, want = {}, {}
        for bit in self.order["remap_offsets"]:
            offset = (1 << bit) & REMAP_OFFSET_BM
            await self._sb_ok(jtag, REMAP_ATTRS, 3, REMAP_VALID | offset)
            addr = REMAP_LOCAL + 8 * (bit - REMAP_BITS.start)
            got, exp = await self._round_trips(
                jtag, [(addr, 3, 200 + bit, addr + offset)], backdoor=True
            )
            observed.update({f"2^{bit} {k}": v for k, v in got.items()})
            want.update({f"2^{bit} {k}": v for k, v in exp.items()})
        self._log(f"CHK-SEP-SBA-REMAP-HIGH {observed}")
        sb.expect_eq(
            f"CHK-SEP-SBA-REMAP-HIGH drawn remap_offsets={self.order['remap_offsets']}",
            observed,
            want,
            evidence="CHK-SEP-SBA-REMAP-HIGH",
        )

        offset = (1 << REMAP_BITS.start) & REMAP_OFFSET_BM
        remapped = REMAP_LOCAL + offset
        caches = {}
        for label, cacheable in REMAP_CACHEABLE_LEGS:
            field = (cacheable << REMAP_CACHEABLE_BP) & REMAP_CACHEABLE
            await self._sb_ok(jtag, REMAP_ATTRS, 3, REMAP_VALID | field | offset)
            aw0, ar0 = len(tap.aw), len(tap.ar)
            await self._sb(jtag, REMAP_LOCAL, 3, _pattern(300, 8))
            await self._sb(jtag, REMAP_LOCAL, 3)
            for _ in range(CACHEABLE_TAP_BOUND_CYCLES):
                if len(tap.aw) > aw0 and len(tap.ar) > ar0:
                    break
                await ClockCycles(self.dut.clk_smu_i, 1)
            else:
                raise AssertionError(
                    f"bench bound expired: cacheable leg {label} saw {len(tap.aw) - aw0} AW and "
                    f"{len(tap.ar) - ar0} AR handshakes at smu_axi_out within "
                    f"{CACHEABLE_TAP_BOUND_CYCLES} clk_smu_i cycles (a bench bound, not a "
                    "specification value)"
                )
            caches[label] = (tap.aw[aw0:], tap.ar[ar0:])
        self._log(f"CHK-SEP-SBA-REMAP-CACHEABLE {caches}")
        # (AWADDR, ARADDR, AWCACHE, ARCACHE) of the write and the read of each leg, as captured
        # when the wait ends: each crossed at least once; the compare requires exactly one entry each.
        cache_observed = {
            label: ([a for a, _ in aw], [a for a, _ in ar], [c for _, c in aw], [c for _, c in ar])
            for label, (aw, ar) in caches.items()
        }
        sb.expect_eq(
            "CHK-SEP-SBA-REMAP-CACHEABLE AWCACHE and ARCACHE at smu_axi_out equal the region's "
            "cacheable field (bench-port premise: the SMU crossbar carries AxCACHE unchanged)",
            cache_observed,
            {
                label: ([remapped], [remapped], [cacheable], [cacheable])
                for label, cacheable in REMAP_CACHEABLE_LEGS
            },
            evidence="CHK-SEP-SBA-REMAP-CACHEABLE",
        )

        # An offset that wraps the 44-bit page field moves the page down into
        # the SEP view of the SMC SPM, where the SMC window rule takes it.
        self.smc_base = int(self.dut.smc_global_base_o.value)
        target = self._smc_view(SMC_SPM_BASE) + 4 * REMAP_PAGE
        wrap = (target - REMAP_LOCAL) & REMAP_OFFSET_BM
        await self._sb_ok(jtag, REMAP_ATTRS, 3, REMAP_VALID | REMAP_CACHEABLE | wrap)
        value = _pattern(310, 8)
        aw0, ar0 = len(tap.aw), len(tap.ar)
        werr, _ = await self._sb(jtag, REMAP_LOCAL + 8, 3, value)
        rerr, via_remap = await self._sb(jtag, REMAP_LOCAL + 8, 3)
        await self._sb_ok(jtag, REMAP_ATTRS, 3, 0)
        derr, direct = await self._sb(jtag, target + 8, 3)
        outbound = await self._outbound_since(tap, aw0, ar0)
        self._log(
            f"CHK-SEP-SBA-REMAP-SMC target=0x{target:x} errs=({werr},{rerr},{derr}) "
            f"remap=0x{via_remap:x} direct=0x{direct:x} outbound_aw_ar={outbound}"
        )
        sb.expect_eq(
            "CHK-SEP-SBA-REMAP-SMC",
            (werr, rerr, derr, via_remap, direct, outbound),
            (0, 0, 0, value, value, ([], [])),
            evidence="CHK-SEP-SBA-REMAP-SMC",
        )

        observed, want = {}, {}
        for name, csr, region, target in (
            ("AP", AP_REMAP_0, AP_REGION_BASE, AP_TARGET),
            ("STEE", STEE_REMAP_0, STEE_REGION_BASE, STEE_TARGET),
        ):
            await self._sb_ok(jtag, csr, 3, OUTPUT_REMAP_VALID | target)
            got, exp = await self._round_trips(
                jtag, [(region + 8, 3, 320 + len(observed), target + 8)], backdoor=True
            )
            await self._sb_ok(jtag, csr, 3, 0)
            observed[name], want[name] = next(iter(got.values())), next(iter(exp.values()))
        self._log(f"CHK-SEP-SBA-OUTPUT-REMAP {observed}")
        sb.expect_eq(
            "CHK-SEP-SBA-OUTPUT-REMAP", observed, want, evidence="CHK-SEP-SBA-OUTPUT-REMAP"
        )
        self.steps["s5"] = True

    async def _responder_errors(self, jtag, sb) -> None:
        observed, want = {}, {}
        for resp, name in ((2, "SLVERR"), (3, "DECERR")):
            addr = SMU_PROBE + 0x40 + 8 * resp
            self.mem.inject_error(addr, resp, read=True, write=False)
            observed[f"{name} read"] = (await self._sb(jtag, addr, 3))[0]
            self.mem.inject_error(addr, resp, read=False, write=True)
            observed[f"{name} write"] = (await self._sb(jtag, addr, 3, _pattern(resp, 8)))[0]
            got, _ = await self._round_trips(jtag, [(addr, 3, 400 + resp, addr)], backdoor=True)
            observed[f"{name} after"] = next(iter(got.values()))[:2]
            want[f"{name} read"] = want[f"{name} write"] = True
            want[f"{name} after"] = (SB_NO_ERROR, SB_NO_ERROR)
        self.mem.clear_errors()
        self._log(f"CHK-SEP-SBA-OUT-ERROR {observed}")
        self._log(f"OBSERVATION sberror code for the responder SLVERR and DECERR {observed}")
        verdict = {
            key: value if key.endswith("after") else value != SB_NO_ERROR
            for key, value in observed.items()
        }
        sb.expect_eq("CHK-SEP-SBA-OUT-ERROR", verdict, want, evidence="CHK-SEP-SBA-OUT-ERROR")
        self.steps["s6"] = True

    async def _outbound_since(self, tap: _CacheTap, aw0: int, ar0: int) -> tuple[list, list]:
        """AW and AR addresses the outbound interface took since the given tap counts.

        The outbound responder stores and returns any address, and ``ext_out`` is the default
        subordinate of a ``sep_out`` request no aperture claims (``hw/sys/smu/doc/index.adoc``),
        so a readback alone cannot tell the SMC window from a mis-decode that leaves there.
        """
        await ClockCycles(self.dut.clk_smu_i, TAP_SETTLE_CYCLES)
        return [hex(a) for a, _ in tap.aw[aw0:]], [hex(a) for a, _ in tap.ar[ar0:]]

    def _smc_view(self, local: int) -> int:
        base = self.smc_base
        return base + (local - SMC_LOCAL_BASE)

    async def _smc_window(self, jtag, sb, tap: _CacheTap) -> None:
        aw0, ar0 = len(tap.aw), len(tap.ar)
        self.smc_base = int(self.dut.smc_global_base_o.value)
        spm = self._smc_view(SMC_SPM_BASE)
        cells = self._size_cells(spm + 0x100, 500)
        for bit in self.order["smc_bits"]:
            addr = spm | (1 << bit)
            if addr == spm or addr >= spm + SMC_SPM_SIZE:
                # The next 2**bit boundary flips the bit from its value in spm.
                addr = (spm + (1 << bit)) & ~((1 << bit) - 1)
            if spm < addr < spm + SMC_SPM_SIZE:
                cells.append((addr, 2, 600 + bit, addr))
        observed, want = await self._round_trips(jtag, cells, backdoor=False)
        observed["outbound aw/ar"] = await self._outbound_since(tap, aw0, ar0)
        want["outbound aw/ar"] = ([], [])
        self._log(f"CHK-SEP-SBA-SMC-WINDOW {observed}")
        sb.expect_eq(
            f"CHK-SEP-SBA-SMC-WINDOW drawn smc_bits={self.order['smc_bits']}",
            observed,
            want,
            evidence="CHK-SEP-SBA-SMC-WINDOW",
        )
        self.steps["s7"] = True

    async def _external_decerr(self, jtag, sb) -> None:
        # Live control: the eFuse SHIM control word at the base of the external window answers
        # (hw/sys/sep/dv/models/regs/sep_external.rdl; hw/sys/sep/doc/memory_map.adoc routes it
        # to the eFuse wrapper). A read of it with sberror 0 shows the system bus is live and
        # the window base decodes to the eFuse SHIM target, so the non-zero sberror of the
        # accesses below is not that of a dead bus.
        shim_err, shim = await self._sb(jtag, EFUSE_SHIM_BASE, 2)
        self._log(
            f"OBSERVATION eFuse SHIM control word 0x{EFUSE_SHIM_BASE:08x} read sberror={shim_err} "
            f"value=0x{shim:08x} (value logged only)"
        )
        probe = SEP_EXTERNAL_BASE + 0x100
        cells = [(a, s) for a, s, _, _ in self._size_cells(probe, 0)]
        for bit in self.order["ext_bits"]:
            addr = probe | (1 << bit)
            if addr != probe and not EFUSE_SHIM_BASE <= addr < EFUSE_SHIM_BASE + EFUSE_SHIM_SIZE:
                cells.append((addr, 2))
        # Back below the probe, so every walked bit and the region nibble fall.
        cells.append((SEP_EXTERNAL_BASE + 0x10, 2))
        for bit in self.order["trng_bits"]:
            cells.append((TRNG_BASE | (1 << bit), 2))
        cells += [(TRNG_BASE + off, size) for size, off in ((0, 1), (1, 2), (0, 3), (2, 0))]
        observed, verdict, want = {}, {}, {}
        for addr, size in cells:
            key = f"0x{addr:08x}/{1 << size}B"
            werr, _ = await self._sb(jtag, addr, size, _pattern(addr, 1 << size))
            rerr, _ = await self._sb(jtag, addr, size)
            observed[key] = (werr, rerr)
            verdict[key] = (werr != SB_NO_ERROR, rerr != SB_NO_ERROR)
            want[key] = (True, True)
        observed["eFuse SHIM control read"] = shim_err
        verdict["eFuse SHIM control read"] = shim_err
        want["eFuse SHIM control read"] = SB_NO_ERROR
        self._log(f"CHK-SEP-SBA-EXTERNAL-DECERR {observed}")
        self._log(f"OBSERVATION sberror code for the external aperture {observed}")
        sb.expect_eq(
            "CHK-SEP-SBA-EXTERNAL-DECERR non-zero sberror drawn "
            f"ext_bits={self.order['ext_bits']} trng_bits={self.order['trng_bits']}",
            verdict,
            want,
            evidence="CHK-SEP-SBA-EXTERNAL-DECERR",
        )
        self.steps["s8"] = True

    async def _port_pair(
        self, jtag, smc_port: _SmcPortTap, addr: int, data: int
    ) -> tuple[int, tuple[int, int], tuple[dict, dict]]:
        """Write and read one doubleword.

        Returns the write ``sberror``, the read (``sberror``, data) and what the SEP-to-SMC port
        took for the write and for the read.
        """
        await ClockCycles(self.dut.clk_smu_i, TAP_SETTLE_CYCLES)
        smc_port.take()
        werr, _ = await self._sb(jtag, addr, 3, data)
        await ClockCycles(self.dut.clk_smu_i, TAP_SETTLE_CYCLES)
        wport = smc_port.take()
        read = await self._sb(jtag, addr, 3)
        await ClockCycles(self.dut.clk_smu_i, TAP_SETTLE_CYCLES)
        return werr, read, (wport, smc_port.take())

    async def _moved_smc_window(self, jtag, sb, tap: _CacheTap, smc_port: _SmcPortTap) -> None:
        aw0, ar0 = len(tap.aw), len(tap.ar)
        home = SMC_GLOBAL_BASE_RESET
        before = int(self.dut.smc_global_base_o.value)
        self._log(f"CHK-SEP-SBA-SMC-RESET-BASE before the first move 0x{before:014x}")
        sb.expect_eq(
            "CHK-SEP-SBA-SMC-RESET-BASE smc_global_base_o holds the RDL reset value of GLOBAL_BASE "
            "before the first move",
            hex(before),
            hex(home),
            evidence="CHK-SEP-SBA-SMC-RESET-BASE",
        )
        base_off = SMC_GLOBAL_BASE_REG - SMC_LOCAL_BASE
        version_off = SMC_CHIP_CONFIG_VERSION_LO - SMC_LOCAL_BASE
        await self._sb_ok(jtag, REMAP_START, 3, REMAP_LOCAL)
        await self._sb_ok(jtag, REMAP_END, 3, REMAP_LOCAL + SMC_REGION_SIZE + REMAP_PAGE)
        observed, verdict, want = {}, {}, {}
        # SEP address of the window's first byte: direct at the base out of reset, then the alias.
        view = home
        for idx, base in enumerate(SMC_MOVED_BASES):
            await self._sb_ok(jtag, view + base_off, 3, base)
            await ClockCycles(self.dut.clk_smu_i, TAP_SETTLE_CYCLES)
            port = int(self.dut.smc_global_base_o.value)
            offset = (base - REMAP_LOCAL) & REMAP_OFFSET_BM
            await self._sb_ok(jtag, REMAP_ATTRS, 3, REMAP_VALID | REMAP_CACHEABLE | offset)
            view = REMAP_LOCAL
            value = _pattern(700 + idx, 8)
            readback = await self._sb(jtag, view + base_off, 3)
            version = await self._sb(jtag, view + version_off, 2)
            spm_werr, _ = await self._sb(jtag, view + SMC_SPM_OFF, 3, value)
            spm = await self._sb(jtag, view + SMC_SPM_OFF, 3)
            key = f"0x{base:014x}"
            observed[key] = verdict[key] = (port, readback, version, spm_werr, spm)
            want[key] = (
                base,
                (SB_NO_ERROR, base),
                (SB_NO_ERROR, SMC_CHIP_CONFIG_VERSION_LO_RESET),
                SB_NO_ERROR,
                (SB_NO_ERROR, value),
            )
            for name, off, tag in (("gap", SMC_GAP_OFF, 710), ("last", SMC_LAST_OFF, 720)):
                werr, (rerr, _), crossed = await self._port_pair(
                    jtag, smc_port, view + off, _pattern(tag + idx, 8)
                )
                observed[f"{key} {name}"] = (werr, rerr, crossed)
                verdict[f"{key} {name}"] = (werr != SB_NO_ERROR, rerr != SB_NO_ERROR, crossed)
                addr = hex(base + off)
                want[f"{key} {name}"] = (
                    True,
                    True,
                    ({"aw": [addr], "b": ["DECERR"]}, {"ar": [addr], "r": ["DECERR"]}),
                )
            value = _pattern(730 + idx, 8)
            werr, read, crossed = await self._port_pair(
                jtag, smc_port, view + SMC_REGION_SIZE, value
            )
            held = self.mem.read_int(base + SMC_REGION_SIZE, 8)
            observed[f"{key} past"] = verdict[f"{key} past"] = (werr, read, held, crossed)
            want[f"{key} past"] = (SB_NO_ERROR, (SB_NO_ERROR, value), value, ({}, {}))
        await self._sb_ok(jtag, view + base_off, 3, home)
        await self._sb_ok(jtag, REMAP_ATTRS, 3, 0)
        await ClockCycles(self.dut.clk_smu_i, TAP_SETTLE_CYCLES)
        observed["restored"] = verdict["restored"] = (
            int(self.dut.smc_global_base_o.value),
            await self._sb(jtag, home + version_off, 2),
        )
        want["restored"] = (home, (SB_NO_ERROR, SMC_CHIP_CONFIG_VERSION_LO_RESET))
        verdict["outbound aw/ar"] = await self._outbound_since(tap, aw0, ar0)
        past = [hex(base + SMC_REGION_SIZE) for base in SMC_MOVED_BASES]
        want["outbound aw/ar"] = (past, past)
        self._log(f"CHK-SEP-SBA-SMC-MOVED {observed} outbound={verdict['outbound aw/ar']}")
        self._log(f"OBSERVATION sberror code between the SMC unit apertures {observed}")
        sb.expect_eq("CHK-SEP-SBA-SMC-MOVED", verdict, want, evidence="CHK-SEP-SBA-SMC-MOVED")
        self.steps["s9"] = True

    async def run(self) -> None:
        self._draw_orders()
        await smu_dtp_sep_dm_dmi_test_seq.run(self)
        sb = self.test.env.scoreboard
        jtag = self.jtag
        tap = _CacheTap(self.dut)
        smc_port = _SmcPortTap(self.dut)
        try:
            await self._smu_aperture(jtag, sb)
            await self._remap(jtag, sb, tap)
            # AXI monitor decode rule: the injected DECERR read and write are two DECERR beats.
            with expected_decerr("ext_out", 2):
                await self._responder_errors(jtag, sb)
            await self._smc_window(jtag, sb, tap)
            await self._external_decerr(jtag, sb)
            await self._moved_smc_window(jtag, sb, tap, smc_port)
        finally:
            tap.stop()
            smc_port.stop()
