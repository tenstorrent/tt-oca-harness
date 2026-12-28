// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_km_lockout.sby: the Key Manager CPU, its crossbar and km_csr, wired as
// hw/ip/key_manager/rtl/key_manager.sv wires them, so SRAM_EXEC_MODE.enable reaches the ROM
// lockout of the CPU wrapper through the real km_csr.
//   u_reset_conditioner  km_reset_conditioner, key_manager.sv:259-270 (MIN_RESET_CYCLES 10), with
//                        soft_rst_ni from km_csr soft_rst_o.
//   u_cpu                picorv32_wrapper, key_manager.sv:287-327, with LATCHED_MEM_RDATA 1 (the
//                        SEP value, hw/sys/sep/rtl/sep_crypto.sv:28, 977). Scrambler, SRAM lock
//                        bits, SRAM_EXEC_MODE, IRQ and IRQ entry address come from km_csr; the ROM
//                        and SRAM macro responses, the mailbox IRQ and the ML-KEM IRQ are free.
//   u_xbar               km_axi_lite_xbar, key_manager.sv:359-392. Its only slave port is the CPU
//                        master (key_manager.sv:330-331), so the CPU is the only writer of km_csr.
//   u_kmcsr              km_csr, key_manager.sv:457-514, on xbar port kmcsr.
// Every other xbar master port takes its whole response from slv_resp_i, a free input with no
// protocol rule on it. cold_rst_ni, warm_rst_ni, scan_rst_ni and test_en_i are free in every
// cycle. No assumption. rst_seen is set at the first clock edge that samples both conditioned
// resets low; the claims are checked from then on.
// Read without FORMAL: vendor/tenstorrent/tt-picorv32/upstream/picorv32.sv holds a FORMAL block
// that the slang front end rejects, so the property module is plain SystemVerilog.

