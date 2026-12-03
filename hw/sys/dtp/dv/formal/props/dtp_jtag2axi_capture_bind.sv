// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches dtp_jtag2axi_capture_props to every jtag2axi instance under the formal top. Internal
// signals reach the property module through this port list only; the RTL carries no properties.

bind jtag2axi dtp_jtag2axi_capture_props #(
  .FIELDS_W (AxiSingleOpAddrBits + AxiSingleOpWstrbBits + AxiSingleOpSizeBits)
) u_dtp_jtag2axi_capture_props (
  .tck_i              (tck_i),
  .trst_ni            (trst_ni),
  .update_en_i        (update_en_i),
  .select_single_op_i (select_AXISingleOp_i),
  .security_disable_i (security_disable_i),
  .shift_fields_i     ({shift_register_q_tclk[AxiSingleOpAddrHigh:AxiSingleOpAddrLow],
                        shift_register_q_tclk[AxiSingleOpWstrbHigh:AxiSingleOpWstrbLow],
                        shift_register_q_tclk[AxiSingleOpSizeHigh:AxiSingleOpSizeLow]}),
  .capture_fields_i   ({capture_data_tclk[AxiSingleOpAddrHigh:AxiSingleOpAddrLow],
                        capture_data_tclk[AxiSingleOpWstrbHigh:AxiSingleOpWstrbLow],
                        capture_data_tclk[AxiSingleOpSizeHigh:AxiSingleOpSizeLow]})
);
