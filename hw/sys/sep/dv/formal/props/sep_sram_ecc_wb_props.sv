// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// ECC write-back load term of the SEP scratch SRAM memory_interface (sep_sram_ecc_wb.sby, top
// sep_sram_ecc_wb_sby_top). An access enters the macro access pipe with checks_rdata 1 whenever
// it is the read half of a read-modify-write: is_rmw is accept && axi_to_mem_is_rmw, which needs a
// write, and checks_rdata is ENABLE_ECC && accept && (!we || is_rmw)
// (hw/ip/memory_interface/rtl/memory_interface.sv:299, 302-311). The pipe moves an entry
// unchanged and its reset value is all zero (:313-325). macro_rdata_correctable is checks_rdata
// AND the decoder's single-bit error (:413). So no returned entry has is_rmw or a correctable
// error without checks_rdata.
// Immediate asserts, checked in every cycle after the first edge with rst_ni low (seen_i).
//   ast_sram_ecc_wb_checked     checks_rdata 0 with !uncorrectable 1 and
//                               (is_rmw || (correctable && !later_write)) 1 never occurs
//                               (memory_interface.sv:429-432, row [- 0 1 1] of
//                               ecc_writeback_load).
// Each tw_ twin must fail: its counterexample shows that the term moves.
//   tw_sram_ecc_rmw_ret         the read half of a read-modify-write returns.
//   tw_sram_ecc_corr_ret        a returned read has a correctable error.
//   tw_sram_ecc_unchecked_ret   an access returns with checks_rdata 0 (a whole-word write).

`include "ocah_fv_macros.svh"

module sep_sram_ecc_wb_props (
  input logic seen_i,
  input logic owes_rsp_i,
  input logic checks_rdata_i,
  input logic is_rmw_i,
  input logic correctable_i,
  input logic uncorrect_i,
  input logic later_write_i
);

`ifdef FORMAL
  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_sram_ecc_wb_checked,
                      !seen_i || !(!checks_rdata_i && !uncorrect_i &&
                                   (is_rmw_i || (correctable_i && !later_write_i))))

    `OCAH_FV_ASSERT_I(tw_sram_ecc_rmw_ret, !seen_i || !is_rmw_i)
    `OCAH_FV_ASSERT_I(tw_sram_ecc_corr_ret, !seen_i || !correctable_i)
    `OCAH_FV_ASSERT_I(tw_sram_ecc_unchecked_ret, !seen_i || !(owes_rsp_i && !checks_rdata_i))
  end
  // verilog_format: on
`endif

endmodule : sep_sram_ecc_wb_props
