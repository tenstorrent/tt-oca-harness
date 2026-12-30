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
// Abort and busy claims. The FSM always_comb (secure_dma.sv:646-1144) drives clear_go, chunk_done
// and ctrl_state_d, and the register update block from :1262 reads them. cfg_abort_en sets
// clear_go and ctrl_state_d = DmaIdle ahead of the state case (:711-713), and chunk_done is 0 by
// default (:681) and set only inside the case arms (:1087, 1113). STATUS.busy is read-only to
// software (vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/dma.hjson:612-615); the FSM sets it
// when it leaves DmaIdle and clears it only with clear_go or abort (:1324-1328), and every
// clear_go goes with ctrl_state_d = DmaIdle (:713, 1077-1078, 1086-1088, 1112-1114, 1125-1126,
// 1133-1134). The gated clock runs while ctrl_state_q is not DmaIdle (:168-172), so the state and
// busy move on the same edge.
//   ast_dma_abort_clears_go      cfg_abort_en 1 with clear_go 0 never occurs (:1270 row
//                                "clear_go || cfg_abort_en" [0 1]; :1324 row [0 0 1]).
//   ast_dma_abort_no_chunk       cfg_abort_en 1 with chunk_done 1 never occurs (:1352 row
//                                "!cfg_abort_en && chunk_done" [0 1]).
//   ast_dma_busy_when_active     ctrl_state_q other than DmaIdle with STATUS.busy 0 never occurs
//                                (:1331 row [0 1 1]).
//   tw_dma_abort_seen            cfg_abort_en is 1 at some step.
//   tw_dma_chunk_done_seen       chunk_done is 1 at some step.
//   tw_dma_busy_set              STATUS.busy is 1 at some step.
//   tw_dma_busy_cleared          STATUS.busy falls from 1 to 0 at some step.
//
// Enabled memory range. With exactly one side in the internal address space, the engine leaves
// DmaAddrSetup for a request only when the whole buffer on that side is inside the range that the
// start took, both ends inclusive (hw/sys/sep/doc/dma.adoc, Configuration Taken at Each Start). The
// buffer is computed here in 64 bits from the registers and the engine address; the internal port
// takes the low 32 address bits.
//   ast_dma_start_in_range       no such request with a byte of the buffer outside the range.
//   tw_dma_start_src, _dst       such a request occurs with the source, the destination internal.
//   tw_dma_start_below, _above, _past
//                                a buffer that starts below BASE, starts above LIMIT, or starts in
//                                the range and ends past LIMIT reaches the check.

`include "ocah_fv_macros.svh"

module sep_dma_fsm_props
  import secure_dma_pkg::*;
  import secure_dma_reg_pkg::*;
(
  input logic            clk_i,
  input logic            rst_ni,
  input dma_ctrl_state_e ctrl_state_q_i,
  input dma_ctrl_state_e ctrl_state_d_i,
  input logic            abort_en_i,
  input logic            clear_go_i,
  input logic            chunk_done_i,
  input logic            busy_i,
  input dma_reg2hw_t     reg2hw_i,
  input control_state_t  control_q_i,
  input logic [63:0]     src_addr_d_i,
  input logic [63:0]     dst_addr_d_i,
  input logic [31:0]     xfer_byte_q_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  logic src_int, mixed, go, below, above, past;
  logic [63:0] first, size;
  assign src_int = reg2hw_i.addr_space_id.src_asid.q == OtInternalAddr;
  assign mixed   = ctrl_state_q_i == DmaAddrSetup &&
                   src_int != (reg2hw_i.addr_space_id.dst_asid.q == OtInternalAddr);
  assign go      = ctrl_state_d_i == DmaSendRead || ctrl_state_d_i == DmaSendWrite;
  always_comb begin
    if (src_int ? reg2hw_i.src_config.wrap.q : reg2hw_i.dst_config.wrap.q) begin
      first = 64'(src_int ? reg2hw_i.src_addr_lo.q : reg2hw_i.dst_addr_lo.q);
      size  = 64'(reg2hw_i.chunk_data_size.q);
    end else begin
      first = 64'(src_int ? src_addr_d_i[31:0] : dst_addr_d_i[31:0]);
      size  = 64'(reg2hw_i.total_data_size.q) - 64'(xfer_byte_q_i);
    end
  end
  assign below = first < 64'(control_q_i.enabled_memory_range_base);
  assign above = first > 64'(control_q_i.enabled_memory_range_limit);
  assign past  = size != 0 && first + size - 1 > 64'(control_q_i.enabled_memory_range_limit);

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_dma_send_read_to_error_1032,
                  !(ctrl_state_q_i == DmaSendRead && ctrl_state_d_i == DmaError), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_read_to_send_write_1040,
                  !(ctrl_state_q_i == DmaSendRead && ctrl_state_d_i == DmaSendWrite),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_addr_setup_1090,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaAddrSetup),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_error_1059,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaError), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_sha_finalize_1075,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaShaFinalize),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_send_write_to_sha_wait_1070,
                  !(ctrl_state_q_i == DmaSendWrite && ctrl_state_d_i == DmaShaWait), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_clear_intr_src_to_error_774,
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

  `OCAH_FV_ASSERT(ast_dma_start_in_range, !(mixed && go && (below || above || past)), clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_start_src,   !(mixed && go && src_int),              clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_start_dst,   !(mixed && go && !src_int),             clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_start_below, !(mixed && below && !past),             clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_start_above, !(mixed && above),                      clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_start_past,  !(mixed && !below && !above && past),   clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_dma_fsm_props
