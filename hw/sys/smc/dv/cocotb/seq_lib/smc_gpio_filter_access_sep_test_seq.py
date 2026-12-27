# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""GPIO ACCESS_FILTER AxPROT gating: privileged accepted, unprivileged denied.

Both halves of the filter are exercised on the same address in the same locked
state, each paired with a privileged access as its positive control:

  * READ half -- an unprivileged read is refused with DECERR and does not carry
    the programmed word, while the privileged read returns that word.
    ``hw/ip/gpio/doc/architecture.adoc`` (Register Access Filtering) sends a
    mismatch "to an error responder", so the register's word must not appear;
    the responder's own word is not stated and is logged.
  * WRITE half -- an unprivileged write of the value that would DISARM the
    filter is refused with DECERR, the code the Programmer's Guide GPIO section
    (`doc/programmer/src/smc-programming.adoc`, "Configuring Access Filtering") specifies for a
    blocked transaction, and a privileged read afterwards shows the register
    unchanged.
  * SWEEP -- each of the eight AxPROT requirement values is programmed in turn
    and every AxPROT value is then driven against it on both halves; only the
    value equal to the requirement is admitted, every other one is refused.
    Each refused write carries the word that would move the requirement to
    its own AxPROT value, so a write that landed would re-target the filter
    and the readback with the admitted value would differ from the
    programmed word.
    The RDL describes the requirement fields as "only allow accesses with this
    prot value", and the filter compares the whole 3-bit field, so the
    admitted set is exactly one value, not a privilege threshold.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import gpio_intf_u32, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq

_SMC_REG_PY = Path(__file__).resolve().parents[3] / "regs" / "gen" / "py"
if str(_SMC_REG_PY) not in sys.path:
    sys.path.insert(0, str(_SMC_REG_PY))

from smc_reg import GPIO_INTF_ACCESS_FILTER_REG_DEFAULT  # noqa: E402

GPIO0_FILTER = smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_ACCESS_FILTER_BASE_ADDR", 0)
GPIO1_FILTER = smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_ACCESS_FILTER_BASE_ADDR", 1)

# Address, reset default and every field mask come from the SAME generated
# block, `gpio_intf` -- the block whose ACCESS_FILTER register these addresses
# select ([ADDRESS-FROM-AUTHORITATIVE-MAP]).
_FILTER_RESET = GPIO_INTF_ACCESS_FILTER_REG_DEFAULT
_FILTER_LOCK = (
    _FILTER_RESET
    | gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__WRITE_FILTER_ENABLE_bm")
    | gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__READ_FILTER_ENABLE_bm")
)
# The write and read halves carry their own AxPROT requirement fields, so the
# write legs use the AW-derived value and the read legs the AR-derived one.
_AWPROT_PRIV = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__AWPROT_REQUIREMENT_reset")
_ARPROT_PRIV = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__ARPROT_REQUIREMENT_reset")
_PROT_UNPRIV = 0
_AWPROT_REQ_BP = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__AWPROT_REQUIREMENT_bp")
_ARPROT_REQ_BP = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__ARPROT_REQUIREMENT_bp")
_REQ_MASK = gpio_intf_u32("GPIO_INTF__ACCESS_FILTER__AWPROT_REQUIREMENT_bm") | gpio_intf_u32(
    "GPIO_INTF__ACCESS_FILTER__ARPROT_REQUIREMENT_bm"
)
_PROT_VALUES = tuple(range(8))
AXI_RESP_DECERR = 3
_RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}


