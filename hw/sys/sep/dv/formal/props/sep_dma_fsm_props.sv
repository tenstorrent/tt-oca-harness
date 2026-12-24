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
// Each arc ast_ label carries the urg line of its arc in secure_dma.sv and backs the FSM coverage
// exclusion that names it.
//
// Each tw_ twin asserts that a state or a reachable arc never happens and must fail: the
// from-state twins show the engine reaches each request state, the to-state twins show each
// target state is reachable by another path, and the wait-state twins show a bus response does
// reach the FSM in this model.
//
// Abort and busy claims. The FSM always_comb (secure_dma.sv:629-1115) drives clear_go, chunk_done
// and ctrl_state_d, and the register update block from :1233 reads them. cfg_abort_en sets
// clear_go and ctrl_state_d = DmaIdle ahead of the state case (:689-691), and chunk_done is 0 by
// default (:659) and set only inside the case arms (:1058, 1084). STATUS.busy is read-only to
// software (vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/dma.hjson:612-615); the FSM sets it
// when it leaves DmaIdle and clears it only with clear_go or abort (:1295-1299), and every
// clear_go goes with ctrl_state_d = DmaIdle (:691, 1048-1049, 1057-1059, 1083-1085, 1096-1097,
// 1104-1105). The gated clock runs while ctrl_state_q is not DmaIdle (:168-172), so the state and
// busy move on the same edge.
//   ast_dma_abort_clears_go      cfg_abort_en 1 with clear_go 0 never occurs (:1241 row
//                                "clear_go || cfg_abort_en" [0 1]; :1295 row [0 0 1]).
//   ast_dma_abort_no_chunk       cfg_abort_en 1 with chunk_done 1 never occurs (:1323 row
//                                "!cfg_abort_en && chunk_done" [0 1]).
//   ast_dma_busy_when_active     ctrl_state_q other than DmaIdle with STATUS.busy 0 never occurs
//                                (:1302 row [0 1 1]).
//   tw_dma_abort_seen            cfg_abort_en is 1 at some step.
//   tw_dma_chunk_done_seen       chunk_done is 1 at some step.
//   tw_dma_busy_set              STATUS.busy is 1 at some step.
//   tw_dma_busy_cleared          STATUS.busy falls from 1 to 0 at some step.

`include "ocah_fv_macros.svh"

module sep_dma_fsm_props
  import secure_dma_pkg::*;
(
  input logic            clk_i,
  input logic            rst_ni,
  input dma_ctrl_state_e ctrl_state_q_i,
  input dma_ctrl_state_e ctrl_state_d_i,
  input logic            abort_en_i,
  input logic            clear_go_i,
  input logic            chunk_done_i,
  input logic            busy_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_dma_send_read_to_error_1003,
                  !(ctrl_state_q_i == DmaSendRead && ctrl_state_d_i == DmaError), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_read_to_send_write_1011,
                  !(ctrl_state_q_i == DmaSendRead && ctrl_state_d_i == DmaSendWrite),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_addr_setup_1061,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaAddrSetup),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_error_1030,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaError), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_sha_finalize_1046,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaShaFinalize),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_sha_wait_1041,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaShaWait), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_clear_intr_src_to_error_752,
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

  `OCAH_FV_ASSERT(ast_dma_abort_clears_go, !abort_en_i || clear_go_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_abort_no_chunk, !(abort_en_i && chunk_done_i), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_busy_when_active, ctrl_state_q_i == DmaIdle || busy_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_abort_seen,      !abort_en_i,   clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_chunk_done_seen, !chunk_done_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_busy_set,        !busy_i,       clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_busy_cleared,    !(`OCAH_FV_FELL(busy_i)), clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_dma_fsm_props
