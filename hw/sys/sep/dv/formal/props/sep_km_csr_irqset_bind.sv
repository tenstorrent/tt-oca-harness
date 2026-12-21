// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_km_csr_irqset_props to sep_km_csr_irqset_sby_top
// (../fpv/sby/sep_km_csr_irqset_sby_top.sv).

bind sep_km_csr_irqset_sby_top sep_km_csr_irqset_props u_sep_km_csr_irqset_props (
  .clk_i       (clk_i),
  .seen_i      (rst_seen),
  .irq_set_wr_i(u_kmcsr.u_km_csr_reg.decoded_reg_strb.IRQ_SET &&
                u_kmcsr.u_km_csr_reg.decoded_req_is_wr),
  .irq_set_i   ({
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.rom_access_violation_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.exec_violation_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.otp_sigint_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.otp_change_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.wipe_state_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.drbg_err_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.axi_decerr_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.axi_slverr_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.sram_write_lock_err_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.rom_write_err_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.sram_parity_err_set.value,
    u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET.rom_parity_err_set.value
  }),
  .irq1_i      (u_cpu.u_picorv32.irq[1]),
  .irq_pend1_i (u_cpu.u_picorv32.irq_pending[1]),
  .irq_mask1_i (u_cpu.u_picorv32.irq_mask[1])
);
