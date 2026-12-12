/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/*
 * SEP firmware register umbrella.
 *
 * Hand-maintained collection of #includes (NOT generated). It pulls in the SEP
 * address header and the per-block register headers so firmware can include a
 * single header. Each include resolves from a generated location on the build's
 * search path:
 *   - sep_addr.h, the local sub-block headers: hw/sys/sep/regs/gen/c[/blocks]
 *   - hw/ip block headers: each hw/ip/<block>/regs/gen/c
 * Add a line here when a sub-block is added to sep.rdl.
 */
#ifndef SEP_H
#define SEP_H

#include "sep_addr.h"
#include "otbn.h"
#include "hmac.h"
#include "aes.h"
#include "kmac.h"
#include "csrng.h"
#include "edn.h"
#include "entropy_source.h"
#include "secure_dma.h"
#include "aon_timer.h"
#include "sep_efuse_map.h"
#include "efuse_interface_ctrl.h"
#include "efuse_mmr.h"
#include "sep_lifecycle_ctrl.h"
#include "km_mailbox_sep.h"
#include "output_remap.h"
#include "alias_remap.h"
#include "filter_ctrl.h"
#include "axil_mailbox_sep_wrap.h"
#include "sep_cpu_ctrl.h"
#include "sep_reset_ctrl.h"
#include "spi_controller.h"
#include "sep_external.h"
#include "sep_scratch.h"
#include "el2_pic.h"

/*
 * Whole-register reset values.
 *
 * The generated headers carry a per-field <BLOCK>__<REG>__<FIELD>_reset but no
 * aggregate for the register, so the firmware sites that seed a register from
 * its reset state compose one here out of those generated constants. Add an
 * entry only when firmware needs it; each is an OR over every field of the
 * register, so it stays correct as the RDL changes.
 */
#define OCAH_SEP_FIELD_RESET(reg, field) \
    ((uint32_t)(reg##__##field##_reset) << (reg##__##field##_bp))

#define SPI_CONTROLLER__CONTROL_reset \
    (OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONTROL, RX_WATERMARK) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONTROL, TX_WATERMARK) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONTROL, OUTPUT_EN) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONTROL, SW_RST) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONTROL, SPIEN))

#define SPI_CONTROLLER__CONFIGOPTS_reset \
    (OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONFIGOPTS, CLKDIV) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONFIGOPTS, CSNIDLE) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONFIGOPTS, CSNTRAIL) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONFIGOPTS, CSNLEAD) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONFIGOPTS, FULLCYC) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONFIGOPTS, CPHA) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__CONFIGOPTS, CPOL))

#define SPI_CONTROLLER__ERROR_ENABLE_reset \
    (OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__ERROR_ENABLE, CMDBUSY) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__ERROR_ENABLE, OVERFLOW) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__ERROR_ENABLE, UNDERFLOW) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__ERROR_ENABLE, CMDINVAL) | \
     OCAH_SEP_FIELD_RESET(SPI_CONTROLLER__ERROR_ENABLE, CSIDINVAL))

#define SECURE_DMA__HANDSHAKE_INTR_ENABLE_reset \
    (OCAH_SEP_FIELD_RESET(SECURE_DMA__HANDSHAKE_INTR_ENABLE, MASK))

/* HMAC_EN and SHA_EN reset to 0 and the generator emits no _reset for them. */
#define HMAC__CFG_reset \
    (OCAH_SEP_FIELD_RESET(HMAC__CFG, ENDIAN_SWAP) | OCAH_SEP_FIELD_RESET(HMAC__CFG, DIGEST_SWAP) | \
     OCAH_SEP_FIELD_RESET(HMAC__CFG, KEY_SWAP) | OCAH_SEP_FIELD_RESET(HMAC__CFG, DIGEST_SIZE) | \
     OCAH_SEP_FIELD_RESET(HMAC__CFG, KEY_LENGTH))

