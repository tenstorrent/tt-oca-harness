// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// km_kpv coverage-exclusion claims. Immediate asserts, checked in every cycle. Each backs the
// coverage exclusion that names it.
//
// SEP-KM-KPV-EXT-ACK (sep_regblock_exclusions.el, u_km_kpv_reg, 17 rows):
//   ast_kpv_ext_acked     decoded_req_is_external & ~external_wr_ack & ~external_rd_ack is never 1
//                         (km_kpv_reg.sv:281). Rows: Condition 31 "111"; Branch 6 (1) "0,1,-"
//                         and Block 76 (external_pending <= '1), the arm that needs it.
//   ast_kpv_extpend_zero  external_pending is 0 from the first warm reset on (:277-282).
//                         Row: Toggle external_pending.
//   ast_kpv_stall_rd_zero cpuif_req_stall_rd is 0 from the first warm reset on (:223). Rows:
//                         Branch 2 (1) "1,1,0,..." and (5) "1,0,-,0,-,1,0"; Condition 812 "101";
//                         Condition 813 "1"; Condition 814 "01", "11"; Toggle cpuif_req_stall_rd.
//   ast_kpv_stall_wr_zero cpuif_req_stall_wr is 0 from the first warm reset on (:224). Rows:
//                         Branch 2 (3) "1,0,-,1,0,..."; Condition 812 "110"; Condition 815 "1";
//                         Condition 816 "01", "11"; Toggle cpuif_req_stall_wr.
// SEP-KM-KPV-VIOL-SHAPE (sep_crypto_tie_exclusions.el, u_kpv):
//   ast_kpv_fifo_shape    from the first cold or warm reset on, each km_fifo entry has
//                         wr_violation 1 only with is_wr 1 and rd_violation 1 only with is_wr 0
//                         (km_kpv.sv:441-468).
//   ast_kpv_cond28        km_override never has is_wr 0 with wr_violation 1 (:476-478,
//                         Condition 28 "01").
//   ast_kpv_cond30        km_override never has is_wr 1 with rd_violation 1 (:487-489,
//                         Condition 30 "01").
// Each tw_ twin states that one term never moves and must fail: its counterexample shows the
// reset guard is reached and that external requests, acks, each arm of the AXI-Lite accept logic,
// FIFO pushes and violations all occur after it, so each ast_ label is checked on live traffic.
//   tw_kpv_warm_seen, tw_kpv_ext_req, tw_kpv_ext_rdack, tw_kpv_ext_wrack, tw_kpv_rd_arm1,
//   tw_kpv_wr_arm, tw_kpv_rd_arm3    twins of the SEP-KM-KPV-EXT-ACK labels.
//   tw_kpv_fifo_rst_seen, tw_kpv_fifo_push, tw_kpv_fifo_nonempty, tw_kpv_fifo1_viol,
//   tw_kpv_ovr_is_wr, tw_kpv_ovr_wr_viol, tw_kpv_ovr_rd_viol    twins of the SEP-KM-KPV-VIOL-SHAPE
//   labels.

