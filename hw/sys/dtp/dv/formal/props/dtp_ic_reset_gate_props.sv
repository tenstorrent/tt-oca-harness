// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal properties for the IC_RESET override gate of dtp. Each slice has one lifecycle level:
// dbg_disable_i.stap_smc for the SMC slice, dbg_disable_i.stap_sep for the SEP slice, and the OR of
// the levels that EXT_GATE selects for the external slice. While its level is 1 (closed), each
// .ovrd bit that the level gates is 0 at the output. While the level is 0, the bit is the ungated
// value. An SMC .ovrd bit that SMC_GATE does not select, and every .val bit, is always the ungated
// value. Attached to dtp by dtp_ic_reset_gate_bind.sv, which also selects the ungated value.
//
// The gate is combinational, so every assertion is an immediate one, checked at every step. The
// covers sample on the primary TAP's tck. Without the JTAG logic of the DTP (JTAG_ENABLE at 0) the
// external slice requests no override, so it has no cover.

`include "ocah_fv_macros.svh"

module dtp_ic_reset_gate_props #(
  parameter bit                                   JTAG_ENABLE = 1'b1,
  parameter int unsigned                          NUM_SMC     = 1,
  parameter int unsigned                          NUM_SEP     = 1,
  parameter int unsigned                          NUM_EXT     = 1,
  // The SMC .ovrd bits that stap_smc gates.
  parameter logic [NUM_SMC-1:0]                   SMC_GATE    = '0,
  // The levels that gate the external slice.
  parameter sep_lifecycle_ctrl_pkg::dbg_disable_t EXT_GATE    = '0
) (
  input logic                                 tck_i,
  input sep_lifecycle_ctrl_pkg::dbg_disable_t dbg_disable_i,
  input logic                 [NUM_SMC-1:0]   smc_ungated_ovrd_i,
  input logic                 [NUM_SMC-1:0]   smc_ungated_val_i,
  input logic                 [NUM_SMC-1:0]   smc_ovrd_i,          // jtag_ic_reset_smc_o.ovrd
  input logic                 [NUM_SMC-1:0]   smc_val_i,           // jtag_ic_reset_smc_o.val
  input logic                 [NUM_SEP-1:0]   sep_ungated_ovrd_i,
  input logic                 [NUM_SEP-1:0]   sep_ungated_val_i,
  input logic                 [NUM_SEP-1:0]   sep_ovrd_i,          // jtag_ic_reset_sep_o.ovrd
  input logic                 [NUM_SEP-1:0]   sep_val_i,           // jtag_ic_reset_sep_o.val
  input logic                 [NUM_EXT-1:0]   ext_ungated_ovrd_i,
  input logic                 [NUM_EXT-1:0]   ext_ungated_val_i,
  input logic                 [NUM_EXT-1:0]   ext_ovrd_i,          // jtag_ic_reset_ext_o.ovrd
  input logic                 [NUM_EXT-1:0]   ext_val_i            // jtag_ic_reset_ext_o.val
);

  localparam logic [NUM_SMC-1:0] SmcUnselected = ~SMC_GATE;

`ifdef FORMAL
  logic smc_level;
  logic sep_level;
  logic ext_level;
  assign smc_level = dbg_disable_i.stap_smc;
  assign sep_level = dbg_disable_i.stap_sep;
  assign ext_level = |(dbg_disable_i & EXT_GATE);

  // verilog_format: off
  // ---- SMC slice: stap_smc gates the bits SMC_GATE selects ----------------------------------
  if (SMC_GATE != '0) begin : gen_smc_gated
    always_comb begin
      `OCAH_FV_ASSERT_I(ast_ic_reset_smc_closed_holds_ovrd_low,
                        `OCAH_FV_IMPLIES(smc_level, (smc_ovrd_i & SMC_GATE) == '0))
      `OCAH_FV_ASSERT_I(ast_ic_reset_smc_open_passes_ovrd,
                        `OCAH_FV_IMPLIES(!smc_level, (smc_ovrd_i & SMC_GATE) ==
                                                     (smc_ungated_ovrd_i & SMC_GATE)))
    end
    `OCAH_FV_COVER(cov_ic_reset_smc_closed_holds_ovrd_low,
                   smc_level && (smc_ungated_ovrd_i & SMC_GATE) != '0, tck_i, 1'b1)
    `OCAH_FV_COVER(cov_ic_reset_smc_open_passes_ovrd,
                   !smc_level && (smc_ungated_ovrd_i & SMC_GATE) != '0, tck_i, 1'b1)
  end
  if (SmcUnselected != '0) begin : gen_smc_unselected
    always_comb begin
      `OCAH_FV_ASSERT_I(ast_ic_reset_smc_unselected_passes_ovrd,
                        (smc_ovrd_i & SmcUnselected) == (smc_ungated_ovrd_i & SmcUnselected))
    end
    `OCAH_FV_COVER(cov_ic_reset_smc_unselected_passes_ovrd,
                   smc_level && (smc_ungated_ovrd_i & SmcUnselected) != '0, tck_i, 1'b1)
  end

  // ---- SEP slice: stap_sep gates every bit --------------------------------------------------
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_ic_reset_sep_closed_holds_ovrd_low,
                      `OCAH_FV_IMPLIES(sep_level, sep_ovrd_i == '0))
    `OCAH_FV_ASSERT_I(ast_ic_reset_sep_open_passes_ovrd,
                      `OCAH_FV_IMPLIES(!sep_level, sep_ovrd_i == sep_ungated_ovrd_i))
  end
  `OCAH_FV_COVER(cov_ic_reset_sep_closed_holds_ovrd_low,
                 sep_level && sep_ungated_ovrd_i != '0, tck_i, 1'b1)
  `OCAH_FV_COVER(cov_ic_reset_sep_open_passes_ovrd,
                 !sep_level && sep_ungated_ovrd_i != '0, tck_i, 1'b1)

  // ---- External slice: the levels of EXT_GATE gate every bit --------------------------------
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_ic_reset_ext_closed_holds_ovrd_low,
                      `OCAH_FV_IMPLIES(ext_level, ext_ovrd_i == '0))
    `OCAH_FV_ASSERT_I(ast_ic_reset_ext_open_passes_ovrd,
                      `OCAH_FV_IMPLIES(!ext_level, ext_ovrd_i == ext_ungated_ovrd_i))
  end
  if (JTAG_ENABLE) begin : gen_ext_open_cover
    `OCAH_FV_COVER(cov_ic_reset_ext_open_passes_ovrd,
                   !ext_level && ext_ungated_ovrd_i != '0, tck_i, 1'b1)
  end
  if (JTAG_ENABLE && EXT_GATE != '0) begin : gen_ext_closed_covers
    `OCAH_FV_COVER(cov_ic_reset_ext_closed_holds_ovrd_low,
                   ext_level && ext_ungated_ovrd_i != '0, tck_i, 1'b1)
    `OCAH_FV_COVER(cov_ic_reset_ext_val_passes, ext_level && ext_ungated_val_i != '1, tck_i, 1'b1)
  end

  // ---- .val of every slice passes the gate --------------------------------------------------
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_ic_reset_smc_val_passes, smc_val_i == smc_ungated_val_i)
    `OCAH_FV_ASSERT_I(ast_ic_reset_sep_val_passes, sep_val_i == sep_ungated_val_i)
    `OCAH_FV_ASSERT_I(ast_ic_reset_ext_val_passes, ext_val_i == ext_ungated_val_i)
  end
  `OCAH_FV_COVER(cov_ic_reset_smc_val_passes, smc_level && smc_ungated_val_i != '1, tck_i, 1'b1)
  `OCAH_FV_COVER(cov_ic_reset_sep_val_passes, sep_level && sep_ungated_val_i != '1, tck_i, 1'b1)
  // verilog_format: on
`endif

endmodule : dtp_ic_reset_gate_props