#define FILTER_CTRL__FILTER_CONFIG_reset \
    (OCAH_SEP_FIELD_RESET(FILTER_CTRL__FILTER_CONFIG, READ_ALLOWED) | \
     OCAH_SEP_FIELD_RESET(FILTER_CTRL__FILTER_CONFIG, WRITE_ALLOWED) | \
     OCAH_SEP_FIELD_RESET(FILTER_CTRL__FILTER_CONFIG, ENTRY_ENABLED) | \
     OCAH_SEP_FIELD_RESET(FILTER_CTRL__FILTER_CONFIG, ALLOW_NS) | \
     OCAH_SEP_FIELD_RESET(FILTER_CTRL__FILTER_CONFIG, ALLOW_BURST) | \
     OCAH_SEP_FIELD_RESET(FILTER_CTRL__FILTER_CONFIG, DATA_BUS_WIDTH) | \
     OCAH_SEP_FIELD_RESET(FILTER_CTRL__FILTER_CONFIG, GROUP_ID) | \
     OCAH_SEP_FIELD_RESET(FILTER_CTRL__FILTER_CONFIG, SRC_ID) | \
     OCAH_SEP_FIELD_RESET(FILTER_CTRL__FILTER_CONFIG, LOCKED))

#define SEP_RESET_CTRL__SW_RESET_N_reset \
    (OCAH_SEP_FIELD_RESET(SEP_RESET_CTRL__SW_RESET_N, KM_SW_RST_N) | \
     OCAH_SEP_FIELD_RESET(SEP_RESET_CTRL__SW_RESET_N, OTBN_SW_RST_N) | \
     OCAH_SEP_FIELD_RESET(SEP_RESET_CTRL__SW_RESET_N, AES_SW_RST_N) | \
     OCAH_SEP_FIELD_RESET(SEP_RESET_CTRL__SW_RESET_N, HMAC_SW_RST_N) | \
     OCAH_SEP_FIELD_RESET(SEP_RESET_CTRL__SW_RESET_N, KMAC_SW_RST_N) | \
     OCAH_SEP_FIELD_RESET(SEP_RESET_CTRL__SW_RESET_N, TRNG_SW_RST_N) | \
     OCAH_SEP_FIELD_RESET(SEP_RESET_CTRL__SW_RESET_N, ABR_SW_RST_N))

#define SEP_CPU_CTRL__SEP_NMI_VEC_reset \
    (OCAH_SEP_FIELD_RESET(SEP_CPU_CTRL__SEP_NMI_VEC_NMI_VEC_A3690E40, RSVD) | \
     OCAH_SEP_FIELD_RESET(SEP_CPU_CTRL__SEP_NMI_VEC_NMI_VEC_A3690E40, NMI_VEC))

#define SEP_CPU_CTRL__CLOCK_GATE_CTRL_reset \
    (OCAH_SEP_FIELD_RESET(SEP_CPU_CTRL__CLOCK_GATE_CTRL, PKA_CG_ENABLE))

#define SEP_CPU_CTRL__SEP_LOCAL_BASE_ADDR_reset \
    (OCAH_SEP_FIELD_RESET(SEP_CPU_CTRL__SEP_LOCAL_BASE_ADDR, ADDR))

#define SEP_CPU_CTRL__SEP_REGION_SIZE_reset \
    (OCAH_SEP_FIELD_RESET(SEP_CPU_CTRL__SEP_REGION_SIZE, SIZE))

#define SEP_CPU_CTRL__SMU_GLOBAL_BASE_ADDR_reset \
    (OCAH_SEP_FIELD_RESET(SEP_CPU_CTRL__SMU_GLOBAL_BASE_ADDR, ADDR))

#define SEP_CPU_CTRL__SMU_REGION_SIZE_reset \
    (OCAH_SEP_FIELD_RESET(SEP_CPU_CTRL__SMU_REGION_SIZE, SIZE))

#define FILTER_CTRL__START_ADDR_reset (OCAH_SEP_FIELD_RESET(FILTER_CTRL__START_ADDR, START_ADDR))

#define FILTER_CTRL__END_ADDR_reset (OCAH_SEP_FIELD_RESET(FILTER_CTRL__END_ADDR, END_ADDR))

#endif /* SEP_H */
