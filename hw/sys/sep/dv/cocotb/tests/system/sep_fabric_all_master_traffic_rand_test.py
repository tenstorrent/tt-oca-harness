# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""CPU LSU, SMN inbound master and Secure DMA in flight together at one target.

RANDCFG. The CPU is held. Traffic, model and grading are in
``seq_lib.sep_all_master_traffic_seq``.

Two testlist entries use this module.

  main entry   Six rounds in drawn order: each target (SRAM, the KMAC PREFIX
               registers, the two scratch banks) as the source and as the
               destination of one DMA copy of 64 to 96 words, while two write
               and two read workers run on each of the CPU-LSU master
               (s_axi) and the SMN inbound master (m_axi) at that target.
               Then the three master pairs write the two halves of one
               64-bit SRAM word at the same time.
  _sba entry   One round per target with a drawn DMA direction and a copy of
               512 words. The debug module writes one word and reads another
               over its system bus while the copy runs. No shared-word leg.
               The entry carries ``+sep_shadow_reg_preload``, which selects
               this mode, and fails on a build without the full CPU.

At the end every written word is read from both masters, and the DMA copies
one block of the SMN window. In the rounds every word has one owner, and a read
starts only when no write to its word is open, so each read graded by
CHK-MM-DATA has one legal value. Reads of the destination register of a copy
take no lock; CHK-MM-DMA grades them.

Checkers:
  CHK-MM-DATA         every read of an SRAM, PREFIX or scratch word returns the
                      last value its owner wrote, except the reads that
                      CHK-MM-DMA grades (fabric.adoc, Topology; kmac.hjson
                      PREFIX; sep_scratch.rdl).
  CHK-MM-SHARED-WORD  both halves of a word written by two masters hold the
                      value of their writer; the DMA half never returns to an
                      earlier word of the copy (memory_interface/README.adoc,
                      partial write). Main entry.
  CHK-MM-RESP         one B per write, the issued number of beats per read,
                      RLAST on the last beat only, OKAY, the full request ID,
                      and request order of the reads of one ID; N handshakes
                      on each DMA channel at the addresses of the copy mode
                      (fabric.adoc, IDs; dma.adoc).
  CHK-MM-DMA          DONE 1, BUSY 0, ERROR 0, ABORTED 0; DONE reads 0 after a
                      write of 1; the destination holds the data of the
                      address mode, and each read of a destination register
                      during the traffic returns a word of the copy inside
                      the limits of rule M6; one lost word is not caught on
                      every seed (secure_dma.rdl; IHI 0022E A6.4).
  CHK-MM-DBG          the word written by the debug module reads back from both
                      masters, its read returns the staged word, sberror is 0,
                      one request and one response each (RISC-V Debug
                      Specification 0.13, sbcs and sbdata0). _sba entry.
  GUARD-MM-LIVE       bench guard: every access, copy and debug access ends
                      inside its bound. An expiry names the access and the
                      open requests and ends the leaf.
  CTRL-MM-OVERLAP     each round has a clock with an LSU request, an SMN write
                      and a DMA request open at the target, and one with an SMN
                      read in place of the write; two reads of one ID that
                      expect different data are open at once on each bus; each
                      debug access lies inside BUSY; each pair has a clock with
                      both writes open at the word, and each pair with the DMA
                      has a read inside the copy, and so has each bus in a
                      round whose copy goes to a register.

INFO-MM-LAT logs latencies and grant order; no specification states them.

no_cpu / +skip_fuse_sense.
"""

from __future__ import annotations

import cocotb
import pyuvm
from env.sep_chk_log import SepChkLog
from sep_base_test import sep_base_test
from seq_lib.sep_all_master_traffic_seq import AllMasterTraffic, draw_plan

SBA_PLUSARG = "sep_shadow_reg_preload"


@pyuvm.test()
class sep_fabric_all_master_traffic_rand_test(sep_base_test):
    """Concurrent masters at a shared target each keep their data, responses and completion."""

    required_evidence = ("CHK-MM-DATA", "CHK-MM-RESP", "CHK-MM-DMA")

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        sba = SBA_PLUSARG in cocotb.plusargs
        if sba and not self.full_cpu_build():
            raise AssertionError(f"+{SBA_PLUSARG} needs the debug module of the full-CPU build")
        extra = "CHK-MM-DBG" if sba else "CHK-MM-SHARED-WORD"
        self.required_evidence = (*type(self).required_evidence, extra)
        entry = self.get_type_name() + ("_sba" if sba else "")
        chk = SepChkLog(self, entry, seed)
        plan = draw_plan(seed, sba)
        await self.bring_up_no_cpu()
        await AllMasterTraffic(self, chk, plan).run()
        chk.finish()
