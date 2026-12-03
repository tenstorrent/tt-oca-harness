<!--
SPDX-License-Identifier: Apache-2.0
SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
-->

# OpenTitan I3C (temporary import)

RTL copied from lowRISC/opentitan `hw/ip/i3c/rtl` at
5cc5fd0de0852c33aa1adb75fd4199439b42c0d5, for a PD evaluation of replacing the
CHIPS Alliance I3C core in the SMC. Not a Bender vendor package.

Edits applied:

- Assertion macros renamed to `OCAH_OT_*`.
- TL-UL parameter names and the `tlul_pkg::GET` opcode in ALL_CAPS, matching `hw/common/tlul`.
- `i3c_prim_subreg`: a renamed copy of upstream `prim_subreg` (the harness's copy has no
  `reinit_i`), used only by `i3c_reg_top.sv`.
- `ceil_udiv` in `i3c_consts_pkg`, in place of `prim_util_pkg::ceil_udiv`.
- RAM configuration types renamed to the harness's `prim_ram_1p_pkg`.
- Buffer, DAT and DCT memories exported as ports. The added ports name the entry types as
  `i3c_hci_pkg::i3c_dat_mem_t` and `i3c_hci_pkg::i3c_dct_mem_t`.
- `rmw_intg_chk_en_i` and `rmw_intg_error_o` connections removed from the `tlul_adapter_sram`
  instances in `i3c_part_primary`; the harness's adapter has no such ports, and upstream ties
  the check off.

`upstream/hw/ip/i3c/data/i3c.hjson` is copied from the same commit, without the
`BUFFER` window, which `SWDirectMsgBuf = 0` removes from the register block.
`overlay/regs/ot_i3c/regs/ot_i3c.rdl` is exported from it as addrmap `ot_i3c` by
upstream reggen at that commit together with `tools/regs/reggen_wrapper.py`'s
SystemRDL exporter; the harness's vendored reggen predates this hjson's format.
