// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// secure_dma control FSM inside sep_dma_wrap (vendor/lowRISC/opentitan/upstream/hw/ip/dma/rtl/
// secure_dma.sv): seven arcs that need a bus response in the clock in which the engine is in a
// request state (DmaSendRead, DmaSendWrite, DmaClearIntrSrc). As wired in sep_dma_wrap no port
// gives one: the system port input is tied to '0, the CTN port d_valid is tied to 0, and the host
// port goes through u_tlul_to_axi_lite_dma, which drives d_valid only in TL_D_RESP and leaves
// TL_D_RESP in the same clock because tlul_adapter_host ties d_ready high.
//
// An arc is the pair (ctrl_state_q, ctrl_state_d) sampled at a clk_i posedge. ctrl_state_q is
// clocked by the gated clock, whose posedges are a subset of the clk_i posedges, so a check at
// every clk_i posedge is at least as strong as a check at the edges where the arc can be taken.
// Each ast_ label carries the urg line of its arc in secure_dma.sv and backs the FSM coverage
// exclusion that names it.
//
// Each tw_ twin asserts that a state or a reachable arc never happens and must fail: the
// from-state twins show the engine reaches each request state, the to-state twins show each
// target state is reachable by another path, and the wait-state twins show a bus response does
// reach the FSM in this model.

`include "ocah_fv_macros.svh"

module sep_dma_fsm_props
  import secure_dma_pkg::*;
(
  input logic            clk_i,
  input logic            rst_ni,
  input dma_ctrl_state_e ctrl_state_q_i,
  input dma_ctrl_state_e ctrl_state_d_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_dma_send_read_to_error_1014,
                  !(ctrl_state_q_i == DmaSendRead && ctrl_state_d_i == DmaError), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_read_to_send_write_1022,
                  !(ctrl_state_q_i == DmaSendRead && ctrl_state_d_i == DmaSendWrite),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_addr_setup_1072,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaAddrSetup),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_error_1041,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaError), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_sha_finalize_1057,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaShaFinalize),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_sha_wait_1052,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaShaWait), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_clear_intr_src_to_error_763,
                  !(ctrl_state_q_i == DmaClearIntrSrc && ctrl_state_d_i == DmaError), clk_i, rst_ni)

  // From-states of the seven arcs.
  `OCAH_FV_ASSERT(tw_dma_send_read,      ctrl_state_q_i != DmaSendRead,     clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_send_write,     ctrl_state_q_i != DmaSendWrite,    clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_clear_intr_src, ctrl_state_q_i != DmaClearIntrSrc, clk_i, rst_ni)
  // To-states, each reachable by another path.
  `OCAH_FV_ASSERT(tw_dma_error,          ctrl_state_q_i != DmaError,        clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_addr_setup,     ctrl_state_q_i != DmaAddrSetup,    clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_sha_wait,       ctrl_state_q_i != DmaShaWait,      clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_sha_finalize,   ctrl_state_q_i != DmaShaFinalize,  clk_i, rst_ni)
  // Wait-state twins of the arcs: a bus response reaches the FSM.
  `OCAH_FV_ASSERT(tw_dma_wait_read_to_send_write,
                  !(ctrl_state_q_i == DmaWaitReadResponse && ctrl_state_d_i == DmaSendWrite),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_wait_read_to_error,
                  !(ctrl_state_q_i == DmaWaitReadResponse && ctrl_state_d_i == DmaError),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_wait_write_to_sha_wait,
                  !(ctrl_state_q_i == DmaWaitWriteResponse && ctrl_state_d_i == DmaShaWait),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_wait_intr_src_to_error,
                  !(ctrl_state_q_i == DmaWaitIntrSrcResponse && ctrl_state_d_i == DmaError),
                  clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_dma_fsm_props
