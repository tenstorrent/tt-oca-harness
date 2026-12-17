/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// The SMC's path to SEP mailbox 0, and the challenge exchanged over it. SEP BL1 uses the
// outbound port: it pushes the challenge there and pops the confirmation SMC BL1 pushes into
// the inbound port.

#pragma once

#include <stdint.h>

#include "bl1_result.h"

// Empties mailbox 0 in both directions.
void bl1_mbox_drain(void);

// Programs and locks inbound-filter entry 15 to admit the SMC to the mailbox inbound port. An
// entry already locked with exactly those settings is accepted.
// Returns BL1_OK or SEP_BL1_ERR_FILTER with *detail.
bl1_result_t bl1_open_smc_path(uint32_t *detail);

// Pushes the challenge message.
void bl1_mbox_send_challenge(uint64_t challenge);

// Waits up to SMU_BL1_CONFIRM_TIMEOUT_US for the three-word confirmation and checks it.
// Returns BL1_OK, SEP_BL1_ERR_CONFIRM_TIMEOUT or SEP_BL1_ERR_CONFIRM_BAD.
bl1_result_t bl1_mbox_await_confirmation(uint64_t challenge);
