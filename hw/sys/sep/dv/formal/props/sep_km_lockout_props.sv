// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// ROM lockout of the Key Manager CPU against SRAM_EXEC_MODE.enable (sep_km_lockout.sby, top
// sep_km_lockout_sby_top). rom_lockout_q sets only on a committed fetch with sram_exec_mode_i 1
// and clears only on the warm reset (hw/ip/key_manager/rtl/picorv32_wrapper.sv:382-407);
// rom_access_violation_o is 1 only with rom_lockout_q (:412). SRAM_EXEC_MODE.enable is woset and
// cleared only by WARM_RST_N (hw/ip/key_manager/regs/km_csr.rdl:735-747;
// hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:2679-2701), which km_csr drives from the same warm
// reset (hw/ip/key_manager/rtl/km_csr.sv:923; key_manager.sv:294, 463).
// Immediate asserts, checked in every cycle after the first edge with both KM resets low (seen_i).
//   ast_km_lockout_needs_exec_mode  rom_lockout_q 1 implies SRAM_EXEC_MODE.enable 1.
//   ast_km_rav_needs_exec_mode      rom_access_violation_o 1 implies SRAM_EXEC_MODE.enable 1 in
//                                   the same cycle. Backs the ignore_bins
//                                   en0_rom_access_violation of cp_ex_mode_x_target, whose cell
//                                   takes its outcome only while enable holds its one value.
// Each tw_ twin states that one term of the ast_ labels never moves and must fail.
//   tw_km_lockout_engage            rom_lockout_q rises.
//   tw_km_rav_raised                rom_access_violation_o is 1.
//   tw_km_exec_mode_set             SRAM_EXEC_MODE.enable is 1.
//   tw_km_exec_mode_drop            SRAM_EXEC_MODE.enable falls from 1 to 0.

module sep_km_lockout_props (
  input logic clk_i,
  input logic seen_i,
  input logic exec_mode_i,
  input logic lockout_i,
  input logic rav_i
);

  // mode_q and seen_q hold exec_mode_i and seen_i of the cycle before.
  logic [0:0] mode_q = '0;
  logic [0:0] seen_q = '0;
  always @(posedge clk_i) begin
    mode_q[0] <= exec_mode_i;
    seen_q[0] <= seen_i;
  end

  always_comb begin
    ast_km_lockout_needs_exec_mode : assert (!seen_i || !lockout_i || exec_mode_i);
    ast_km_rav_needs_exec_mode : assert (!seen_i || !rav_i || exec_mode_i);

    tw_km_lockout_engage : assert (!seen_i || !lockout_i);
    tw_km_rav_raised : assert (!seen_i || !rav_i);
    tw_km_exec_mode_set : assert (!seen_i || !exec_mode_i);
    tw_km_exec_mode_drop : assert (!seen_q[0] || !(mode_q[0] && !exec_mode_i));
  end

endmodule : sep_km_lockout_props
