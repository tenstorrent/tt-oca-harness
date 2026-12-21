// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_km_cpu.sby: the Key Manager CPU access path, wired as
// hw/ip/key_manager/rtl/key_manager.sv wires it, with no KM peripheral as real RTL.
//   u_reset_conditioner  km_reset_conditioner, key_manager.sv:259-270 (MIN_RESET_CYCLES 10).
//                        soft_rst_ni is the free input soft_rst_ni (KMCSR drives it in the DUT).
//   u_cpu                picorv32_wrapper, key_manager.sv:287-327, with LATCHED_MEM_RDATA 1 (the
//                        SEP value): the real PicoRV32 core, its ROM and SRAM interfaces and
//                        picorv32_axi_adapter. The ROM and SRAM macro responses, the IRQ inputs and
//                        the KMCSR-driven control inputs are free.
//   u_xbar               km_axi_lite_xbar, key_manager.sv:359-391. Its only slave port is the
//                        CPU master (key_manager.sv:330-331; km_axi_lite_xbar.sv:94).
// Every xbar master port takes its whole response (readies, valids and payload) from slv_resp_i,
// a free input with no protocol rule on it.
// core_irq_i is not read here. The .sby connects it to the core irq input
// (u_cpu.u_picorv32.irq) after flatten and removes the wrapper's drive of that net, so all 32
// core irq bits are free in every cycle.
// cold_rst_ni, warm_rst_ni, soft_rst_ni, scan_rst_ni and test_en_i are free in every cycle.
// No assumption. rst_seen is set at the first clock edge that samples both conditioned resets
// low: after that edge every flop of the path has its reset value, whether its reset is the
// asynchronous cold reset or the synchronous warm reset. Each claim is checked from then on;
// before it the flops that the RTL does not reset hold free initial values.
// Read without FORMAL: vendor/tenstorrent/tt-picorv32/upstream/picorv32.sv holds a FORMAL block
// that the slang front end rejects, so the property module is plain SystemVerilog.

