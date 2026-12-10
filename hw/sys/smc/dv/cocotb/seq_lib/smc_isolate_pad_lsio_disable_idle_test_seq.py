# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The isolate request with its pad taken away by `DATA_CTRL.lsio_disable`.

Sources:

* `hw/sys/smc/doc/clk_rst.adoc`, "Isolation Controls": pin-based isolation is the isolation pin
  gated by `ISOLATE_REQ_PINEN_REG`.
* `hw/ip/gpio/doc/architecture.adoc`, "Data and Direction Ownership": `lsio_disable` gates both
  forms of LSIO selection; `DATA_CTRL.lsio_enable` reports the hardware request after the disable
  gate; the LSIO return path carries the pad input while an LSIO selection is active and
  `LSIO_PAD2CORE_IDLE` otherwise.
* `hw/sys/smc/doc/periphs.adoc`, "Peripheral Parameter Settings": `LSIO_PAD2CORE_IDLE` is 0 on
  every pad but the UART RX and CTS, I2C and I3C pads, so 0 on the Isolate Request pad.
* `doc/integrator/meta/ocah_gpio_table.csv`: the Isolate Request pad.

With `ISOLATE_REQ_PINEN_REG[3]` set and the pad high, `tb_isolate_req_o[3]` reads 1 and the pad's
`DATA_CTRL.lsio_enable` reads 1. With `lsio_disable` written 1 and the pad still high,
`lsio_enable` reads 0 and the request falls to 0, the idle level, and stays there; with
`lsio_disable` cleared the request returns.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

from .smc_addr_map import gpio_intf_u32, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_isolate_pin_utils import ISOLATE_REQ_PAD, ISOLATE_REQ_PINEN_REG, drive_isolate_pin

BIT3 = 1 << 3
DATA_CTRL = smc_indexed_addr(
    "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_BASE_ADDR", ISOLATE_REQ_PAD
)
LSIO_DISABLE = gpio_intf_u32("GPIO_INTF__DATA_CTRL__LSIO_DISABLE_bm")
LSIO_ENABLE = gpio_intf_u32("GPIO_INTF__DATA_CTRL__LSIO_ENABLE_bm")
#: Ceiling in `clk_smc_i` rises for the request to follow its inputs; expiry fails.
BOUND = 128
#: Consecutive rises on which a held level must agree.
HOLD = 64

CHK_FOLLOWS = "CHK-ISOLATE-PAD-LSIO-FOLLOWS"
CHK_IDLE = "CHK-ISOLATE-PAD-LSIO-DISABLE-IDLE"