module sep_km_lockout_sby_top (
  input  logic                             clk_i,
  input  logic                             cold_rst_ni,
  input  logic                             warm_rst_ni,
  input  logic                             scan_rst_ni,
  input  logic                             test_en_i,
  input  km_intf_pkg::km_rom_mem_rsp_t     rom_mem_rsp_i,
  input  km_intf_pkg::km_sram_mem_rsp_t    sram_mem_rsp_i,
  input  logic                             mbox_irq_i,
  input  logic                             abr_sharedkey_irq_i,
  input  km_intf_pkg::km_axil_resp_t [8:0] slv_resp_i,
  input  logic                             wipe_pulse_i,
  input  logic                             drbg_err_i,
  input  km_intf_pkg::km_otp_data_t        otp_data_i
);

  import km_intf_pkg::km_axil_req_t;
  import km_intf_pkg::km_axil_resp_t;

  //=========================================================================
  // Resets
  //=========================================================================
  logic rst_cold_aasd_n, rst_warm_sync_n, soft_rst_n;

  km_reset_conditioner #(
    .MIN_RESET_CYCLES(10)
  ) u_reset_conditioner (
    .clk_i           (clk_i),
    .cold_rst_ni     (cold_rst_ni),
    .soft_rst_ni     (soft_rst_n),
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
  logic exec_violation, rom_access_violation;
  logic cpu_axi_slverr, cpu_axi_decerr;
  logic [31:0] scrambler_key, sram_lock_bits, irq_entry_addr;
  logic scrambler_enable, sram_exec_mode, km_irq;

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
    .scrambler_key_i                   (scrambler_key),
    .scrambler_en_i                    (scrambler_enable),
    .sram_lock_bits_i                  (sram_lock_bits),
    .sram_write_lock_violation_region_o(sram_write_lock_violation_region),
    .sram_exec_mode_i                  (sram_exec_mode),
    .exec_violation_o                  (exec_violation),
    .rom_access_violation_o            (rom_access_violation),
    .axi_mst_req_o                     (cpu_axil_req),
    .axi_mst_resp_i                    (cpu_axil_resp),
    .irq_i                             (km_irq),
    .mbox_irq_i                        (mbox_irq_i),
    .abr_sharedkey_irq_i               (abr_sharedkey_irq_i),
    .irq_entry_addr_i                  (irq_entry_addr),
    .trap_o                            (),
    .axi_slverr_o                      (cpu_axi_slverr),
    .axi_decerr_o                      (cpu_axi_decerr)
  );

  //=========================================================================
  // Crossbar
  //=========================================================================
  km_axil_req_t  kmcsr_req;
  km_axil_resp_t kmcsr_resp;

  km_axi_lite_xbar #(
    .axil_req_t (km_axil_req_t),
    .axil_resp_t(km_axil_resp_t)
  ) u_xbar (
    .clk_i       (clk_i),
    .rst_ni      (rst_warm_sync_n),
    .slv_req_i   (cpu_axil_req),
    .slv_resp_o  (cpu_axil_resp),
    .kpv_req_o   (),
    .kpv_resp_i  (slv_resp_i[0]),
    .kmcsr_req_o (kmcsr_req),
    .kmcsr_resp_i(kmcsr_resp),
    .drbg_req_o  (),
    .drbg_resp_i (slv_resp_i[1]),
    .mbox_req_o  (),
    .mbox_resp_i (slv_resp_i[2]),
    .otbn_req_o  (),
    .otbn_resp_i (slv_resp_i[3]),
    .aes_req_o   (),
    .aes_resp_i  (slv_resp_i[4]),
    .kmac_req_o  (),
    .kmac_resp_i (slv_resp_i[5]),
    .hmac_req_o  (),
    .hmac_resp_i (slv_resp_i[6]),
    .abr_req_o   (),
    .abr_resp_i  (slv_resp_i[7]),
    .otp_req_o   (),
    .otp_resp_i  (slv_resp_i[8])
  );

  //=========================================================================
  // KMCSR
  //=========================================================================
  km_csr #(
    .axil_req_t (km_axil_req_t),
    .axil_resp_t(km_axil_resp_t)
  ) u_kmcsr (
    .clk_i                             (clk_i),
    .cold_rst_ni                       (rst_cold_aasd_n),
    .warm_rst_ni                       (rst_warm_sync_n),
    .axil_req_i                        (kmcsr_req),
    .axil_resp_o                       (kmcsr_resp),
    .rom_parity_err_i                  (cpu_rom_parity_err),
    .sram_parity_err_i                 (cpu_sram_parity_err),
    .rom_write_err_i                   (cpu_rom_write_err),
    .axi_slverr_i                      (cpu_axi_slverr),
    .axi_decerr_i                      (cpu_axi_decerr),
    .drbg_err_i                        (drbg_err_i),
    .wipe_state_i                      (wipe_pulse_i),
    .scrambler_key_o                   (scrambler_key),
    .scrambler_enable_o                (scrambler_enable),
    .scrambler_lock_o                  (),
    .sram_lock_bits_o                  (sram_lock_bits),
    .sram_write_lock_violation_region_i(sram_write_lock_violation_region),
    .sram_exec_mode_o                  (sram_exec_mode),
    .exec_violation_i                  (exec_violation),
    .rom_access_violation_i            (rom_access_violation),
    .km_irq_o                          (km_irq),
    .irq_entry_addr_o                  (irq_entry_addr),
    .soft_rst_o                        (soft_rst_n),
    .recoverable_err_o                 (),
    .vuart_tx_data_o                   (),
    .vuart_tx_valid_o                  (),
    .vuart_rx_data_i                   (8'h00),
    .vuart_rx_valid_i                  (1'b0),
    .tb_result_o                       (),
    .tb_signature_o                    (),
    .tb_errcode_o                      (),
    .tb_subtest_o                      (),
    .tb_cmd_o                          (),
    .tb_cmd_arg_o                      (),
    .tb_cmd_next_i                     (32'h0),
    .tb_cmd_status_i                   (32'h0),
    .tb_cmd_result_i                   (32'h0),
    .otp_data_i                        (otp_data_i)
  );

  //=========================================================================
  // Claims
  //=========================================================================
  sep_km_lockout_props u_props (
    .clk_i      (clk_i),
    .seen_i     (rst_seen),
    .exec_mode_i(sram_exec_mode),
    .lockout_i  (u_cpu.rom_lockout_q),
    .rav_i      (rom_access_violation)
  );

endmodule : sep_km_lockout_sby_top
