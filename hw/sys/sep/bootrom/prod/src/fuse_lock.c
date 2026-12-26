/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Fuse secrets locking ([S25] partial) and verification ([S26]).
//
// Locks read access to secret fuse fields via the SEP_EFUSE_MAP_LOCKS register.
// The LOCKS register is SET_ONLY: writing a 1 to a bit latches it permanently
// (until reset).  This prevents BL1 or later software from reading secret fuses.
//
// Fields locked: class_key, rma_sip_token_digest, rma_chiplet_token_digest,
// chiplet_uid, sip_uid, sys_uid. See the mask below for why the UIDs are here.

#include "fuse_lock.h"

#include "rom_mmio.h"
#include "sep.h"
#include "errors.h"
#include "harden.h"
#include "rom_virt_console.h"

void lock_fuse_secrets(void) {
    // Secure test mode refuses every LOCKS write with a bus error, which the core takes as an
    // NMI, so the ROM writes only when a lock bit is missing. Writing 1 sets a bit and 0 leaves
    // it unchanged, so the write carries the whole mask. Secure test mode does not lift the
    // read locks, so a part in that mode with a bit missing must stop: the faulting write
    // stops it. Skipping the write takes two reads that both show every bit set, so one misread
    // cannot leave a secret readable.
    uint32_t locks_lo = mmio_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_BASE_ADDR);
    uint32_t locks_lo2 =
        harden_u32(mmio_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_BASE_ADDR));
    if ((locks_lo & FUSE_SECRET_READ_LOCK_MASK) != FUSE_SECRET_READ_LOCK_MASK ||
        (locks_lo2 & FUSE_SECRET_READ_LOCK_MASK) != FUSE_SECRET_READ_LOCK_MASK) {
        mmio_write32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_BASE_ADDR,
                     FUSE_SECRET_READ_LOCK_MASK);
    }
}

bool check_fuse_secrets_locked(void) {
    uint32_t locks_lo = mmio_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_BASE_ADDR);
    bool locked = (locks_lo & FUSE_SECRET_READ_LOCK_MASK) == FUSE_SECRET_READ_LOCK_MASK;

    if (locked) {
        simputs("FUSE_SECRETS_LOCKED\n");
    } else {
        simputs("FUSE_SECRETS_NOT_LOCKED\n");
        simputshex32("LOCKS_LO=", locks_lo);
        simputshex32("EXPECTED=", FUSE_SECRET_READ_LOCK_MASK);
    }

    return locked;
}
