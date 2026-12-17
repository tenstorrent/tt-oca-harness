// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Environment for the sep_entropy_fifo and drbg_axis_edn_adapter formal tops: the reset model
// only. One clock, so one step is one clk_i cycle. rst_ni is asserted in the first cycle and free
// afterwards. Every other input is free: for sep_entropy_fifo the full AXI4 request (any length,
// size, burst, ATOP, ID and valid order, no valid-stability rule), entropy_clear_i and the native
// EDN response. A free input is a superset of what any SEP initiator presents, so a proof here
// holds for the integrated instance.

`include "ocah_fv_macros.svh"

module sep_entropy_fifo_sby_env (
  input logic clk_i,
  input logic rst_ni
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)
`endif

endmodule : sep_entropy_fifo_sby_env

bind sep_entropy_fifo sep_entropy_fifo_sby_env u_sep_entropy_fifo_sby_env (
  .clk_i  (clk_i),
  .rst_ni (rst_ni)
);
