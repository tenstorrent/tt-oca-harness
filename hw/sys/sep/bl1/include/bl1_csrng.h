/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// The per-boot challenge, drawn from CSRNG's software application interface.

#pragma once

#include <stdint.h>

#include "bl1_result.h"

// Bound on each CSRNG poll, in register reads.
#ifndef BL1_CSRNG_POLL_LIMIT
#define BL1_CSRNG_POLL_LIMIT 100000u
#endif

// Requires the entropy chain the SEP ROM brought up (entropy source, CSRNG and EDN enabled)
// and CSRNG's REGWEN open. Instantiates an instance seeded from the entropy source, generates
// one 128-bit block and keeps 64 bits of it, then uninstantiates and disables the software
// interface again. Any failure returns SEP_BL1_ERR_ENTROPY with the challenge zeroed; there is
// no fallback source.
bl1_result_t bl1_csrng_challenge(uint32_t challenge[2]);

// The entropy source, CSRNG and EDN are enabled and CSRNG's REGWEN is open.
int bl1_entropy_chain_up(void);