class smc_isolate_pad_lsio_disable_idle_test_seq(SmcCsrSeq):
    """Raise the pin request, block the pad's LSIO, require the request at the idle level."""

    def __init__(self, name: str = "smc_isolate_pad_lsio_disable_idle_test_seq") -> None:
        super().__init__(name)
        self.legs = 0

    @staticmethod
    def _iso3() -> int:
        value = cocotb.top.tb_isolate_req_o.value
        assert value.is_resolvable, f"tb_isolate_req_o is X/Z: {value}"
        return (int(value) >> 3) & 1

    @staticmethod
    def _pad_driven_high() -> bool:
        dut = cocotb.top
        mask = 1 << ISOLATE_REQ_PAD
        return bool(
            int(dut.tb_gpio_ext_drive_en.value) & int(dut.tb_gpio_ext_drive_value.value) & mask
        )

    def drive_pin(self, label: str, level: int) -> None:
        del label
        drive_isolate_pin(cocotb.top, level)

    async def _await_iso3(self, want: int, label: str) -> int:
        last = -1
        for cycle in range(1, BOUND + 1):
            await RisingEdge(cocotb.top.clk_smc_i)
            last = self._iso3()
            if last == want:
                return cycle
        raise AssertionError(
            f"{label}: tb_isolate_req_o[3] stayed {last} for {BOUND} rises, want {want}"
        )

    async def _hold_iso3(self, want: int, label: str) -> None:
        for n in range(HOLD):
            await RisingEdge(cocotb.top.clk_smc_i)
            got = self._iso3()
            assert got == want, (
                f"{label}: rise {n + 1}/{HOLD} tb_isolate_req_o[3]={got}, want {want}"
            )

    async def _data_ctrl(self, label: str, write: int | None = None) -> int:
        if write is not None:
            await self.csr_write(label, DATA_CTRL, write)
        return int(await self.csr_read(f"{label}_RB", DATA_CTRL))

    async def body(self) -> None:
        dut = cocotb.top
        await self.wait_fuse_sense_done()
        dut.tb_isolate_sequence_trigger.value = 0
        dut.rst_cool_ni.value = 1
        self.drive_pin("PIN_LOW", 0)
        await self._hold_iso3(0, "IDLE")
        saved = await self._data_ctrl("DATA_CTRL_SAVE")
        assert not saved & LSIO_DISABLE, (
            f"DATA_CTRL.lsio_disable of pad {ISOLATE_REQ_PAD} reads 1 at entry"
        )
        pinen_saved = await self.csr_read("PINEN_SAVE", ISOLATE_REQ_PINEN_REG)
        await self.csr_write("PINEN_SET", ISOLATE_REQ_PINEN_REG, BIT3)
        await self.csr_read("PINEN_SET_RB", ISOLATE_REQ_PINEN_REG, expected=BIT3)

        self.drive_pin("PIN_HIGH", 1)
        up = await self._await_iso3(1, "PAD_HIGH")
        await self._hold_iso3(1, "PAD_HIGH_HOLD")
        owned = await self._data_ctrl("DATA_CTRL_OWNED")
        assert owned & LSIO_ENABLE and not owned & LSIO_DISABLE, (
            f"DATA_CTRL of pad {ISOLATE_REQ_PAD} reads 0x{owned:x} with the pad function active, "
            f"want lsio_enable 1 and lsio_disable 0"
        )

        blocked = await self._data_ctrl("DATA_CTRL_BLOCK", saved | LSIO_DISABLE)
        assert blocked & LSIO_DISABLE and not blocked & LSIO_ENABLE, (
            f"DATA_CTRL of pad {ISOLATE_REQ_PAD} reads 0x{blocked:x} after lsio_disable was "
            f"written 1, want lsio_disable 1 and lsio_enable 0"
        )
        down = await self._await_iso3(0, "LSIO_BLOCKED")
        await self._hold_iso3(0, "LSIO_BLOCKED_HOLD")
        assert self._pad_driven_high(), f"pad {ISOLATE_REQ_PAD} is no longer driven high"
        self.legs += 1
        cocotb.log.info(
            "%s: PINEN[3]=1 and pad %d driven high with DATA_CTRL=0x%x (lsio_disable=1, "
            "lsio_enable=0): tb_isolate_req_o[3]=0 after %d rises and on %d further rises, the "
            "idle level of the pad's LSIO input",
            CHK_IDLE,
            ISOLATE_REQ_PAD,
            blocked,
            down,
            HOLD,
        )

        restored = await self._data_ctrl("DATA_CTRL_UNBLOCK", saved)
        assert restored & LSIO_ENABLE and not restored & LSIO_DISABLE, (
            f"DATA_CTRL of pad {ISOLATE_REQ_PAD} reads 0x{restored:x} after lsio_disable was cleared"
        )
        back = await self._await_iso3(1, "LSIO_UNBLOCKED")
        await self._hold_iso3(1, "LSIO_UNBLOCKED_HOLD")
        self.drive_pin("PIN_LOW_END", 0)
        low = await self._await_iso3(0, "PAD_LOW")
        self.legs += 1
        cocotb.log.info(
            "%s: with lsio_disable=0 (DATA_CTRL=0x%x, lsio_enable=1) tb_isolate_req_o[3]=1 %d "
            "rises after pad %d went high and held %d rises; =1 again %d rises after lsio_disable "
            "was cleared (DATA_CTRL=0x%x); =0 %d rises after the pad went low",
            CHK_FOLLOWS,
            owned,
            up,
            ISOLATE_REQ_PAD,
            HOLD,
            back,
            restored,
            low,
        )
        await self.csr_write("PINEN_RESTORE", ISOLATE_REQ_PINEN_REG, pinen_saved)
        await self.csr_read("PINEN_RESTORE_RB", ISOLATE_REQ_PINEN_REG, expected=pinen_saved)
        drive_isolate_pin(dut, None)