module sep_km_cpu_port_sby_top (
  input  logic                           clk_i,
  input  logic                           cold_rst_ni,
  input  logic                           warm_rst_ni,
  input  logic                           soft_rst_ni,
  input  logic                           scan_rst_ni,
  input  logic                           test_en_i,
  input  km_intf_pkg::km_rom_mem_rsp_t   rom_mem_rsp_i,
  input  km_intf_pkg::km_sram_mem_rsp_t  sram_mem_rsp_i,
  input  logic [31:0]                    scrambler_key_i,
  input  logic                           scrambler_en_i,
  input  logic [31:0]                    sram_lock_bits_i,
  input  logic                           sram_exec_mode_i,
  input  logic                           km_irq_i,
  input  logic                           mbox_irq_i,
  input  logic                           abr_sharedkey_irq_i,
  input  logic [31:0]                    irq_entry_addr_i,
  input  logic [31:0]                    core_irq_i,
  input  km_intf_pkg::km_axil_resp_t [9:0] slv_resp_i
);

  import km_intf_pkg::km_axil_req_t;
  import km_intf_pkg::km_axil_resp_t;

  //=========================================================================
  // Resets
  //=========================================================================
  logic rst_cold_aasd_n, rst_warm_sync_n;

  km_reset_conditioner #(
    .MIN_RESET_CYCLES(10)
  ) u_reset_conditioner (
    .clk_i           (clk_i),
    .cold_rst_ni     (cold_rst_ni),
    .soft_rst_ni     (soft_rst_ni),
    .warm_rst_ni     (warm_rst_ni),
    .scan_rst_ni     (scan_rst_ni),
    .scanmode_i      (prim_mubi_pkg::mubi4_bool_to_mubi(test_en_i)),
    .rst_cold_aasd_no(rst_cold_aasd_n),
    .rst_warm_sync_no(rst_warm_sync_n)
  );

  logic rst_seen = 1'b0;
  always @(posedge clk_i) if (!rst_cold_aasd_n && !rst_warm_sync_n) rst_seen <= 1'b1;

  //=========================================================================
  // CPU
  //=========================================================================
  km_axil_req_t  cpu_axil_req;
  km_axil_resp_t cpu_axil_resp;
  logic cpu_rom_parity_err, cpu_rom_write_err, cpu_sram_parity_err;
  logic [31:0] sram_write_lock_violation_region;
  logic exec_violation, rom_access_violation, cpu_trap;
  logic cpu_axi_slverr, cpu_axi_decerr;

  picorv32_wrapper #(
    .axil_req_t       (km_axil_req_t),
    .axil_resp_t      (km_axil_resp_t),
    .LATCHED_MEM_RDATA(1'b1)
  ) u_cpu (
    .clk_i                             (clk_i),
    .rst_ni                            (rst_cold_aasd_n),
    .rst_sync_ni                       (rst_warm_sync_n),
    .rom_mem_req_o                     (),
    .rom_mem_rsp_i                     (rom_mem_rsp_i),
    .rom_parity_err_o                  (cpu_rom_parity_err),
    .rom_write_err_o                   (cpu_rom_write_err),
    .sram_mem_req_o                    (),
    .sram_mem_rsp_i                    (sram_mem_rsp_i),
    .sram_parity_err_o                 (cpu_sram_parity_err),
    .scrambler_key_i                   (scrambler_key_i),
    .scrambler_en_i                    (scrambler_en_i),
    .sram_lock_bits_i                  (sram_lock_bits_i),
    .sram_write_lock_violation_region_o(sram_write_lock_violation_region),
    .sram_exec_mode_i                  (sram_exec_mode_i),
    .exec_violation_o                  (exec_violation),
    .rom_access_violation_o            (rom_access_violation),
    .axi_mst_req_o                     (cpu_axil_req),
    .axi_mst_resp_i                    (cpu_axil_resp),
    .irq_i                             (km_irq_i),
    .mbox_irq_i                        (mbox_irq_i),
    .abr_sharedkey_irq_i               (abr_sharedkey_irq_i),
    .irq_entry_addr_i                  (irq_entry_addr_i),
    .trap_o                            (cpu_trap),
    .axi_slverr_o                      (cpu_axi_slverr),
    .axi_decerr_o                      (cpu_axi_decerr)
  );

  //=========================================================================
  // Crossbar
  //=========================================================================
  km_axil_req_t kpv_req, kmcsr_req, drbg_req, mbox_req;
  km_axil_req_t otbn_req, aes_req, kmac_req, hmac_req, otp_req, abr_req;

  km_axi_lite_xbar #(
    .axil_req_t (km_axil_req_t),
    .axil_resp_t(km_axil_resp_t)
  ) u_xbar (
    .clk_i       (clk_i),
    .rst_ni      (rst_warm_sync_n),
    .slv_req_i   (cpu_axil_req),
    .slv_resp_o  (cpu_axil_resp),
    .kpv_req_o   (kpv_req),
    .kpv_resp_i  (slv_resp_i[0]),
    .kmcsr_req_o (kmcsr_req),
    .kmcsr_resp_i(slv_resp_i[1]),
    .drbg_req_o  (drbg_req),
    .drbg_resp_i (slv_resp_i[2]),
    .mbox_req_o  (mbox_req),
    .mbox_resp_i (slv_resp_i[3]),
    .otbn_req_o  (otbn_req),
    .otbn_resp_i (slv_resp_i[4]),
    .aes_req_o   (aes_req),
    .aes_resp_i  (slv_resp_i[5]),
    .kmac_req_o  (kmac_req),
    .kmac_resp_i (slv_resp_i[6]),
    .hmac_req_o  (hmac_req),
    .hmac_resp_i (slv_resp_i[7]),
    .abr_req_o   (abr_req),
    .abr_resp_i  (slv_resp_i[9]),
    .otp_req_o   (otp_req),
    .otp_resp_i  (slv_resp_i[8])
  );

  //=========================================================================
  // CPU-side claims
  //=========================================================================
  sep_km_cpu_props u_cpu_props (
    .clk_i          (clk_i),
    .seen_i         (rst_seen),
    .mem_valid_i    (u_cpu.mem_valid),
    .is_periph_i    (u_cpu.is_periph_addr),
    .adapter_ready_i(u_cpu.axi_adapter_mem_ready),
    .b_valid_i      (cpu_axil_resp.b_valid),
    .b_ready_i      (cpu_axil_req.b_ready),
    .r_valid_i      (cpu_axil_resp.r_valid),
    .r_ready_i      (cpu_axil_req.r_ready),
    .core_irq_i     (u_cpu.u_picorv32.irq[2:1]),
    .irq_pending_i  (u_cpu.u_picorv32.irq_pending[2:1]),
    .irq_mask_i     (u_cpu.u_picorv32.irq_mask[2:1])
  );

endmodule : sep_km_cpu_port_sby_top