`include "ocah_fv_macros.svh"

module sep_km_kpv_props (
  input logic       warm_seen_i,
  input logic       ext_pend_i,
  input logic       stall_rd_i,
  input logic       stall_wr_i,
  input logic       dec_is_ext_i,
  input logic       ext_wr_ack_i,
  input logic       ext_rd_ack_i,
  input logic [1:0] n_in_flight_i,
  input logic       axil_arvalid_i,
  input logic       axil_prev_rd_i,
  input logic       axil_awvalid_i,
  input logic       axil_wvalid_i,
  input logic       kpv_seen_i,
  input logic       fifo0_is_wr_i,
  input logic       fifo0_wr_viol_i,
  input logic       fifo0_rd_viol_i,
  input logic       fifo1_is_wr_i,
  input logic       fifo1_wr_viol_i,
  input logic       fifo1_rd_viol_i,
  input logic       ovr_is_wr_i,
  input logic       ovr_wr_viol_i,
  input logic       ovr_rd_viol_i,
  input logic       fifo_push_i,
  input logic [1:0] fifo_wptr_i,
  input logic [1:0] fifo_rptr_i
);

`ifdef FORMAL
  logic rd_arm1, wr_arm, rd_arm3;
  assign rd_arm1 = (n_in_flight_i < 2'd2) && axil_arvalid_i && !axil_prev_rd_i;
  assign wr_arm  = (n_in_flight_i < 2'd2) && !rd_arm1 && axil_awvalid_i && axil_wvalid_i;
  assign rd_arm3 = (n_in_flight_i < 2'd2) && !rd_arm1 && !(axil_awvalid_i && axil_wvalid_i)
                   && axil_arvalid_i;

  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_kpv_ext_acked, !(dec_is_ext_i && !ext_wr_ack_i && !ext_rd_ack_i))
    `OCAH_FV_ASSERT_I(ast_kpv_extpend_zero, !warm_seen_i || !ext_pend_i)
    `OCAH_FV_ASSERT_I(ast_kpv_stall_rd_zero, !warm_seen_i || !stall_rd_i)
    `OCAH_FV_ASSERT_I(ast_kpv_stall_wr_zero, !warm_seen_i || !stall_wr_i)

    `OCAH_FV_ASSERT_I(tw_kpv_warm_seen, !warm_seen_i)
    `OCAH_FV_ASSERT_I(tw_kpv_ext_req, !(warm_seen_i && dec_is_ext_i))
    `OCAH_FV_ASSERT_I(tw_kpv_ext_rdack, !(warm_seen_i && ext_rd_ack_i))
    `OCAH_FV_ASSERT_I(tw_kpv_ext_wrack, !(warm_seen_i && ext_wr_ack_i))
    `OCAH_FV_ASSERT_I(tw_kpv_rd_arm1, !(warm_seen_i && rd_arm1))
    `OCAH_FV_ASSERT_I(tw_kpv_wr_arm, !(warm_seen_i && wr_arm))
    `OCAH_FV_ASSERT_I(tw_kpv_rd_arm3, !(warm_seen_i && rd_arm3))

    `OCAH_FV_ASSERT_I(ast_kpv_fifo_shape, !kpv_seen_i ||
                      ((!fifo0_wr_viol_i || fifo0_is_wr_i) &&
                       (!fifo0_rd_viol_i || !fifo0_is_wr_i) &&
                       (!fifo1_wr_viol_i || fifo1_is_wr_i) && (!fifo1_rd_viol_i || !fifo1_is_wr_i)))
    `OCAH_FV_ASSERT_I(ast_kpv_cond28, !kpv_seen_i || !(!ovr_is_wr_i && ovr_wr_viol_i))
    `OCAH_FV_ASSERT_I(ast_kpv_cond30, !kpv_seen_i || !(ovr_is_wr_i && ovr_rd_viol_i))

    `OCAH_FV_ASSERT_I(tw_kpv_fifo_rst_seen, !kpv_seen_i)
    `OCAH_FV_ASSERT_I(tw_kpv_fifo_push, !(kpv_seen_i && fifo_push_i))
    `OCAH_FV_ASSERT_I(tw_kpv_fifo_nonempty, !(kpv_seen_i && (fifo_wptr_i != fifo_rptr_i)))
    `OCAH_FV_ASSERT_I(tw_kpv_fifo1_viol, !(kpv_seen_i && (fifo1_wr_viol_i || fifo1_rd_viol_i)))
    `OCAH_FV_ASSERT_I(tw_kpv_ovr_is_wr, !(kpv_seen_i && ovr_is_wr_i))
    `OCAH_FV_ASSERT_I(tw_kpv_ovr_wr_viol, !(kpv_seen_i && ovr_wr_viol_i))
    `OCAH_FV_ASSERT_I(tw_kpv_ovr_rd_viol, !(kpv_seen_i && ovr_rd_viol_i))
  end
  // verilog_format: on
`endif

endmodule : sep_km_kpv_props