class smc_gpio_filter_access_sep_test_seq(SmcCsrSeq):
    """GPIO0/1 ACCESS_FILTER: privileged lock sticks; unprivileged is denied."""

    def __init__(self, name: str = "smc_gpio_filter_access_sep_test_seq") -> None:
        super().__init__(name)
        #: Response codes the DUT returned on each denied access, published so
        #: the testcase module can report measurements rather than flags.
        self.denied_resps: list[int] = []
        #: Read words that came with a refusal, logged and not compared.
        self.denied_words: set[int] = set()

    @staticmethod
    def _filter_word(requirement: int) -> int:
        """Both filters armed, both requirement fields set to ``requirement``."""
        return (_FILTER_LOCK & ~_REQ_MASK) | (
            (requirement << _AWPROT_REQ_BP) | (requirement << _ARPROT_REQ_BP)
        )

    async def _write_denied(self, name: str, addr: int, data: int, prot: int = _PROT_UNPRIV) -> int:
        """Unprivileged ACCESS_FILTER write must be refused with DECERR.

        DECERR is the code the GPIO programming guide specifies for a blocked
        transaction. The caller pairs this leg with the property that carries
        the security claim: the refused write must not take effect, proven by
        a privileged readback afterwards.
        """
        item = SmcSysAxiItem(f"wr_{name}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = 4
        item.wdata = data
        item.allow_error = True
        item.expect_error = True
        item.prot = prot
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code == AXI_RESP_DECERR, (
            f"{name} @ 0x{addr:08x}: an AxPROT={prot} write to a write-filtered "
            f"register must be refused with DECERR, got "
            f"resp={item.resp_code} ({_RESP_NAME.get(item.resp_code, '?')})"
        )
        self.denied_resps.append(item.resp_code)
        return item.resp_code

    async def _read_denied_decerr(
        self, name: str, addr: int, held: int, prot: int = _PROT_UNPRIV
    ) -> int:
        """A refused ACCESS_FILTER read must DECERR without the ``held`` register word.

        DECERR is the code the Programmer's Guide GPIO section
        (`doc/programmer/src/smc-programming.adoc`, "Configuring Access Filtering") specifies
        for a transaction whose protection bits do not match the filter.
        """
        item = SmcSysAxiItem(f"rd_{name}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = 4
        item.allow_error = True
        item.expect_error = True
        item.prot = prot
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code == AXI_RESP_DECERR, (
            f"{name} @ 0x{addr:08x}: expected DECERR, got "
            f"resp={item.resp_code} ({_RESP_NAME.get(item.resp_code, '?')})"
        )
        got = item.rdata & 0xFFFF_FFFF
        assert got != held, (
            f"{name} @ 0x{addr:08x}: the refused read returned the register word 0x{got:08x}"
        )
        self.denied_words.add(got)
        self.denied_resps.append(item.resp_code)
        return item.rdata

    async def _sweep_requirements(self, addr: int, current_awprot: int) -> int:
        """Drive every AxPROT value against every programmed requirement.

        Each requirement value is programmed with a write the previous
        requirement admits, then all eight AxPROT values are driven on both
        halves: the read and the write whose AxPROT equals the requirement must
        succeed, every other one must be refused. A refused write carries the
        filter word for its own AxPROT value, the value the register would
        hold had the write landed, so the readback with the admitted value
        that closes each requirement distinguishes a refused write from one
        that took effect.
        Returns the AWPROT value the filter admits when the sweep ends.
        """
        admitted = 0
        denied = 0
        for requirement in _PROT_VALUES:
            word = self._filter_word(requirement)
            await self.csr_write(f"GPIO0_FILTER_REQ{requirement}", addr, word, prot=current_awprot)
            current_awprot = requirement
            for prot in _PROT_VALUES:
                tag = f"GPIO0_FILTER_REQ{requirement}_PROT{prot}"
                if prot == requirement:
                    await self.csr_read(f"{tag}_RD", addr, expected=word, prot=prot)
                    await self.csr_write(f"{tag}_WR", addr, word, prot=prot)
                    admitted += 2
                else:
                    await self._read_denied_decerr(f"{tag}_RD", addr, word, prot=prot)
                    await self._write_denied(f"{tag}_WR", addr, self._filter_word(prot), prot=prot)
                    denied += 2
            await self.csr_read(
                f"GPIO0_FILTER_REQ{requirement}_AFTER", addr, expected=word, prot=requirement
            )
        cocotb.log.info(
            "CHK-GPIO-FILTER-SWEEP: GPIO0 ACCESS_FILTER admitted %d and refused %d "
            "accesses over %d requirement values x %d AxPROT values on both halves; "
            "each requirement admits exactly the AxPROT value equal to it, and the "
            "register still read the programmed word after refused writes that "
            "carried a different requirement",
            admitted,
            denied,
            len(_PROT_VALUES),
            len(_PROT_VALUES),
        )
        return current_awprot

    async def body(self) -> None:
        await self.wait_fuse_sense_done()

        monitor = getattr(getattr(self, "env", None), "axi_monitor", None)
        if monitor is not None:
            monitor.expected_decerr_addrs.update({GPIO0_FILTER, GPIO1_FILTER})

        got = await self.csr_read(
            "GPIO0_FILTER_PRE", GPIO0_FILTER, expected=_FILTER_RESET, prot=_PROT_UNPRIV
        )
        cocotb.log.info("CHK-GPIO-FILTER-PRE: GPIO0 ACCESS_FILTER reset 0x%x with AxPROT=0", got)

        await self.csr_write("GPIO0_FILTER_LOCK", GPIO0_FILTER, _FILTER_LOCK, prot=_AWPROT_PRIV)
        got = await self.csr_read(
            "GPIO0_FILTER_PRIV", GPIO0_FILTER, expected=_FILTER_LOCK, prot=_ARPROT_PRIV
        )
        cocotb.log.info("CHK-GPIO-FILTER-PRIV: GPIO0 ACCESS_FILTER 0x%x with AxPROT=1", got)

        resp = await self._read_denied_decerr("GPIO0_FILTER_UNPRIV", GPIO0_FILTER, _FILTER_LOCK)
        cocotb.log.info(
            "CHK-GPIO-FILTER-UNPRIV: GPIO0 ACCESS_FILTER AxPROT=0 read -> resp=%s, rdata "
            "0x%08x is not the armed word 0x%x",
            _RESP_NAME.get(AXI_RESP_DECERR),
            resp & 0xFFFF_FFFF,
            _FILTER_LOCK,
        )

        # Write half of the same filter, on the same address, in the same locked
        # state. The payload is `_FILTER_RESET`, the value that would CLEAR both
        # filter-enable bits: if the refused write had landed, the filter would
        # have disarmed itself, so the privileged readback that follows is a
        # direct test of "the refused write took no effect" rather than a
        # response-code observation.
        wr_resp = await self._write_denied("GPIO0_FILTER_UNPRIV_WR", GPIO0_FILTER, _FILTER_RESET)
        got = await self.csr_read(
            "GPIO0_FILTER_AFTER_DENIED_WR",
            GPIO0_FILTER,
            expected=_FILTER_LOCK,
            prot=_ARPROT_PRIV,
        )
        # Positive control for the deny: the same address in the same state still
        # accepts a PRIVILEGED write, so the refusal above is the AxPROT filter
        # and not a window that stopped accepting writes altogether.
        await self.csr_write("GPIO0_FILTER_PRIV_WR", GPIO0_FILTER, _FILTER_LOCK, prot=_AWPROT_PRIV)
        cocotb.log.info(
            "CHK-GPIO-FILTER-WR-DENY: GPIO0 ACCESS_FILTER AxPROT=0 write of "
            "0x%x refused with resp=%s (%d) and the register still reads 0x%x, "
            "so the denied write took no effect; a privileged write to the same "
            "address in the same state is accepted",
            _FILTER_RESET,
            _RESP_NAME.get(wr_resp, "?"),
            wr_resp,
            got,
        )

        # The sweep ends with requirement 7 admitted, so the relock write must
        # carry that AxPROT before the GPIO1 legs assume the reset requirement.
        last_awprot = await self._sweep_requirements(GPIO0_FILTER, _AWPROT_PRIV)
        await self.csr_write("GPIO0_FILTER_RELOCK", GPIO0_FILTER, _FILTER_LOCK, prot=last_awprot)
        await self.csr_read(
            "GPIO0_FILTER_RELOCKED", GPIO0_FILTER, expected=_FILTER_LOCK, prot=_ARPROT_PRIV
        )

        await self.csr_write("GPIO1_FILTER_LOCK", GPIO1_FILTER, _FILTER_LOCK, prot=_AWPROT_PRIV)
        got = await self.csr_read(
            "GPIO1_FILTER_PRIV", GPIO1_FILTER, expected=_FILTER_LOCK, prot=_ARPROT_PRIV
        )
        resp = await self._read_denied_decerr("GPIO1_FILTER_UNPRIV", GPIO1_FILTER, _FILTER_LOCK)
        cocotb.log.info(
            "CHK-GPIO-FILTER-GPIO1: GPIO1 ACCESS_FILTER priv=0x%x unpriv rdata=0x%08x DECERR",
            got,
            resp & 0xFFFF_FFFF,
        )
        cocotb.log.info(
            "OBS-GPIO-FILTER-DENIED-RDATA: refused reads carried %s; no document gives the "
            "word, so it is not compared",
            sorted(f"0x{word:08x}" for word in self.denied_words),
        )
