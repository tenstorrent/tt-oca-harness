# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Writes queued behind the write that sets FILTER_CONFIG.locked are refused.

DIRECTED. Runs on the CPU-LSU AXI master (s_axi), on outbound filter entries 0
and 1 and inbound filter entries 0 and 1, one leg per entry, every write on AXI
ID 1 with AWCACHE 0b0000 (Device), so AXI keeps the writes in issue order (Arm
IHI 0022E, Table A6-1). Each leg reads FILTER_CONFIG, START_ADDR and END_ADDR
whole, then issues a lock write, whose W is held 20 clocks after its AW,
together with two writes to the same entry; see ``seq_lib.sep_fabric_filter_lock_window_seq``.

  entry 0 (issue)  4-byte write of the FILTER_CONFIG high word with only
                   locked set; 4-byte write of the FILTER_CONFIG low word at
                   its reset value with group_id 8, which moves group_id;
                   2-byte write of 0x60d2 to START_ADDR bits [47:32].
  entry 1 (wide)   8-byte write of FILTER_CONFIG with locked set; 8-byte writes
                   of the complement of START_ADDR and of END_ADDR.

The expected entry is a register model built from the generated register-header
field metadata, loaded with the values read before the leg, with only the lock
write applied.

Checkers:
  CTRL-FILTER-LOCK-WINDOW-MOVES   on the model, each queued write would change
                                  the entry if it were taken.
  CTRL-FILTER-LOCK-WINDOW-QUEUED  on the s_axi pins, sampled in the read-only
                                  phase of each clock, the lock write's AW is
                                  the first AW handshake, and the AW of each
                                  queued write handshakes after it and before
                                  the lock write's W handshake. Every AW
                                  carries AWCACHE 0b0000.
  CHK-FILTER-LOCK-WINDOW          the lock write answers OKAY and both queued
                                  writes answer SLVERR
                                  (hw/ip/axi_filter/regs/filter_ctrl.rdl:79-84
                                  locked; hw/ip/axi_filter/doc/index.adoc:155-162).
  CHK-FILTER-LOCK-WINDOW-KEPT     FILTER_CONFIG, START_ADDR and END_ADDR read
                                  back whole equal the model.

INFO-FILTER-LOCK-WINDOW-TIMING logs the s_axi AW handshake cycles and the lock
write's W handshake cycle of each leg.

Every leg runs and is graded; the leaf fails at the end if any leg failed.

no_cpu / +skip_fuse_sense.
"""

from __future__ import annotations

import pyuvm
from env.sep_chk_log import SepChkLog
from env.sep_decode_resp import RESP_CODE
from sep_base_test import sep_base_test
from seq_lib.sep_fabric_filter_lock_window_seq import (
    ISSUE_LEG,
    LOCK_WINDOW_W_DELAY_CYCLES,
    WIDE_LEG,
    SepFabricFilterLockWindow,
)
from seq_lib.sep_fabric_slot_csr_strobe_seq import RESP_NAME

LOCK_WINDOW_LEGS = (
    ("outfilt", 0, ISSUE_LEG),
    ("infilt", 0, ISSUE_LEG),
    ("outfilt", 1, WIDE_LEG),
    ("infilt", 1, WIDE_LEG),
)
LOCK_WINDOW_SPEC = "filter_ctrl.rdl:79-84,axi_filter/doc/index.adoc:155-162"


@pyuvm.test()
class sep_fabric_filter_lock_window_test(sep_base_test):
    """Writes queued behind a filter lock write answer SLVERR and leave the entry unchanged."""

    required_evidence = ("CHK-FILTER-LOCK-WINDOW", "CHK-FILTER-LOCK-WINDOW-KEPT")

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        chk = SepChkLog(self, self.get_type_name(), seed)
        await self.bring_up_no_cpu()
        window = SepFabricFilterLockWindow(self)
        for bank, entry, kind in LOCK_WINDOW_LEGS:
            leg = await window.run_leg(bank, entry, kind)
            writes = [q.describe() for q in leg.queued_writes]
            chk.ctrl(
                "FILTER-LOCK-WINDOW-MOVES",
                all(leg.moves),
                leg=leg.tag,
                writes=writes,
                moves=list(leg.moves),
            )
            chk.ctrl(
                "FILTER-LOCK-WINDOW-QUEUED",
                leg.queued_in_lock_window,
                leg=leg.tag,
                first_aw=f"0x{leg.aw_handshakes[0][1]:08x}" if leg.aw_handshakes else "none",
                lock_aw=leg.aw_handshake(leg.lock_write),
                queued_aw=[leg.aw_handshake(q) for q in leg.queued_writes],
                awcache=[f"0b{c:04b}" for c in leg.aw_caches],
                lock_w=leg.lock_w_handshake,
            )
            chk.info(
                "FILTER-LOCK-WINDOW-TIMING",
                leg=leg.tag,
                w_delay=LOCK_WINDOW_W_DELAY_CYCLES,
                aw_handshakes=[f"{c}@0x{a:08x}" for c, a in leg.aw_handshakes],
                lock_w=leg.lock_w_handshake,
            )
            refused = leg.lock_resp == RESP_CODE["OKAY"] and all(
                r == RESP_CODE["SLVERR"] for r in leg.queued_resps
            )
            fields = {
                "leg": leg.tag,
                "lock": f"{leg.lock_write.describe()}:{RESP_NAME.get(leg.lock_resp)}",
                "queued": [f"{w}:{RESP_NAME.get(r)}" for w, r in zip(writes, leg.queued_resps)],
            }
            if not refused:
                fields["expected"] = "lock:OKAY,queued:SLVERR"
                fields["spec"] = LOCK_WINDOW_SPEC
            chk.ok("FILTER-LOCK-WINDOW", refused, **fields)
            kept = leg.readback == leg.expected
            fields = {"leg": leg.tag}
            for name, want in leg.expected.items():
                got = leg.readback[name]
                fields[name] = "none" if got is None else f"0x{got:016x}"
                if got != want:
                    fields[f"{name}_model"] = f"0x{want:016x}"
            chk.ok("FILTER-LOCK-WINDOW-KEPT", kept, **fields)
        chk.finish()
