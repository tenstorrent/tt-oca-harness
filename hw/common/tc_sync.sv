// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Copyright 2018 ETH Zurich and University of Bologna.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 0.51 (the "License"); you may not use this file except in
// compliance with the License. You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-0.51. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.

// Antonio Pullini <pullinia@iis.ee.ethz.ch>

// Synchronize serial_i into clk_i through a 2-, 3- or 4-flop chain of prim synchronizer cells.
//
// This is the tech_cells_generic tc_sync interface that the common_cells CDC cells instantiate.
// rst_ni clears the chain asynchronously, or sets it when ResetValue is 1. With Stages 3 or 4
// the set chain is built from the prim *_s cells.
module tc_sync #(
  parameter int unsigned Stages     = 3,    // Chain length: 2, 3 or 4 flops.
  parameter bit          ResetValue = 1'b0  // Value serial_o takes while rst_ni is low.
) (
  input  logic clk_i,     // Destination clock.
  input  logic rst_ni,    // Asynchronous active-low reset.
  input  logic serial_i,  // Asynchronous input.
  output logic serial_o   // serial_i synchronized to clk_i.
);

  if ((Stages == 2) && !ResetValue) begin : gen_tt_sync2_async_clr
    prim_flop_2sync #(
      .Width(1)
    ) u_prim_sync2r (
      .clk_i (clk_i),
      .rst_ni(rst_ni),
      .d_i   (serial_i),
      .q_o   (serial_o)
    );
  end else if (Stages == 2) begin : gen_tt_sync2_async_set
    prim_flop_2sync #(
      .Width     (1),
      .ResetValue(1'b1)
    ) u_prim_sync2s (
      .clk_i (clk_i),
      .rst_ni(rst_ni),
      .d_i   (serial_i),
      .q_o   (serial_o)
    );
  end else if ((Stages == 3) && !ResetValue) begin : gen_tt_sync3_async_clr
    prim_sync3r #(
      .WIDTH(1)
    ) u_prim_sync3r (
      .clk_i (clk_i),
      .d_i   (serial_i),
      .rst_ni(rst_ni),
      .q_o   (serial_o)
    );
  end else if (Stages == 3) begin : gen_tt_sync3_async_set
    prim_flop_3sync_s u_sync3s (
      .clk_i (clk_i),
      .d_i   (serial_i),
      .set_ni(rst_ni),
      .q_o   (serial_o)
    );
  end else if ((Stages == 4) && !ResetValue) begin : gen_tt_sync4_async_clr
    prim_sync4r #(
      .WIDTH(1)
    ) u_prim_sync4r (
      .clk_i (clk_i),
      .d_i   (serial_i),
      .rst_ni(rst_ni),
      .q_o   (serial_o)
    );
  end else if (Stages == 4) begin : gen_tt_sync4_async_set
    prim_flop_4sync_s u_sync4s (
      .clk_i (clk_i),
      .d_i   (serial_i),
      .set_ni(rst_ni),
      .q_o   (serial_o)
    );
  end else begin : gen_unsupported_stages
    $error("tc_sync supports Stages 2 to 4, got %0d", Stages);
  end

endmodule
