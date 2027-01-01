# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KM-bus view of the key registers of the five engine wrappers.

no_cpu / lsu_stub_all_live / +skip_fuse_sense / +esrc_noise_force /
+km_rom_hex=km_rom_poke.parhex, Adams Bridge present. Seeded (``SepSeededRng``):
the plan draws are logged as ``DRAW`` lines and each later leg logs its own draws.

The KM CPU runs the POKE image (``tests/km_fw/km_rom_poke.S``), a legal master
of the KM bus that executes the op lists the host posts and stores what the DUT
returned in KM SRAM words 0 to 97 (``km_sram_probe_o``). The image grades
nothing. The register map and field masks come from the generated KM register
headers (``sep_km_key_bank_register_rand_plan.py``); the expected values come
from the register text: ``hw/ip/key_manager/doc/architecture.adoc`` ("Key
Delivery", "Adams Bridge Key Sideload Interfaces", "Key Manager CPU Interrupt
Processing"), ``hw/ip/key_manager/regs/gen/adoc/aes_wrapper_key.adoc`` and
``abr_wrapper_key.adoc``.

The host (LSU master) writes the engine ``SW_RESET_N`` bits and runs three
ML-KEM encapsulations on Adams Bridge. Each encapsulation takes its message
from the KV message lane (the image stages the two MLKEM_MSG shares and sets
their key_valid) and posts its shared key to the KM through the KV shared-key
write lane. The encapsulation key and the message are the published ML-KEM-1024
encapsulation vector (``env/sep_abr_kem_nist.py``), so the delivery is the same
on every seed and the shared key that reaches the KM is not all zero.

The last leg is the single-share delivery to AES
(``hw/sys/sep/doc/crypto.adoc:194-198``: both shares are always consumed, a
single written share delivers V because the unwritten share reads as zero, and
a Key Manager wipe clears KEY_VALID and both shares;
``hw/ip/key_manager/doc/architecture.adoc:513-519``: the wipe pulse clears both
shares and KEY_VALID of every sideload block). It brings up the
entropy stack so AES can run, then for share 0 and share 1 (order drawn): the
host runs one more ML-KEM encapsulation, so the KM holds a fresh shared key,
the image writes all 136 share words non-zero and sets KEY_VALID of all eight
banks, the host pulses
``SEP_CPU_CTRL.KM_WIPE_CTRL.wipe_state``, the image writes only the drawn share
with K and sets KEY_VALID, and the host encrypts one block with AES-256 ECB
from the sideload key.

Checks (anchored on a POKE readback or the POKE handler count, except
CHK-BANK-WIPE-SHARES, on the tap ``km_share_nonzero_o``, and CHK-SINGLE-SHARE,
on the AES output and the KEY_CTRL readback):
  CHK-BANK-SHARES-RST all 136 share words read 0 after reset, before any write:
                   "One 32-bit word of key data. Write-only; reads return 0."
                   (``hw/ip/key_manager/regs/aes_wrapper_key.rdl:37``, the same
                   in the hmac, kmac, otbn and abr wrapper RDL); "The
                   ``KEY_SHARE0`` and ``KEY_SHARE1`` words are write-only, and
                   reads return zero." (``architecture.adoc:291-292``). The
                   stored value after reset is undefined
                   (``aes_wrapper_key.rdl:38``) and is not observable on the bus
  CHK-BANK-SHARES  all 136 share words read 0 after a non-zero write, key_valid 0.
                   Its control ``CTRL-SHARE-WRITES`` requires every write accepted
                   and all 136 stored words non-zero and known on
                   ``km_share_nonzero_o`` before the reads
  CHK-BANK-VALID   KEY_CTRL.key_valid resets to 0, a write of 1 sets it (twice),
                   a write of 0 clears it, and no other bank moves. Before
                   each clear of the clear walk all eight banks read 1, so a
                   clear that also clears another bank fails (clear_isolated).
                   Its control ``CTRL-BANK-VALID-WRITES`` requires the KM
                   AXI-adapter write capture to show each write of the step
                   with its address, strobes 0xf and data, in order
  CHK-BANK-SK      the encapsulation delivers the shared key: KEY_CTRL.key_valid 1,
                   IRQ_STATUS.key_valid sticky, kept by a write of 0, W1C.
                   Its control ``CTRL-SK-IRQ-WRITES`` requires the KM
                   AXI-adapter write capture to show each write of the step
                   with its address, strobes 0xf and data, in order
  CHK-SK-WORDS     the 8 KEY words of the first delivery equal the FIPS 203
                   shared key of the encapsulation vector (``NIST_KEM_ENC_K``)
                   word for word: "``KEY[i]`` holds bytes ``4i`` to ``4i+3`` of
                   the FIPS 203 shared key, in the same order as the engine's own
                   ``MLKEM_SHARED_KEY`` register array."
                   (``hw/sys/sep/doc/adams_bridge.adoc:160-162``). The delivered
                   message is ``MLKEM_MSG`` word ``i`` (``adams_bridge.adoc:148-152``),
                   and the staged shares XOR to ``NIST_KEM_ENC_M``
  CHK-BANK-SK-CONSUME  a write of 0 clears key_valid; a software write of 1
                   afterwards leaves it 0; both writes are accepted.
                   Its control ``CTRL-SK-CTRL-WRITES`` requires the KM
                   AXI-adapter write capture to show each write of the step
                   with its address, strobes 0xf and data, in order
  CHK-BANK-SK-SW   the 8 KEY words read 0 after the consume and after the
                   refused set
  CHK-BANK-SK-IRQ  with the enable 0 the handler count is 0 after the delivery
                   and does not rise, and the status stays 1; with the enable 1
                   it rises; after the W1C it stops and the status reads 0
  CHK-SINGLE-SHARE after the wipe and a write of one share with K, the sideload
                   ciphertext equals the AES-256 golden of K (whole 128 bits);
                   in the same line KEY_VALID reads 1 before the wipe, 0 after
                   it and 1 after the share write, and every write is accepted
  CHK-SS-KEY-CTRL-RSVD the AES KEY_CTRL reserved bits [31:1] read 0 before the
                   wipe, after it and after the share write
                   (``hw/ip/key_manager/regs/aes_wrapper_key.rdl:78-84``,
                   ``rsvd[31:1]``, ``sw = r``, ``reset = 31'h0``)
  CHK-BANK-WIPE    after each single-share wipe, KEY_CTRL.key_valid of all
                   eight sideload banks reads 0 and every read is accepted
                   (``hw/sys/sep/doc/crypto.adoc:197-198``,
                   ``hw/ip/key_manager/doc/architecture.adoc:516-519``). Its
                   control ``CTRL-BANK-WIPE-LIVE`` requires the key_valid
                   writes to all eight banks accepted and all eight read set
                   right before the wipe. CHK-BANK-WIPE-SK grades the ML-KEM
                   shared key that the same sentence names
  CHK-BANK-WIPE-SHARES after the same wipe, all 136 stored share words read 0
                   (the same two sentences: the wipe clears both shares of
                   every destination; a cleared share reads as zero,
                   ``crypto.adoc:195-196``). The words are read on the tap
                   ``km_share_nonzero_o``, one bit for each word, before the
                   next key-bus write: the KM bus returns 0 for a share word
                   whatever it holds. An unknown word fails. The first wipe
                   runs on the drawn words and the second on their bitwise
                   complement, so each stored bit is 1 before one of the two
                   wipes. Its control
                   ``CTRL-BANK-WIPE-SHARES-LIVE`` requires every share write
                   accepted and all 136 bits 1 right before the wipe.
                   ``CTRL-SHARE-TAP-MAP`` shows once per leaf that the tap bits
                   of each share of each bank follow the KM writes of that
                   share only, to 0 and back to 1
  CHK-BANK-WIPE-SK after the same wipe, the ML-KEM shared-key KEY_CTRL.key_valid
                   and its 8 KEY words read 0 on the KM bus and every read is
                   accepted (``architecture.adoc:516-519``: the pulse "clears
                   the ML-KEM shared key and its ``KEY_VALID``"). No KM write to
                   the shared-key block comes between the delivery and the
                   reads. Its control ``CTRL-BANK-WIPE-SK-LIVE`` requires
                   key_valid 0 before the encapsulation, and after it key_valid
                   1 and the 8 words equal to ``NIST_KEM_ENC_K``. The shared-key
                   IRQ_STATUS after the wipe is logged (``INFO-BANK-WIPE-SK``):
                   no text states it
  CHK-BANK-RST     after each engine ``SW_RESET_N`` park and release, that
                   engine's own banks read KEY_CTRL.key_valid 0; after the ABR
                   reset the shared-key KEY_CTRL.key_valid and the 8 KEY words
                   also read 0. "Each engine wrapper, ``u_sep_trng`` and the Key
                   Manager crossbar are reset by their ``gated_rst_ni`` bit"
                   (``hw/sys/sep/doc/reset_controller.adoc:133-134``);
                   ``KEY_VALID`` ``reset = 1'b0`` (``aes_wrapper_key.rdl:75``,
                   the same field in each wrapper), shared-key ``KEY``
                   ``reset = 32'h0`` and ``KEY_VALID`` ``reset = 1'b0``
                   (``abr_wrapper_key.rdl:103``, ``:129``). Right before each
                   reset the leaf writes key_valid 1 to every bank (and for
                   ABR redelivers the shared key when it is not held); its
                   control ``CTRL-BANK-RST-LIVE`` requires those writes
                   accepted and all eight banks read set. The state of the own
                   banks before that write and the shared-key status after the
                   reset are logged (``INFO-BANK-RST``)
  CHK-BANK-RST-OTHERS after each engine ``SW_RESET_N`` park and release, the
                   banks of every other engine still read KEY_CTRL.key_valid 1:
                   the ``gated_rst_ni`` bit of an engine resets that engine's
                   wrapper only (``reset_controller.adoc:133-134``)
  CHK-KM-PARK      POKE image (``km_rom_poke``, no boot shred): the eight
                   KEY_CTRL.key_valid bits read the same after a KM
                   ``SW_RESET_N`` park and release as before it. The KM warm
                   reset does not list the engine banks
                   (``hw/ip/key_manager/doc/architecture.adoc:155-173``,
                   ``reset_controller.adoc:187-191``), and only a rising edge
                   of ``wipe_state_i`` or a CPU trap clears them
                   (``architecture.adoc:513-519``). Its control
                   ``CTRL-KM-PARK-LIVE`` requires the set writes accepted and
                   all eight banks read set before the park.
                   ``CTRL-KM-PARK-REBOOT`` requires the KM bit of
                   ``SW_RESET_N`` to read 0 during the hold, STATE to read
                   other than BOOT before the park, and a fresh BOOT marker
                   after the release, so the KM did reset and boot again
  CHK-KM-UNMAP-DECERR  a KM load and a KM store at a drawn word address with
                   bits [31:29] and [27:17] set and bit 28 clear each set
                   IRQ_STATUS.AXI_DECERR and not AXI_SLVERR. No window of the
                   KM CPU memory map covers that address
                   (``hw/ip/key_manager/regs/gen/adoc/memory_map.adoc``, last
                   window ends at 0x0001_CFFF), it is outside the VROM window
                   (``architecture.adoc:685-689``), and an access no component
                   owns is refused with DECERR (``doc/trm/src/memory_map.adoc:90-92``);
                   the KM CPU sees the error only in IRQ_STATUS
                   (``hw/ip/key_manager/doc/index.adoc:63``). Its control
                   ``CTRL-KM-UNMAP-REACH`` requires the KM AXI-adapter write
                   capture (``km_axi_wr_addr_o``) to hold the drawn address.
                   The load data is logged (``INFO-KM-UNMAP-RDATA``): no text
                   states it for an address past the map
  CHK-KM-ISO-RD    inside each engine ``SW_RESET_N`` hold, a KM load from that
                   engine's first KEY_CTRL returns read data 0x1501A7ED and
                   sets IRQ_STATUS.AXI_SLVERR and not AXI_DECERR: the engine
                   reset isolates its Key Manager key path
                   (``hw/sys/sep/doc/reset_controller.adoc:156``), and a new
                   transaction on an isolated path completes with SLVERR and
                   read data 0x1501A7ED (``reset_controller.adoc:142-144``).
                   The leaf waits (bounded, a timeout fails it) until the
                   key-path isolate-complete bit (``crypto_isolated_probe_o``,
                   ``km_<engine>``) reads 1 before the load, and
                   ``CTRL-KM-ISO-RD-HELD`` requires it to read 1 after the load

  CHK-KEYCSR-SK-WZC-ONE a write of 1 to the shared-key KEY_CTRL with key_valid
                   1 leaves key_valid 1 and the 8 KEY words as they read before
                   it: KEY_VALID is ``wzc``, "write 1 has no effect"
                   (``abr_wrapper_key.rdl:121-123,128``), and the words clear only
                   with KEY_VALID (``:89-104``). Its control
                   ``CTRL-KEYCSR-SK-LIVE`` requires key_valid 1 and live words
                   before the write
  CHK-KEYCSR-SK-W1C-ZERO a write of 0 to the shared-key IRQ_STATUS made with
                   the status 0 does not set it: the status reads 0 after
                   (``woclr``, only a written 1 acts,
                   ``abr_wrapper_key.rdl:154,159``). It fails only on a write of
                   0 that sets the bit. The other half, a write of 0 with the
                   status 1 keeps it 1, is graded by CHK-BANK-SK
                   (``zero_write=kept``). Its control
                   ``CTRL-KEYCSR-SK-IRQ-LIVE`` requires the status 1 before the
                   leg and 0 after the write of 1
  CHK-KEYCSR-RSVD  after each sub-word store below, the reserved bits [31:1] of
                   the register read 0 (``sw = r``, ``reset = 31'h0``;
                   ``<engine>_wrapper_key.rdl:78-84``,
                   ``abr_wrapper_key.rdl:77-83,132-138,163-169,189-195``), 20
                   reads, whatever the store response
  CHK-KEYCSR-SUBWORD-KEEP after a sub-word store answered OKAY whose two
                   AXI4-Lite outcomes give one field value, the field reads that
                   value. The outcomes of an OKAY store are the strobed lanes
                   merged or the whole bus word written (IHI0022, AXI4-Lite
                   "Write strobes"; ``kp.stb_outcomes`` for the ``sw = rw``
                   fields); the whole word is the W data the tb write capture
                   (``km_axi_wr_data_o``) observed for the store, and a store
                   whose W data was not observed, or lacks the store data on
                   its strobed lanes, fails. Every store whose two outcomes
                   agree under the observed W data is graded (``sw = rw``,
                   ``<engine>_wrapper_key.rdl:71,76``,
                   ``abr_wrapper_key.rdl:70,75,184,187``); the line gives the
                   count. Control CTRL-KEYCSR-SUBWORD-KEEP-REACH: at least one
                   store has agreeing outcomes. A store answered with an error
                   is not graded: IHI0022 does not state the register value
                   after it. With no agreeing store answered OKAY the run logs
                   ``INFO-KEYCSR-SUBWORD-KEEP`` and does not require the check.
                   The stores whose outcomes differ are logged only

Key-CSR no-op leg (after the ML-KEM delivery that sets up the reset leg; own
``SepSeededRng`` stream, the run seed XOR a leg salt). The POKE image makes one
KM CPU ``sb`` or ``sh`` (drawn: byte at +1, +2 or +3, or half at +2, so byte
lane 0 is never strobed) to the shared-key IRQ_STATUS with the status 1, to
IRQ_ENABLE with the enable 0 and 1, to each bank KEY_CTRL with key_valid 1 and
0, and to the shared-key KEY_CTRL with key_valid 1. The data bit 0 is 1, and 0
for the shared-key KEY_CTRL. ``CTRL-KEYCSR-SUBWORD`` requires the KM
AXI-adapter write capture to show exactly these 20 stores with their strobes;
``CTRL-KEYCSR-FULLWORD`` requires the same capture to show the full-word
writes to the shared-key KEY_CTRL and IRQ_STATUS (strobes 0xf and the W data) in
their order;
``CTRL-KEYCSR-STATE`` requires the field state before each store and the
restored state after the leg. ``INFO-KEYCSR-SUBWORD`` logs per store the field
read before and after, the observed W data of the store, the two outcome values
and the store response; the response is not graded. The KM key buses are
AXI4-Lite (``hw/sys/sep/doc/crypto.adoc:28,37,92``,
``hw/ip/key_manager/doc/architecture.adoc:29,288,313``), and the AXI4-Lite
"Write strobes" text of AMBA AXI (IHI0022) lets a subordinate use the strobes,
ignore them and write the full word, or answer an unsupported strobe pattern
with an error. No register text chooses one, so the field value is graded only
on an OKAY store where the two write outcomes agree (CHK-KEYCSR-SUBWORD-KEEP).

Controls: the non-zero, accepted write of each share word before its read; the
vector 0 after the share reads; the status and key_valid 0 before each delivery;
key_valid 1 and live words before the consume; the captured writes of the consume
and of the refused set; the enabled window of the same length as the masked
and cleared windows; the two-share delivery with share0 XOR share1 = K gives
the AES-256 golden of K (``CTRL-SS-BOTH-SHARES``, the engine consumes both
shares).

Open-value leg (logged, not graded; each control fails the leaf), after the
single-share instances. The host writes the AES share0 with a key K and share1
with 0, write-locks KM SRAM region 1, sets ``SRAM_EXEC_MODE.enable`` and posts
a POKE JUMP into a snippet staged in that region. The snippet stores one drawn
byte (``sb``) and one drawn halfword (``sh``) at byte offset 0 of two drawn
share0 words, sets KEY_VALID, saves KMCSR IRQ_STATUS, KEY_CTRL and a marker
to KM SRAM words 95 to 97 and spins: the first fetch from locked SRAM engages
the ROM lockout, so the snippet cannot return to the POKE image. The host then
encrypts one block from the sideload key. The draws come from their own
``SepSeededRng`` stream (the run seed XOR a leg salt), so the plan draws keep
their seed mapping.
  CTRL-BANK-SUBWORD  per size (byte, half): the KM AXI-adapter write capture
                   (``km_axi_wr_addr_o``, ``km_axi_wr_strb_o``) shows a write
                   to the share word with strobe 0x1 (byte) or 0x3 (half), and
                   the snippet marker reads back.
  INFO-BANK-SUBWORD the ciphertext against the AES-256 goldens of each
                   per-word outcome: ``merged`` (only the strobed lanes take the
                   value), ``whole`` (the word takes the bus data, the value
                   repeated across the lanes), ``ignored`` (K stays); with
                   IRQ_STATUS, KEY_CTRL and the sub-word count. Neither
                   ``architecture.adoc`` ("Key Delivery") nor
                   ``aes_wrapper_key.rdl`` states a strobe rule for the share
                   words, the AMBA AXI write-strobe rule binds the manager only,
                   and ``hw/sys/sep/doc/fabric.adoc:24-27`` leaves the rule to
                   each register definition.

Shards (``env/sep_shard.py``): without ``+sep_shard`` the leaf runs every leg
and grades every check. ``+sep_shard=2`` (testlist entry
``sep_km_key_bank_register_rand_test``) runs every leg too; its step 6 grades
CHK-BANK-SK-CONSUME and logs the KEY words after the consume and after the
refused set (``INFO-SK-WORDS``) without CHK-BANK-SK-SW. ``+sep_shard=1``
(entry ``sep_km_key_bank_register_rand_test_sk_sw``) runs steps 2 to 7, the
same steps in the same order as the full leaf, and is the entry that grades
CHK-BANK-SK-SW. Both the run without a shard and shard 2 grade the key-CSR
no-op leg, CHK-BANK-RST, CHK-BANK-RST-OTHERS, CHK-KM-PARK, CHK-KM-UNMAP-DECERR
and CHK-KM-ISO-RD.

Logged only: the share-read responses; the reserved KEY_CTRL bits of the eight
banks at reset; the shared-key words before the consume (``INFO-SK-WORDS``,
``phase=before_consume``); the shared-key KEY_CTRL and IRQ_STATUS after an
engine reset (``INFO-BANK-RST``) and after a KM PARK (``INFO-KM-PARK``).
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env import sep_km_poke as kp
from env.sep_abr_kem_nist import NIST_KEM_ENC_C, NIST_KEM_ENC_EK, NIST_KEM_ENC_K
from env.sep_aes_golden import aes256_ecb_encrypt_words
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog, diff_words, word_digest
from env.sep_fcov_gate import (
    KM_SK_PASS_CONSUME,
    KM_SK_PASS_IRQ,
    KM_SK_PASS_WORDS,
    close_graded_window,
    open_graded_window,
    set_km_sk_pass,
    set_km_ss_pass,
    set_open_value_leg_pass,
)
from env.sep_km_img_h import SRAM_REGION_BYTES
from env.sep_reg_meta import SEP_CPU_CTRL, CHeaderRegBlock, ip_c_header
from env.sep_reset_taps import ISO_BENCH
from env.sep_rv32_asm import Asm, lw, store, sw
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from km import sep_km_key_bank_register_rand_plan as pl
from sep_base_test import sep_base_test
from seq_lib.sep_abr_mlkem_seq import (
    KEM_CMD_ENCAPS,
    KEM_CTRL_ZEROIZE,
    KEM_ST_ERROR,
    KEM_ST_READY,
    KEM_ST_VALID,
    KV_READ_EN,
    KV_WRITE_EN,
    MLKEM_CIPHERTEXT,
    MLKEM_CTRL,
    MLKEM_ENCAPS_KEY,
    MLKEM_KV_MSG_RD_CTRL,
    MLKEM_KV_MSG_RD_STATUS,
    MLKEM_KV_SK_WR_CTRL,
    MLKEM_STATUS,
    SepAbrMlkem,
)
from seq_lib.sep_aes_seq import SepAes
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_km_poke_seq import SepKmPoke
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT, SepSwReset

TEST = "sep_km_key_bank_register_rand_test"

_SEP_RESET_BOUND = 20_000  # clocks for dbg_sep_reset_n_o to read 1
_SK_POLL_LOADS = 4_000  # loads of the bounded wait for the shared-key key_valid
_QUIET_OPS = 4  # quiet window of the interrupt gate: delay(_QUIET_OPS)
_ISO_BOUND = 20_000  # clocks for a KM-ISO probe to read isolated
_HOLD_CLKS = 200  # hold of an AES or OTBN reset (no KM-ISO probe)
_ISO_EXTRA_CLKS = 20  # hold after a KM-ISO probe reads isolated, for the reset to assert
_SETTLE_CLKS = 20  # clocks after the release of an engine reset
_PARK_HOLD_CLKS = 200  # hold of the KM PARK
_KEM_POLL_ITERS = 20_000
_KEM_POLL_GAP = 200
_CT_PREFIX = 4  # ciphertext words logged against the vector
_WIPE_HOLD_CLKS = 16  # clocks KM_WIPE_CTRL.wipe_state is held at 1
_LEFT_NAMES = 8  # share words a CHK-BANK-WIPE-SHARES FAIL names
# Share words before the wipe of each single-share instance (``Plan.wipe_fill``).
_FILL_NAMES = ("drawn", "complement")
_LABEL_CLKS = 2  # clocks after a pass-label write, so the sampler sees its rise

# Sub-word leg: snippet region, result words, marker, bounds and leg salt.
_SUBWORD_REGION = 1
_W_SUBWORD = 95  # 95 IRQ_STATUS, 96 KEY_CTRL, 97 marker
_SUBWORD_MARK = 0x5357_0001  # host-chosen; never a DUT value
_SUBWORD_BOUND = 20_000  # clocks for the snippet marker
_SUBWORD_SALT = 0x5342_5744
_SUBWORD_SIZES = (("byte", 1, 0x1, 0xFF, 0x0101_0101), ("half", 2, 0x3, 0xFFFF, 0x0001_0001))
_KMCSR_IRQ_STATUS = pl.KM.KMCSR_IRQ_STATUS_REG_ADDR
_KMCSR_SRAM_LOCK = pl.KM.KMCSR_SRAM_LOCK_REG_ADDR
_KMCSR_SRAM_EXEC_MODE = pl.KM.KMCSR_SRAM_EXEC_MODE_REG_ADDR
_KM_CSR = CHeaderRegBlock("KM_CSR", ip_c_header("key_manager").with_name("km_csr.h"))
_SRAM_EXEC_ENABLE = _KM_CSR.fields("SRAM_EXEC_MODE_REG")["ENABLE"]["bm"]

# Key-CSR no-op leg: leg salt and the (size, byte offset) of a sub-word store
# whose strobes leave byte lane 0 off (sb at +1..+3, sh at +2).
_KEYCSR_SALT = 0x4B43_5352
_KEYCSR_LANES = ((1, 1), (1, 2), (1, 3), (2, 2))
# Key-bus legs. Read data of a new transaction on an isolated path
# (hw/sys/sep/doc/reset_controller.adoc:142-144).
_ISO_DATA = 0x1501_A7ED
# Bits [31:29] and [27:17] set and bit 28 clear: past the last KM window
# (0x0001_CFFF) and outside the VROM window (0x1000_0000-0x1000_FFFF).
_UNMAP_HI = 0xEFFE_0000
_UNMAP_SPAN = 1 << 17
_UNMAP_SALT = 0x4B42_554D

_KM_WIPE_CTRL = SEP_CPU_CTRL.addr("KM_WIPE_CTRL")
_KM_WIPE_BIT = SEP_CPU_CTRL.field_mask("KM_WIPE_CTRL", "wipe_state")

_STEPS_EVIDENCE = (
    "CHK-BANK-SHARES-RST",
    "CHK-BANK-SHARES",
    "CHK-BANK-VALID",
    "CHK-BANK-SK",
    "CHK-SK-WORDS",
    "CHK-BANK-SK-CONSUME",
    "CHK-BANK-SK-SW",
    "CHK-BANK-SK-IRQ",
)
_RESET_EVIDENCE = (
    "CHK-BANK-RST",
    "CHK-BANK-RST-OTHERS",
    "CHK-KM-PARK",
    "CHK-KM-UNMAP-DECERR",
    "CHK-KM-ISO-RD",
)
_WIPE_EVIDENCE = ("CHK-BANK-WIPE", "CHK-BANK-WIPE-SHARES", "CHK-BANK-WIPE-SK")
_KEYCSR_EVIDENCE = (
    "CHK-KEYCSR-SK-WZC-ONE",
    "CHK-KEYCSR-SK-W1C-ZERO",
    "CHK-KEYCSR-RSVD",
    "CHK-KEYCSR-SUBWORD-KEEP",
)
_SHARD_EVIDENCE = {
    1: _STEPS_EVIDENCE,
    2: (
        "CHK-BANK-SHARES-RST",
        "CHK-BANK-SHARES",
        "CHK-BANK-VALID",
        "CHK-BANK-SK",
        "CHK-SK-WORDS",
        "CHK-BANK-SK-CONSUME",
        "CHK-BANK-SK-IRQ",
        "CHK-SINGLE-SHARE",
        "CHK-SS-KEY-CTRL-RSVD",
        *_WIPE_EVIDENCE,
        *_RESET_EVIDENCE,
        *_KEYCSR_EVIDENCE,
    ),
}

_ALL_SW = sum(1 << b for b in SW_RESET_N_BIT.values())


def _nonzero_at(words) -> list[int]:
    return [i for i, w in enumerate(words) if w]


def _h(v: int | None) -> str:
    return "X" if v is None else f"0x{v:08x}"


def _v(v: int) -> str:
    return f"0x{v:02x}"


def _flags_ok(f: kp.SlotFlags | None) -> bool:
    return f is not None and f.clean and f.slv == 0 and f.dec == 0


def _ok(r: kp.PokeResult) -> bool:
    """Every reporting slot of ``r`` was clean before and answered with no error."""
    flags = [f for f in r.flags if f is not None]
    return bool(flags) and all(_flags_ok(f) for f in flags)


def _ctrl_ops() -> list[kp.PokeOp]:
    return [kp.rd(b.ctrl) for b in pl.BANKS]


def _bank_vec(res: list[kp.PokeResult]) -> int:
    """The key_valid vector of the eight banks from the results of ``_ctrl_ops``."""
    return pl.vector({b.bit: res[i].value for i, b in enumerate(pl.BANKS)})


def _set_all_ops() -> list[kp.PokeOp]:
    return [kp.wr(b.ctrl, b.valid_mask) for b in pl.BANKS]


def _state_ops(words: bool) -> list[kp.PokeOp]:
    """The eight KEY_CTRL, the shared-key KEY_CTRL and IRQ_STATUS (and KEY[0..7])."""
    ops = _ctrl_ops() + [kp.rd(pl.SK_CTRL), kp.rd(pl.SK_IRQ_STATUS)]
    if words:
        ops.append(kp.rdblk(pl.SK_KEY[0], len(pl.SK_KEY)))
    return ops


def _decode_state(res: list[kp.PokeResult]) -> dict:
    vals = {b.bit: res[i].value for i, b in enumerate(pl.BANKS)}
    n = pl.N_BANKS
    out = {
        "vec": pl.vector(vals),
        "rsvd": pl.rsvd_bits(vals),
        "sk_valid": int(bool(res[n].value & pl.SK_VALID)),
        "sk_irq": int(bool(res[n + 1].value & pl.SK_IRQ)),
        "ok": all(_ok(r) for r in res),
    }
    if len(res) > n + 2:
        out["sk_words"] = tuple(res[n + 2].data)
    return out


def _sk_ops() -> list[kp.PokeOp]:
    """The shared-key KEY_CTRL, its 8 KEY words and IRQ_STATUS."""
    return [kp.rd(pl.SK_CTRL), kp.rdblk(pl.SK_KEY[0], len(pl.SK_KEY)), kp.rd(pl.SK_IRQ_STATUS)]


def _keycsr_store(rng: SepSeededRng, word: int, bit0: int) -> tuple[int, int, int]:
    """(addr, data, size) of one KM CPU ``sb``/``sh`` into ``word`` whose strobes
    leave byte lane 0 off. Data bit 0 is ``bit0``, so W data that repeats the
    store data on every lane carries it on the unstrobed byte lane 0, and the
    strobed lanes carry non-zero data."""
    size, off = rng.choice(_KEYCSR_LANES)
    bits = 8 * size
    data = rng.getrandbits(bits) | 1 if bit0 else rng.randrange(1, 1 << (bits - 1)) << 1
    return word + off, data, size


def _lanes(addr: int, size: int) -> int:
    """The write strobes of a KM CPU ``sb`` (size 1) or ``sh`` (size 2) at ``addr``."""
    return ((1 << size) - 1) << (addr & 3)


def _keycsr_outcomes(
    onwrite: str, before: int, addr: int, size: int, data: int, field: int, bus: int | None
) -> tuple[int, int | None]:
    """(lanes merged, whole bus word written) of ``field`` after one store.

    ``onwrite`` is the field's RDL write action: ``rw`` (plain), ``woclr`` (a 1
    clears) or ``wzc`` (a 0 clears). The whole word is the observed W data
    ``bus`` of the store; it is None when that write was not observed or its
    strobed lanes do not carry the store data.
    """
    if onwrite == "rw":
        return kp.stb_outcomes(before, addr, size, data, field, bus)
    lane, lm = kp.stb_lane_data(addr, size, data), kp.stb_lane_mask(addr, size)
    w = None if bus is None or bus & lm != lane else bus
    if onwrite == "woclr":
        whole = None if w is None else before & ~w & field
        return before & ~lane & field, whole
    whole = None if w is None else before & w & field
    return before & (lane | ~lm) & field, whole


def _resp(r: kp.PokeResult) -> str:
    f = r.flags[0] if r.flags else None
    return "none" if f is None else f"slv={f.slv},dec={f.dec},clean={int(f.clean)}"


def _writes_to(seen: list[tuple[int, int, int]], addrs: set[int]) -> list[tuple[int, int, int]]:
    """The captured (address, strobes, W data) writes whose address is in ``addrs``."""
    return [w for w in seen if w[0] in addrs]


def _wr_text(writes: list[tuple[int, int, int]]) -> list[str]:
    """``address/strobes/W data`` of each captured write (CSR writes only, no key words)."""
    return [f"{_h(a)}/0x{s:x}/{_h(d)}" for a, s, d in writes]


def _stage_msg_ops(plan: pl.Plan) -> list[kp.PokeOp]:
    s0, s1 = plan.msg_stage()
    m = pl.MSG_BANK
    return [kp.wrblk(m.share0[0], s0), kp.wrblk(m.share1[0], s1), kp.wr(m.ctrl, m.valid_mask)]


@pyuvm.test()
class sep_km_key_bank_register_rand_test(sep_base_test):
    """KM-bus view of the wrapper key registers and the ML-KEM shared-key block."""

    required_evidence = (
        *_STEPS_EVIDENCE,
        "CHK-SINGLE-SHARE",
        "CHK-SS-KEY-CTRL-RSVD",
        *_WIPE_EVIDENCE,
    )

    # ------------------------------------------------------------------ main

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        shard = sep_shard(self, _SHARD_EVIDENCE)
        if shard is None:
            self.required_evidence = (
                *self.required_evidence,
                *_RESET_EVIDENCE,
                *_KEYCSR_EVIDENCE,
            )
        self.chk = SepChkLog(self, TEST, seed)
        self.failed = False
        self.plan = pl.draw_plan(seed)
        for line in pl.draw_lines(self.plan):
            self.logger.info(line)
        self.chk.info(
            "RSVD-MASKS",
            key_valid=[_h(b.valid_mask) for b in pl.BANKS],
            sk_valid=_h(pl.SK_VALID),
            sk_irq=_h(pl.SK_IRQ),
            sk_irq_en=_h(pl.SK_IRQ_EN),
        )
        self.dut = cocotb.top

        # Step 1: bring-up with fuse sense skipped, KM release, start marker.
        await self.bring_up_no_cpu()
        self.kem = SepAbrMlkem(self)
        self.swrst = SepSwReset(self)
        self.poke = SepKmPoke(self)
        await self._wait_sep_reset_n()
        await self.poke.release()
        await self.poke.wait_boot()
        sw = await self.swrst.read_back()
        if sw & _ALL_SW != _ALL_SW:
            raise AssertionError(
                f"SW_RESET_N reads {_h(sw)} after the KM release; every engine and the KM "
                f"must be out of reset (bits {_h(_ALL_SW)})"
            )
        self.swrst.value = sw
        self.logger.info("LOG sw_reset_n=%s after the KM release", _h(sw))

        self._open()
        await self._reset_vector()
        await self._shares()
        await self._valid_walk()
        await self._encaps1()
        await self._consume(grade_words=shard != 2)
        await self._irq_gate()
        close_graded_window(self.logger)

        if shard != 1:
            await self._unmapped()
            await self._all_set()
            await self._keycsr_noop()
            await self._engine_resets()
            await self._park()
            await self._single_share()

        if not (self.swrst.value >> SW_RESET_N_BIT["km"]) & 1:
            await self.swrst.release("km")
        self.chk.finish()

    # ------------------------------------------------------------ plumbing

    def _open(self) -> None:
        """Open the coverage window, unless a check or control already failed."""
        if not self.failed:
            open_graded_window(TEST, self.logger)

    def _grade(self, name: str, cond: bool, **fields) -> bool:
        """``chk.ok`` that closes the coverage window on the first FAIL."""
        res = self.chk.ok(name, cond, **fields)
        if not cond:
            self.failed = True
            close_graded_window(self.logger)
        return res

    def _control(self, name: str, cond: bool, **fields) -> bool:
        """``chk.ctrl`` that closes the coverage window on the first miss."""
        res = self.chk.ctrl(name, cond, **fields)
        if not cond:
            self.failed = True
            close_graded_window(self.logger)
        return res

    async def _wait_sep_reset_n(self) -> None:
        for _ in range(_SEP_RESET_BOUND):
            await RisingEdge(self.dut.clk_i)
            if self.rd(self.dut.dbg_sep_reset_n_o, allow_unknown=True):
                return
        raise AssertionError(f"dbg_sep_reset_n_o did not read 1 within {_SEP_RESET_BOUND} clocks")

    async def _run(self, ops, *, on_sync=None) -> list[kp.PokeResult]:
        return await self.poke.run(ops, on_sync=on_sync)

    async def _watch_writes(self, seen: list[tuple[int, int, int]]) -> None:
        """Append (address, strobes, W data) of each new KM AXI-adapter write capture.

        The POKE image writes KMCSR IRQ_STATUS before each reporting op
        (km_rom_poke.S ``pre``) through the same adapter
        (picorv32_wrapper.sv:318,452), so two target writes in a row never
        leave the capture unchanged. An unknown bit fails the leaf.
        """
        sigs = (
            self.dut.km_axi_subword_wr_count_o,
            self.dut.km_axi_wr_addr_o,
            self.dut.km_axi_wr_strb_o,
            self.dut.km_axi_wr_data_o,
        )
        prev = tuple(self.rd(s) for s in sigs)
        while True:
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
            cur = tuple(self.rd(s) for s in sigs)
            if cur != prev:
                seen.append(cur[1:])
                prev = cur

    async def _run_watched(
        self, ops, *, on_sync=None
    ) -> tuple[list[kp.PokeResult], list[tuple[int, int, int]]]:
        """``_run`` plus the KM AXI-adapter writes captured while the list ran."""
        seen: list[tuple[int, int, int]] = []
        task = cocotb.start_soon(self._watch_writes(seen))
        res = await self._run(ops, on_sync=on_sync)
        task.cancel()
        return res, seen

    async def _run_items(self, items) -> None:
        """Pack (ops, handler) items into lists that fit the POKE buffer and run them."""
        batch: list = []
        words = slots = 0

        async def flush() -> None:
            nonlocal batch, words, slots
            if not batch:
                return
            res = await self._run([op for ops, _ in batch for op in ops])
            pos = 0
            for ops, fn in batch:
                fn(res[pos : pos + len(ops)])
                pos += len(ops)
            batch, words, slots = [], 0, 0

        for ops, fn in items:
            w, s = kp.list_words(ops), kp.list_slots(ops)
            if batch and (words + w > kp.BUF_WORDS or slots + s > kp.N_SLOTS):
                await flush()
            batch.append((ops, fn))
            words += w
            slots += s
        await flush()

    @staticmethod
    def _poll_sk() -> kp.PokeOp:
        return kp.poll(pl.SK_CTRL, pl.SK_VALID, pl.SK_VALID, _SK_POLL_LOADS)

    def _need_delivery(self, r: kp.PokeResult, what: str) -> None:
        """A bounded wait that ran out fails the leaf; it is not a contract verdict."""
        if not r.data[0] & pl.SK_VALID:
            raise AssertionError(
                f"{what}: MLKEM_SHARED_KEY.KEY_CTRL.key_valid did not read 1 within "
                f"{r.data[1]} loads after the encapsulation (last {_h(r.data[0])})"
            )

    # -------------------------------------------- ML-KEM encapsulation (host)

    async def _kem_wait(self, mask: int, expect: int, what: str) -> int:
        for _ in range(_KEM_POLL_ITERS):
            st = await self.kem.rd32(MLKEM_STATUS)
            if (st & mask) == expect:
                return st
            if st & KEM_ST_ERROR:
                raise AssertionError(f"{what}: MLKEM_STATUS.ERROR set ({_h(st)})")
            await ClockCycles(self.dut.clk_i, _KEM_POLL_GAP)
        raise AssertionError(f"{what}: MLKEM_STATUS & 0x{mask:x} never 0x{expect:x}")

    async def _encaps(self, n: int) -> None:
        """One ENCAPS with the message from the KV lane and the shared key to the KM."""
        what = f"encapsulation {n}"
        await self.kem.wr32(MLKEM_CTRL, KEM_CTRL_ZEROIZE)
        await self._kem_wait(KEM_ST_VALID, 0, f"{what} zeroize VALID clear")
        await self._kem_wait(KEM_ST_READY, KEM_ST_READY, f"{what} zeroize READY")
        await self.kem.wr32(MLKEM_KV_MSG_RD_CTRL, KV_READ_EN)
        await self.kem.wr32(MLKEM_KV_SK_WR_CTRL, KV_WRITE_EN)
        await self.kem.write_words(MLKEM_ENCAPS_KEY, list(NIST_KEM_ENC_EK))
        await self.kem.wr32(MLKEM_CTRL, KEM_CMD_ENCAPS)
        st = await self._kem_wait(KEM_ST_VALID, KEM_ST_VALID, f"{what} VALID")
        if st & KEM_ST_ERROR:
            raise AssertionError(f"{what}: VALID with ERROR ({_h(st)})")
        ct = await self.kem.read_words(MLKEM_CIPHERTEXT, _CT_PREFIX)
        kv_st = await self.kem.rd32(MLKEM_KV_MSG_RD_STATUS)
        self.logger.info(
            "LOG encaps=%d ct_prefix_match_vector=%d kv_msg_rd_status=%s",
            n,
            int(list(ct) == list(NIST_KEM_ENC_C[:_CT_PREFIX])),
            _h(kv_st),
        )

    # ------------------------------------------------- step 2: reset values

    async def _reset_vector(self) -> None:
        res = await self._run(_ctrl_ops())
        vals = {b.bit: res[i].value for i, b in enumerate(pl.BANKS)}
        self.reset_vec = pl.vector(vals)
        self.reset_ok = all(_ok(r) for r in res)
        self.logger.info(
            "LOG reset_vector=%s rsvd=%s resp_ok=%d",
            _v(self.reset_vec),
            _h(pl.rsvd_bits(vals)),
            self.reset_ok,
        )

    # ------------------------------------------------- step 3: share words

    async def _shares(self) -> None:
        plan = self.plan
        wr_ok: dict[tuple[int, int], bool] = {}
        reads: dict[tuple[int, int], tuple[tuple[int, ...], tuple]] = {}
        rst_reads: dict[tuple[int, int], tuple[int, ...]] = {}

        def on_wr(key):
            def fn(res):
                wr_ok[key] = _ok(res[0])

            return fn

        def on_rd(key):
            def fn(res):
                reads[key] = (tuple(res[0].data), tuple(res[0].flags))

            return fn

        def on_rst(key):
            def fn(res):
                rst_reads[key] = tuple(res[0].data)

            return fn

        wr_items, rd_items, rst_items = [], [], []
        for bit in plan.bank_order:
            b = pl.BANKS[bit]
            for s, base in enumerate((b.share0[0], b.share1[0])):
                wr_items.append(([kp.wrblk(base, plan.shares[bit][s])], on_wr((bit, s))))
                rd_items.append(([kp.rdblk(base, b.words)], on_rd((bit, s))))
                rst_items.append(([kp.rdblk(base, b.words)], on_rst((bit, s))))
        await self._run_items(rst_items)
        rst_words = [(k, i, d) for k, data in sorted(rst_reads.items()) for i, d in enumerate(data)]
        rst_bad = [f"{pl.BANKS[bit].name}.s{s}[{i}]={_h(d)}" for (bit, s), i, d in rst_words if d]
        self._grade(
            "BANK-SHARES-RST",
            len(rst_words) == pl.N_SHARE_WORDS and not rst_bad,
            words=len(rst_words),
            expect_words=pl.N_SHARE_WORDS,
            reads_zero=len(rst_words) - len(rst_bad),
            first_nonzero=rst_bad[:4] or "none",
        )
        await self._run_items(wr_items)
        stored = self._share_words()
        await self._run_items(rd_items)
        post = _decode_state(await self._run(_state_ops(words=False)))

        written = sum(
            sum(1 for w in plan.shares[bit][s] if w) for (bit, s), ok in wr_ok.items() if ok
        )
        zero = nonzero = resp_err = resp_slv = resp_dec = 0
        bad: list[str] = []
        for (bit, s), (data, flags) in sorted(reads.items()):
            for i, (d, f) in enumerate(zip(data, flags, strict=True)):
                if d == 0:
                    zero += 1
                else:
                    nonzero += 1
                    if len(bad) < 4:
                        bad.append(f"{pl.BANKS[bit].name}.s{s}[{i}]")
                if not _flags_ok(f):
                    resp_err += 1
                if f is not None:
                    resp_slv += f.slv
                    resp_dec += f.dec
        # The specification states the read data of a share word (0) and not its
        # response, so the response is logged and not graded.
        self.chk.info(
            "SHARE-READ-RESP",
            reads=zero + nonzero,
            resp_flagged=resp_err,
            slv=resp_slv,
            dec=resp_dec,
        )
        self._control(
            "SHARE-WRITES",
            written == pl.N_SHARE_WORDS
            and all(wr_ok.values())
            and stored == (pl.ALL_SHARE_WORDS, 0),
            nonzero_written=written,
            write_ops=len(wr_ok),
            stored_nonzero=stored[0].bit_count(),
            stored_unknown=stored[1].bit_count(),
        )
        self._control("SHARES-VALID-0", post["vec"] == 0 and post["ok"], vector=_v(post["vec"]))
        self._grade(
            "BANK-SHARES",
            zero == pl.N_SHARE_WORDS and zero + nonzero == pl.N_SHARE_WORDS,
            words=zero + nonzero,
            nonzero_written=written,
            reads_zero=zero,
            first_nonzero=bad or "none",
        )

    # ------------------------------------------------- step 4: key_valid walk

    async def _clear_walk(
        self,
    ) -> tuple[bool, bool, list[tuple[int, int, int]], list[tuple[int, int, int]]]:
        """Clear each bank while the other seven are set, then clear all eight.

        Returns the verdict on the vectors, the verdict on the responses, the
        captured KEY_CTRL writes and the expected ones. The set order reverses
        from one pass to the next, so each bank is set after every other bank in
        some pass, and a set that clears another bank shows in the vector read
        before the clear.
        """
        n = pl.N_BANKS
        isolated = resp = True
        trail: list[str] = []
        writes: list[tuple[int, int, int]] = []
        expect: list[tuple[int, int, int]] = []
        ctrls = {x.ctrl for x in pl.BANKS}
        order = self.plan.bank_order[::-1]
        for k, bit in enumerate(order):
            b = pl.BANKS[bit]
            banks = pl.BANKS[::-1] if k % 2 else pl.BANKS
            sets = [kp.wr(x.ctrl, x.valid_mask) for x in banks]
            res, seen = await self._run_watched(
                [*sets, *_ctrl_ops(), kp.wr(b.ctrl, 0), *_ctrl_ops()]
            )
            writes += _writes_to(seen, ctrls)
            expect += [(x.ctrl, 0xF, x.valid_mask) for x in banks] + [(b.ctrl, 0xF, 0)]
            before, after = _bank_vec(res[n : 2 * n]), _bank_vec(res[-n:])
            isolated &= before == pl.ALL_BANKS and after == pl.ALL_BANKS & ~(1 << bit)
            resp &= all(_ok(r) for r in res)
            trail.append(f"{b.name}:{_v(before)}/{_v(after)}")
        res, seen = await self._run_watched([*(kp.wr(x.ctrl, 0) for x in pl.BANKS), *_ctrl_ops()])
        writes += _writes_to(seen, ctrls)
        expect += [(x.ctrl, 0xF, 0) for x in pl.BANKS]
        end = _bank_vec(res[-n:])
        isolated &= end == 0
        resp &= all(_ok(r) for r in res)
        self.logger.info("LOG clear_walk %s end:%s", " ".join(trail), _v(end))
        return isolated, resp, writes, expect

    async def _valid_walk(self) -> None:
        set_ok = twice_ok = clear_ok = isolated = resp = True
        trail: list[str] = []
        writes: list[tuple[int, int, int]] = []
        expect: list[tuple[int, int, int]] = []
        ctrls = {x.ctrl for x in pl.BANKS}
        for bit in self.plan.bank_order:
            b = pl.BANKS[bit]
            ops = (
                [kp.wr(b.ctrl, b.valid_mask)]
                + _ctrl_ops()
                + [kp.wr(b.ctrl, b.valid_mask)]
                + _ctrl_ops()
                + [kp.wr(b.ctrl, 0)]
                + _ctrl_ops()
            )
            res, seen = await self._run_watched(ops)
            writes += _writes_to(seen, ctrls)
            expect += [(b.ctrl, 0xF, d) for d in (b.valid_mask, b.valid_mask, 0)]
            n = pl.N_BANKS + 1
            vecs = []
            for k in range(3):
                part = res[k * n : (k + 1) * n]
                vecs.append(pl.vector({x.bit: part[1 + i].value for i, x in enumerate(pl.BANKS)}))
                resp &= all(_ok(r) for r in part)
            own = 1 << bit
            set_ok &= bool(vecs[0] & own)
            twice_ok &= bool(vecs[1] & own)
            clear_ok &= not vecs[2] & own
            isolated &= all(v & ~own == 0 for v in vecs)
            trail.append(f"{b.name}:{_v(vecs[0])}/{_v(vecs[1])}/{_v(vecs[2])}")
        self.logger.info("LOG valid_walk %s", " ".join(trail))
        clear_isolated, clear_resp, clear_writes, clear_expect = await self._clear_walk()
        resp &= clear_resp
        writes += clear_writes
        expect += clear_expect
        self._control(
            "BANK-VALID-WRITES",
            writes == expect,
            captured=len(writes),
            expect=len(expect),
            first_diff=next((i for i, (w, e) in enumerate(zip(writes, expect)) if w != e), "none"),
        )
        self._grade(
            "BANK-VALID",
            self.reset_vec == 0
            and self.reset_ok
            and set_ok
            and twice_ok
            and clear_ok
            and isolated
            and clear_isolated
            and resp,
            banks=pl.N_BANKS,
            reset=_v(self.reset_vec),
            set=set_ok,
            set_twice=twice_ok,
            clear=int(clear_ok),
            isolated=isolated,
            clear_isolated=clear_isolated,
            resp_ok=int(resp and self.reset_ok),
        )

    # ------------------------------------------------- step 5: encapsulation 1

    async def _encaps1(self) -> None:
        ops = [
            kp.wr(pl.SK_IRQ_STATUS, pl.SK_IRQ),  # 0
            kp.rd(pl.SK_IRQ_STATUS),  # 1 control: 0
            kp.wr(pl.SK_IRQ_ENABLE, 0),  # 2
            kp.rd(pl.SK_CTRL),  # 3 control: no key pending
            *_stage_msg_ops(self.plan),  # 4, 5, 6
            kp.sync(),  # 7
            self._poll_sk(),  # 8
            kp.rd(pl.SK_CTRL),  # 9
            kp.rdblk(pl.SK_KEY[0], len(pl.SK_KEY)),  # 10
            kp.rd(pl.SK_IRQ_STATUS),  # 11
            kp.rd(pl.SK_IRQ_STATUS),  # 12
            kp.wr(pl.SK_IRQ_STATUS, 0),  # 13
            kp.rd(pl.SK_IRQ_STATUS),  # 14
            kp.wr(pl.SK_IRQ_STATUS, pl.SK_IRQ),  # 15
            kp.rd(pl.SK_IRQ_STATUS),  # 16
        ]

        async def on_sync(_k: int) -> None:
            await self._encaps(1)

        r, seen = await self._run_watched(ops, on_sync=on_sync)
        self._need_delivery(r[8], "encapsulation 1")
        pre_irq = r[1].value & pl.SK_IRQ
        pre_valid = r[3].value & pl.SK_VALID
        stage_ok = all(_ok(x) for x in r[0:7])
        self._control(
            "SK-PRE1",
            pre_irq == 0 and pre_valid == 0 and stage_ok,
            irq_status=_h(r[1].value),
            key_ctrl=_h(r[3].value),
            stage_ok=stage_ok,
        )
        words = tuple(r[10].data)
        self._grade(
            "SK-WORDS",
            list(words) == list(NIST_KEM_ENC_K) and _ok(r[10]),
            contract="sep/doc/adams_bridge.adoc:160-162",
            words_sha=word_digest(words),
            expect_sha=word_digest(NIST_KEM_ENC_K),
            diff_at=diff_words(words, NIST_KEM_ENC_K),
            resp_ok=_ok(r[10]),
        )
        valid = r[9].value & pl.SK_VALID
        irq1, irq2 = r[11].value & pl.SK_IRQ, r[12].value & pl.SK_IRQ
        kept = r[14].value & pl.SK_IRQ
        w1c = r[16].value & pl.SK_IRQ
        resp = all(_ok(x) for x in r[9:17])
        irq_wr = _writes_to(seen, {pl.SK_IRQ_STATUS})
        irq_exp = [(pl.SK_IRQ_STATUS, 0xF, d) for d in (pl.SK_IRQ, 0, pl.SK_IRQ)]
        self._control(
            "SK-IRQ-WRITES", irq_wr == irq_exp, captured=_wr_text(irq_wr), expect=_wr_text(irq_exp)
        )
        self._grade(
            "BANK-SK",
            bool(valid) and bool(irq1) and bool(irq2) and bool(kept) and not w1c and resp,
            valid=int(bool(valid)),
            irq_sticky=int(bool(irq1 and irq2)),
            zero_write="kept" if kept else "cleared",
            w1c=int(bool(w1c)),
            resp_ok=resp,
        )

    # ------------------------------------------------- step 6: consume

    async def _consume(self, *, grade_words: bool) -> None:
        """Consume the shared key and try a software set of key_valid.

        CHK-BANK-SK-CONSUME grades key_valid and the responses; its pass releases
        ``cp_sk_write_dir``. CHK-BANK-SK-SW grades the KEY words; shard 2 logs them.
        """
        n = len(pl.SK_KEY)
        set_km_sk_pass(0, self.logger)
        ops = [
            kp.rd(pl.SK_CTRL),  # 0 control: 1
            kp.rdblk(pl.SK_KEY[0], n),  # 1 control: live words
            kp.wr(pl.SK_CTRL, 0),  # 2 consume
            kp.rd(pl.SK_CTRL),  # 3
            kp.rdblk(pl.SK_KEY[0], n),  # 4
            kp.wr(pl.SK_CTRL, pl.SK_VALID),  # 5 software set of a hardware-owned bit
            kp.rd(pl.SK_CTRL),  # 6
            kp.rdblk(pl.SK_KEY[0], n),  # 7
        ]
        r, seen = await self._run_watched(ops)
        pre = tuple(r[1].data)
        self.chk.info(
            "SK-WORDS", chk="CHK-SK-WORDS", phase="before_consume", words_sha=word_digest(pre)
        )
        self._control(
            "SK-PRE-CONSUME",
            bool(r[0].value & pl.SK_VALID) and any(pre) and _ok(r[0]) and _ok(r[1]),
            key_ctrl=_h(r[0].value),
            words_nonzero=sum(1 for w in pre if w),
        )
        ctrl_wr = _writes_to(seen, {pl.SK_CTRL})
        ctrl_exp = [(pl.SK_CTRL, 0xF, d) for d in (0, pl.SK_VALID)]
        self._control(
            "SK-CTRL-WRITES",
            ctrl_wr == ctrl_exp,
            captured=_wr_text(ctrl_wr),
            expect=_wr_text(ctrl_exp),
        )
        consume_zero = not r[3].value & pl.SK_VALID
        sw_ignored = not r[6].value & pl.SK_VALID
        resp = all(_ok(x) for x in r[2:8])
        passed = self._grade(
            "BANK-SK-CONSUME",
            consume_zero and sw_ignored and resp,
            consume_zero=consume_zero,
            sw_set_ignored=sw_ignored,
            key_ctrl_after_consume=_h(r[3].value),
            key_ctrl_after_set=_h(r[6].value),
            resp_ok=resp,
        )
        label = 0
        if passed:
            # Pass label: the sampler holds both cp_sk_write_dir cells from the
            # KEY_CTRL writes above and samples them on this rise.
            label = KM_SK_PASS_CONSUME
            set_km_sk_pass(label, self.logger)
            await ClockCycles(self.dut.clk_i, _LABEL_CLKS)
        if not grade_words:
            sk_sw = "CHK-BANK-SK-SW (_sk_sw entry)"
            self.chk.info(
                "SK-WORDS", chk=sk_sw, phase="after_consume", nonzero_at=_nonzero_at(r[4].data)
            )
            self.chk.info(
                "SK-WORDS", chk=sk_sw, phase="after_set", nonzero_at=_nonzero_at(r[7].data)
            )
            return
        # Zeroize: the words read 0 after the consume and stay 0 after the
        # refused set.
        words_zero = not any(r[4].data) and not any(r[7].data)
        if self._grade(
            "BANK-SK-SW",
            words_zero,
            words_zero=words_zero,
            nonzero_after_consume=_nonzero_at(r[4].data),
            nonzero_after_set=_nonzero_at(r[7].data),
        ):
            # Pass label: releases cp_sk_delivery_state[firmware_consumes].
            set_km_sk_pass(label | KM_SK_PASS_WORDS, self.logger)
            await ClockCycles(self.dut.clk_i, _LABEL_CLKS)

    # ------------------------------------------------- step 7: interrupt gate

    async def _irq_gate(self) -> None:
        line = kp.IRQ_LINE_ABR_SK
        idle = self.plan.idle_ops
        # A change of the label drops the held cp_sk_interrupt line cells, so
        # only line events of this step can release on CHK-BANK-SK-IRQ.
        set_km_sk_pass(0, self.logger)
        ops = [
            kp.wr(pl.SK_IRQ_ENABLE, 0),  # 0
            kp.rd(pl.SK_IRQ_STATUS),  # 1 control: 0 (cleared in step 5)
            kp.rd(pl.SK_CTRL),  # 2 control: 0 (consumed in step 6)
            kp.arm([line]),  # 3
            *_stage_msg_ops(self.plan),  # 4, 5, 6
            kp.sync(),  # 7
            self._poll_sk(),  # 8
            kp.rd(pl.SK_IRQ_STATUS),  # 9 set while masked
            kp.cnt(line),  # 10
            kp.delay(_QUIET_OPS),  # 11
            kp.cnt(line),  # 12
            kp.rd(pl.SK_IRQ_STATUS),  # 13 still set after the masked window
            *[kp.nop() for _ in range(idle)],
            kp.wr(pl.SK_IRQ_ENABLE, pl.SK_IRQ_EN),
            kp.cnt(line),
            kp.delay(_QUIET_OPS),
            kp.cnt(line),
            kp.wr(pl.SK_IRQ_STATUS, pl.SK_IRQ),
            kp.cnt(line),
            kp.delay(_QUIET_OPS),
            kp.cnt(line),
            kp.rd(pl.SK_IRQ_STATUS),
            # Cleanup, not graded by a key_valid read: the window closes at this
            # sync, so the KEY_CTRL write of 0 below samples no shared-key point.
            kp.sync(),
            kp.wr(pl.SK_CTRL, 0),
            kp.wr(pl.SK_IRQ_ENABLE, 0),
            kp.disarm(),
        ]

        async def on_sync(k: int) -> None:
            if k == 0:
                await self._encaps(2)
            else:
                close_graded_window(self.logger)

        r = await self._run(ops, on_sync=on_sync)
        self._need_delivery(r[8], "encapsulation 2")
        e = 14 + idle  # index of the enable write
        self._control(
            "SK-PRE2",
            not r[1].value & pl.SK_IRQ
            and not r[2].value & pl.SK_VALID
            and all(_ok(x) for x in (r[0], r[1], r[2], r[4], r[5], r[6])),
            irq_status=_h(r[1].value),
            key_ctrl=_h(r[2].value),
        )
        set_masked = bool(r[9].value & pl.SK_IRQ) and bool(r[13].value & pl.SK_IRQ)
        # Count after the delivery with the enable 0. The image clears the
        # count at boot and this step has the only ``arm`` of the leaf.
        first = r[10].value
        en0 = r[12].value - first
        en1 = r[e + 3].value - r[e + 1].value
        after = r[e + 7].value - r[e + 5].value
        cleared = not r[e + 8].value & pl.SK_IRQ
        resp = all(_ok(x) for x in (r[9], r[13], r[e], r[e + 4], r[e + 8], r[e + 10], r[e + 11]))
        self._control("IRQ-WINDOW-LIVE", en1 >= 1, en1_entries_rise=en1, window_ops=_QUIET_OPS)
        self.logger.info(
            "LOG irq_gate counts en0=%d->%d en1=%d->%d w1c=%d->%d status_after_w1c=%s",
            first,
            r[12].value,
            r[e + 1].value,
            r[e + 3].value,
            r[e + 5].value,
            r[e + 7].value,
            _h(r[e + 8].value),
        )
        if (
            self._grade(
                "BANK-SK-IRQ",
                first == 0
                and en0 == 0
                and en1 >= 1
                and after == 0
                and set_masked
                and cleared
                and resp,
                en0_entries_first=first,
                en0_entries_rise=en0,
                en1_entries_rise=en1,
                status_set_masked=set_masked,
                w1c_stops=after == 0,
                status_cleared=cleared,
                idle_ops=idle,
                resp_ok=resp,
            )
            and not self.failed
        ):
            # Pass label: releases the cp_sk_interrupt line cells of this step.
            set_km_sk_pass(KM_SK_PASS_IRQ, self.logger)
            await ClockCycles(self.dut.clk_i, _LABEL_CLKS)

    # ------------------------------------------- step 12: single-share leg

    async def _wipe_ctrl(self, value: int) -> None:
        seq = SepAxiAccessSeq(
            "km_wipe_ctrl", op=SepAxiOp.WRITE, addr=_KM_WIPE_CTRL, wdata=value, size=2
        )
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"KM_WIPE_CTRL write {_h(value)} not OKAY")

    async def _km_wipe(self) -> None:
        """One rising edge of KM_WIPE_CTRL.wipe_state: one wipe pulse."""
        await self._wipe_ctrl(_KM_WIPE_BIT)
        await ClockCycles(self.dut.clk_i, _WIPE_HOLD_CLKS)
        await self._wipe_ctrl(0)

    async def _aes_block(self, pt: tuple[int, ...]) -> list[int]:
        """One AES-256 ECB encryption from the sideload key."""
        await self.aes.configure_ecb_enc_256(sideload=True)
        await self.aes.trigger_prng_reseed()
        return await self.aes.run_ecb_block(list(pt))

    async def _single_share(self) -> None:
        """Single-share AES delivery after a Key Manager wipe, share 0 and share 1."""
        a = pl.AES_BANK
        # Entropy for the AES masking PRNG (no graded step here).
        await self.bring_up_entropy(strict=True, score_km=False)
        if not await self.wait_genbits():
            raise AssertionError("CSRNG CTR_DRBG never produced genbits")
        self.start_fifo_drain()
        self.aes = SepAes(self)
        await self.aes.wait_idle("post-entropy")

        # Control: both shares written, share0 XOR share1 = K, give the golden of K.
        b = self.plan.both_shares
        r = await self._run(
            [kp.wrblk(a.share0[0], b.s0), kp.wrblk(a.share1[0], b.s1)]
            + [kp.wr(a.ctrl, a.valid_mask), kp.rd(a.ctrl)]
        )
        ct = await self._aes_block(b.pt)
        golden = aes256_ecb_encrypt_words(list(b.key), list(b.pt))
        self._control(
            "SS-BOTH-SHARES",
            ct == golden and bool(r[3].value & a.valid_mask) and all(_ok(x) for x in r),
            key_ctrl=_h(r[3].value),
            ct=[_h(w) for w in ct],
            golden=[_h(w) for w in golden],
        )

        await self._share_tap_map()
        self._open()
        for n, leg in enumerate(self.plan.single_share):
            await self._single_share_leg(n, leg)
        await self._subword()
        close_graded_window(self.logger)
        await self.stop_fifo_drain()
        if not self.drbg_sb.report():
            raise AssertionError("entropy scoreboard report failed")

    def _share_words(self) -> tuple[int, int]:
        """(non-zero, unknown) vectors of the 136 stored share words."""
        sig = self.dut.km_share_nonzero_o
        try:
            return self.rd_known(sig), 0
        except AssertionError:
            unknown = 0
            for i in range(pl.N_SHARE_WORDS):
                try:
                    self.rd_known(sig, 1 << i)
                except AssertionError:
                    unknown |= 1 << i
            return self.rd(sig, allow_unknown=True), unknown

    async def _write_shares(self, shares: dict) -> bool:
        """Write both shares of every bank through the KM bus; True if all are accepted."""
        ok: list[bool] = []
        items = [
            ([kp.wrblk(base[0], words)], lambda res: ok.append(_ok(res[0])))
            for b in pl.BANKS
            for base, words in zip((b.share0, b.share1), shares[b.bit], strict=True)
        ]
        await self._run_items(items)
        return len(ok) == len(items) and all(ok)

    async def _share_tap_map(self) -> None:
        """CTRL-SHARE-TAP-MAP: each share of each bank moves its own tap bits only."""
        resp = await self._write_shares(self.plan.shares)
        start = self._share_words()
        bad: list[str] = []
        for bit, share in pl.SHARE_TAP:
            b = pl.BANKS[bit]
            base = (b.share0, b.share1)[share][0]
            resp &= _ok((await self._run([kp.fill(base, 0, b.words)]))[0])
            low = self._share_words()
            resp &= _ok((await self._run([kp.wrblk(base, self.plan.shares[bit][share])]))[0])
            high = self._share_words()
            if low != (pl.ALL_SHARE_WORDS & ~pl.share_mask(bit, share), 0) or high != (
                pl.ALL_SHARE_WORDS,
                0,
            ):
                bad.append(f"{b.name}.s{share}")
        self._control(
            "SHARE-TAP-MAP",
            start == (pl.ALL_SHARE_WORDS, 0) and not bad and resp,
            shares=len(pl.SHARE_TAP),
            words=pl.N_SHARE_WORDS,
            nonzero_at_start=start[0].bit_count(),
            bad=bad or "none",
            resp_ok=resp,
        )

    async def _deliver_sk(self, n: int) -> tuple[bool, list[kp.PokeResult]]:
        """Encapsulation ``n``: (no key was pending before it, the ``_sk_ops`` reads after it)."""
        ops = [kp.rd(pl.SK_CTRL), *_stage_msg_ops(self.plan), kp.sync(), self._poll_sk()]

        async def on_sync(_k: int) -> None:
            await self._encaps(n)

        r = await self._run(ops + _sk_ops(), on_sync=on_sync)
        self._need_delivery(r[5], f"encapsulation {n}")
        fresh = not r[0].value & pl.SK_VALID and all(_ok(x) for x in r[:4])
        return fresh, r[6:]

    async def _single_share_leg(self, n_leg: int, leg: pl.SingleShare) -> None:
        a = pl.AES_BANK
        mask = a.valid_mask
        own = (a.share0, a.share1)[leg.share]
        set_km_ss_pass(False, self.logger)
        n = pl.N_BANKS
        # The encapsulation takes its message from the MLKEM_MSG shares, so it
        # comes before the share fill.
        sk_fresh, sk_pre = await self._deliver_sk(5 + n_leg)
        fill_ok = await self._write_shares(self.plan.wipe_fill(n_leg))
        pre = await self._run(_set_all_ops() + _ctrl_ops())
        live, live_x = self._share_words()
        await self._km_wipe()
        # The stored words, before the next key-bus write.
        left, left_x = self._share_words()
        sk_post = await self._run(_sk_ops())
        self._grade_wipe_shares(
            leg.share, _FILL_NAMES[n_leg], fill_ok, (live, live_x), (left, left_x)
        )
        self._grade_wipe_sk(leg.share, sk_fresh, sk_pre, sk_post)
        post = await self._run(
            _ctrl_ops() + [kp.wrblk(own[0], leg.key), kp.wr(a.ctrl, mask), kp.rd(a.ctrl)]
        )
        ctrl_pre, ctrl_wipe, ctrl_post = pre[n:], post[:n], post[n + 2]
        before, after = _bank_vec(ctrl_pre), _bank_vec(ctrl_wipe)
        self._control(
            "BANK-WIPE-LIVE",
            before == pl.ALL_BANKS and fill_ok and all(_ok(x) for x in pre),
            share=leg.share,
            before=_v(before),
            expect=_v(pl.ALL_BANKS),
            resp_ok=fill_ok and all(_ok(x) for x in pre),
        )
        self._grade(
            "BANK-WIPE",
            after == 0 and all(_ok(x) for x in ctrl_wipe),
            contract="sep/doc/crypto.adoc:197-198;key_manager/doc/architecture.adoc:516-519",
            share=leg.share,
            before=_v(before),
            after=_v(after),
            expect=_v(0),
            resp_ok=all(_ok(x) for x in ctrl_wipe),
        )
        ct = await self._aes_block(leg.pt)
        golden = aes256_ecb_encrypt_words(list(leg.key), list(leg.pt))
        i_aes = pl.BANKS.index(a)
        aes_pre, aes_wipe = ctrl_pre[i_aes], ctrl_wipe[i_aes]
        v_pre = int(bool(aes_pre.value & mask))
        v_wipe = int(bool(aes_wipe.value & mask))
        v_post = int(bool(ctrl_post.value & mask))
        resp = fill_ok and all(_ok(x) for x in pre + post)
        rsvd = [x.value & pl.AES_KEY_CTRL_RSVD for x in (aes_pre, aes_wipe, ctrl_post)]
        self._grade(
            "SS-KEY-CTRL-RSVD",
            not any(rsvd) and resp,
            contract="key_manager/regs/aes_wrapper_key.rdl:78-84",
            share=leg.share,
            before_wipe=_h(aes_pre.value),
            after_wipe=_h(aes_wipe.value),
            after_write=_h(ctrl_post.value),
            rsvd_mask=_h(pl.AES_KEY_CTRL_RSVD),
            expect_rsvd=_h(0),
            resp_ok=resp,
        )
        passed = self._grade(
            "SINGLE-SHARE",
            ct == golden and v_pre == 1 and v_wipe == 0 and v_post == 1 and resp,
            share=leg.share,
            key_sha=word_digest(leg.key),
            pt=[_h(w) for w in leg.pt],
            ct=[_h(w) for w in ct],
            golden=[_h(w) for w in golden],
            valid_before_wipe=v_pre,
            valid_after_wipe=v_wipe,
            valid_after_write=v_post,
            resp_ok=resp,
        )
        if passed:
            # Pass label: the sampler holds the single-share point of this
            # instance from the KEY_VALID rise and samples it on this rise.
            set_km_ss_pass(True, self.logger)
            await ClockCycles(self.dut.clk_i, _LABEL_CLKS)

    def _grade_wipe_shares(
        self,
        share: int,
        fill: str,
        fill_ok: bool,
        before: tuple[int, int],
        after: tuple[int, int],
    ) -> None:
        """CHK-BANK-WIPE-SHARES on the (non-zero, unknown) vectors around the wipe."""
        self._control(
            "BANK-WIPE-SHARES-LIVE",
            before == (pl.ALL_SHARE_WORDS, 0) and fill_ok,
            share=share,
            fill=fill,
            words=pl.N_SHARE_WORDS,
            nonzero_before=before[0].bit_count(),
            unknown_before=before[1].bit_count(),
            resp_ok=fill_ok,
        )
        left = pl.share_word_names(after[0] | after[1])
        self._grade(
            "BANK-WIPE-SHARES",
            not left,
            contract="sep/doc/crypto.adoc:195-198;key_manager/doc/architecture.adoc:516-518",
            share=share,
            fill=fill,
            words=pl.N_SHARE_WORDS,
            nonzero_before=before[0].bit_count(),
            nonzero_after=after[0].bit_count(),
            unknown_after=after[1].bit_count(),
            not_cleared=left[:_LEFT_NAMES] or "none",
        )

    def _grade_wipe_sk(
        self, share: int, fresh: bool, pre: list[kp.PokeResult], post: list[kp.PokeResult]
    ) -> None:
        """CHK-BANK-WIPE-SK on the ``_sk_ops`` reads before and after the wipe."""
        valid = [int(bool(r[0].value & pl.SK_VALID)) for r in (pre, post)]
        words = [tuple(r[1].data) for r in (pre, post)]
        resp = [all(_ok(x) and x.known for x in r) for r in (pre, post)]
        self._control(
            "BANK-WIPE-SK-LIVE",
            fresh and valid[0] == 1 and list(words[0]) == list(NIST_KEM_ENC_K) and resp[0],
            share=share,
            no_key_before_encaps=fresh,
            key_valid=valid[0],
            words_sha=word_digest(words[0]),
            expect_sha=word_digest(NIST_KEM_ENC_K),
            resp_ok=resp[0],
        )
        self._grade(
            "BANK-WIPE-SK",
            valid[1] == 0 and len(words[1]) == len(pl.SK_KEY) and not any(words[1]) and resp[1],
            contract="key_manager/doc/architecture.adoc:516-519",
            share=share,
            key_valid_before=valid[0],
            key_valid_after=valid[1],
            words=len(words[1]),
            nonzero_before=len(_nonzero_at(words[0])),
            nonzero_after_at=_nonzero_at(words[1]),
            resp_ok=resp[1],
        )
        self.chk.info(
            "BANK-WIPE-SK",
            share=share,
            irq_status_before=_h(pre[2].value),
            irq_status_after=_h(post[2].value),
        )

    def _subword_draws(self) -> tuple:
        """K, PT, and (share0 word, value) per size with three distinct outcomes."""
        rng = SepSeededRng(self.plan.seed ^ _SUBWORD_SALT)
        key = [rng.getrandbits(32) | 1 for _ in range(pl.AES_BANK.words)]
        pt = [rng.getrandbits(32) for _ in range(pl.AES_PT_WORDS)]
        words = rng.sample(range(pl.AES_BANK.words), len(_SUBWORD_SIZES))
        stores = []
        for (size, _, _, lanes, rep), j in zip(_SUBWORD_SIZES, words):
            while True:
                v = rng.getrandbits(lanes.bit_length())
                outcomes = {key[j], (key[j] & ~lanes & pl.WORD) | v, v * rep}
                if len(outcomes) == 3:
                    break
            stores.append((size, j, v))
        return key, pt, stores

    @staticmethod
    def _subword_snippet(base: int, stores: list, addr: list[int]) -> list[int]:
        """Sub-word stores, KEY_VALID set, results to KM SRAM words 95-97, then spin."""
        a = pl.AES_BANK
        asm = Asm(base)
        for (_, nbytes, *_), (_, _, v), at in zip(_SUBWORD_SIZES, stores, addr):
            asm.li(5, at).li(6, v).op(store(nbytes, 6, 5, 0))
        asm.li(5, a.ctrl).li(6, a.valid_mask).op(sw(6, 5, 0))
        asm.li(7, kp.sram_addr(_W_SUBWORD))
        asm.li(5, _KMCSR_IRQ_STATUS).op(lw(6, 5, 0), sw(6, 7, 0))
        asm.li(5, a.ctrl).op(lw(6, 5, 0), sw(6, 7, 4))
        asm.li(6, _SUBWORD_MARK).op(sw(6, 7, 8))
        asm.label("spin").j("spin")
        return asm.words()

    async def _subword(self) -> None:
        """Byte and halfword KM CPU stores to AES share0 words, then one AES block."""
        a = pl.AES_BANK
        key, pt, stores = self._subword_draws()
        addr = [a.share0[j] for _, j, _ in stores]
        self.logger.info(
            "DRAW subword key_words=%d pt=%s stores=%s",
            len(key),
            [_h(w) for w in pt],
            [(size, j) for size, j, _ in stores],
        )
        base = kp.KM_SRAM_BASE + _SUBWORD_REGION * SRAM_REGION_BYTES
        snippet = self._subword_snippet(base, stores, addr)
        pre = await self._run(
            [
                kp.wrblk(a.share0[0], key),
                kp.fill(a.share1[0], 0, a.words),
                kp.wrblk(base, snippet),
                kp.fill(kp.sram_addr(_W_SUBWORD), 0, 3),
                kp.wr(_KMCSR_SRAM_LOCK, 1 << _SUBWORD_REGION),
                kp.wr(_KMCSR_SRAM_EXEC_MODE, _SRAM_EXEC_ENABLE),
            ]
        )
        sub0 = self.rd(self.dut.km_axi_subword_wr_count_o)
        last: dict[int, int] = {}

        async def watch() -> None:
            while True:
                await RisingEdge(self.dut.clk_i)
                await ReadOnly()
                wa = self.rd(self.dut.km_axi_wr_addr_o)
                if wa in addr:
                    last[wa] = self.rd(self.dut.km_axi_wr_strb_o)

        task = cocotb.start_soon(watch())
        await self.poke.post([kp.disarm(), kp.jump(base)])
        marker = 0
        for _ in range(0, _SUBWORD_BOUND, 16):
            marker = self.poke.word(_W_SUBWORD + 2, allow_unknown=True)
            if marker == _SUBWORD_MARK:
                break
            await ClockCycles(self.dut.clk_i, 16)
        await ClockCycles(self.dut.clk_i, 2)
        task.cancel()
        sub = self.rd(self.dut.km_axi_subword_wr_count_o) - sub0
        reached = True
        for (size, _, expect, _, _), at in zip(_SUBWORD_SIZES, addr):
            ok = self._control(
                "BANK-SUBWORD",
                last.get(at) == expect and marker == _SUBWORD_MARK and all(_ok(x) for x in pre),
                size=size,
                addr=_h(at),
                wstrb=f"0x{last[at]:x}" if at in last else "none",
                expect=f"0x{expect:x}",
                marker=_h(marker),
            )
            reached = reached and ok
            if ok:
                set_open_value_leg_pass(f"km_bank_subword_{size}", self.logger)
                await ClockCycles(self.dut.clk_i, _LABEL_CLKS)
                set_open_value_leg_pass(None, self.logger)
                await ClockCycles(self.dut.clk_i, _LABEL_CLKS)
        if not reached:
            return
        ct = await self._aes_block(tuple(pt))
        outcomes = []
        for (_, _, _, lanes, rep), (_, j, v) in zip(_SUBWORD_SIZES, stores):
            merged = (key[j] & ~lanes & pl.WORD) | v
            outcomes.append({"merged": merged, "whole": v * rep, "ignored": key[j]})
        match = "none"
        for b_name, b_word in outcomes[0].items():
            for h_name, h_word in outcomes[1].items():
                k = list(key)
                k[stores[0][1]], k[stores[1][1]] = b_word, h_word
                if aes256_ecb_encrypt_words(k, list(pt)) == ct:
                    match = f"byte:{b_name},half:{h_name}"
        self.chk.info(
            "BANK-SUBWORD",
            ct=[_h(w) for w in ct],
            match=match,
            irq_status=_h(self.poke.word(_W_SUBWORD)),
            key_ctrl=_h(self.poke.word(_W_SUBWORD + 1)),
            subword_writes=sub,
        )

    # ------------------------------------------------- step 9: all set

    async def _all_set(self) -> None:
        ops = [*_stage_msg_ops(self.plan), kp.sync(), self._poll_sk()]
        ops += _set_all_ops() + _state_ops(words=True)

        async def on_sync(_k: int) -> None:
            await self._encaps(3)

        r = await self._run(ops, on_sync=on_sync)
        self._need_delivery(r[4], "encapsulation 3")
        st = _decode_state(r[5 + pl.N_BANKS :])
        if st["vec"] != pl.ALL_BANKS or not st["sk_valid"] or not st["sk_irq"]:
            raise AssertionError(
                f"engine-reset setup: vector={_v(st['vec'])} sk_valid={st['sk_valid']} "
                f"sk_irq={st['sk_irq']}; the key-CSR leg needs the vector 0xff, the "
                "shared-key key_valid 1 and IRQ_STATUS 1"
            )
        self.state = st
        self.logger.info(
            "LOG reset_setup vector=%s sk_valid=%d sk_irq=%d sk_words_nonzero=%d",
            _v(st["vec"]),
            st["sk_valid"],
            st["sk_irq"],
            sum(1 for w in st["sk_words"] if w),
        )

    # ------------------------------------------- key CSR no-op writes

    async def _keycsr_noop(self) -> None:
        """Writes to the key CSRs that leave the key field as it is.

        Full word: a write of 1 to the shared-key KEY_CTRL with key_valid 1
        (``wzc``) and a write of 0 to IRQ_STATUS with the status 0 (``woclr``).
        Sub-word, byte lane 0 not strobed: IRQ_STATUS with the status 1,
        IRQ_ENABLE with the enable 0 and 1, every bank KEY_CTRL with key_valid
        1 and 0, and last the shared-key KEY_CTRL with key_valid 1. AXI4-Lite
        (IHI0022, "Write strobes") lets a subordinate use, ignore or reject
        strobes and no register text chooses, so bit 0 after each sub-word
        store is logged (``INFO-KEYCSR-SUBWORD``); the read-only reserved bits
        are graded on all 20 read-backs, whatever the store response.
        """
        rng = SepSeededRng(self.plan.seed ^ _KEYCSR_SALT)
        n = len(pl.SK_KEY)
        irq_st = _keycsr_store(rng, pl.SK_IRQ_STATUS, 1)
        en_st = [_keycsr_store(rng, pl.SK_IRQ_ENABLE, 1) for _ in range(2)]
        sk_st = _keycsr_store(rng, pl.SK_CTRL, 0)
        bank_st = {b.bit: [_keycsr_store(rng, b.ctrl, 1) for _ in range(2)] for b in pl.BANKS}
        issued = [irq_st, *en_st, sk_st, *(st for pair in bank_st.values() for st in pair)]
        self.logger.info(
            "DRAW keycsr stores=%s",
            [(f"+{a & 3}", size, f"0x{d:x}") for a, d, size in issued],
        )
        words = {a & ~3 for a, _, _ in issued}
        full_words = {pl.SK_CTRL, pl.SK_IRQ_STATUS}
        writes: list[tuple[int, int, int]] = []
        task = cocotb.start_soon(self._watch_writes(writes))
        r = await self._run(
            [
                kp.rd(pl.SK_CTRL),  # 0 control: 1
                kp.rdblk(pl.SK_KEY[0], n),  # 1 control: live words
                kp.wr(pl.SK_CTRL, pl.SK_VALID),  # 2 write of 1, key_valid 1
                kp.rd(pl.SK_CTRL),  # 3
                kp.rdblk(pl.SK_KEY[0], n),  # 4
                kp.rd(pl.SK_IRQ_STATUS),  # 5 control: 1
                kp.stb(*irq_st),  # 6 sub-word, data bit 0 = 1, status 1
                kp.rd(pl.SK_IRQ_STATUS),  # 7
                kp.wr(pl.SK_IRQ_STATUS, pl.SK_IRQ),  # 8
                kp.rd(pl.SK_IRQ_STATUS),  # 9 control: 0
                kp.wr(pl.SK_IRQ_STATUS, 0),  # 10 write of 0, status 0
                kp.rd(pl.SK_IRQ_STATUS),  # 11
                kp.rd(pl.SK_IRQ_ENABLE),  # 12 control: 0
                kp.stb(*en_st[0]),  # 13 sub-word, enable 0
                kp.rd(pl.SK_IRQ_ENABLE),  # 14
                kp.wr(pl.SK_IRQ_ENABLE, pl.SK_IRQ_EN),  # 15
                kp.rd(pl.SK_IRQ_ENABLE),  # 16 control: 1
                kp.stb(*en_st[1]),  # 17 sub-word, enable 1
                kp.rd(pl.SK_IRQ_ENABLE),  # 18
                kp.wr(pl.SK_IRQ_ENABLE, 0),  # 19
                kp.rd(pl.SK_IRQ_ENABLE),  # 20 control: 0
            ]
        )
        banks: dict[int, list[kp.PokeResult]] = {}

        def on_bank(bit: int):
            def fn(res):
                banks[bit] = res

            return fn

        items = []
        for b in pl.BANKS:
            at1, at0 = bank_st[b.bit]
            ops = [
                kp.rd(b.ctrl),  # 0 control: 1
                kp.stb(*at1),  # 1 key_valid 1
                kp.rd(b.ctrl),  # 2
                kp.wr(b.ctrl, 0),  # 3
                kp.rd(b.ctrl),  # 4 control: 0
                kp.stb(*at0),  # 5 key_valid 0
                kp.rd(b.ctrl),  # 6
                kp.wr(b.ctrl, b.valid_mask),  # 7
                kp.rd(b.ctrl),  # 8 control: 1
            ]
            items.append((ops, on_bank(b.bit)))
        await self._run_items(items)
        # Last, as it may consume the shared key: data bit 0 = 0, key_valid 1.
        sk = await self._run([kp.rd(pl.SK_CTRL), kp.stb(*sk_st), kp.rd(pl.SK_CTRL)])
        await ClockCycles(self.dut.clk_i, 2)
        task.cancel()
        seen = [(a, s) for a, s, _ in writes if a in words and s != 0xF]
        full_seen = [w for w in writes if w[0] in full_words and w[1] == 0xF]

        expect = sorted((a & ~3, _lanes(a, size)) for a, _, size in issued)
        self._control(
            "KEYCSR-SUBWORD",
            sorted(seen) == expect and all(s & 1 == 0 for _, s in expect),
            stores=len(expect),
            captured=len(seen),
            strobes=sorted({f"0x{s:x}" for _, s in seen}),
        )
        # Ops 2, 8 and 10: the write of 1 to KEY_CTRL, the W1C of IRQ_STATUS and
        # the write of 0 to IRQ_STATUS, each with strobes 0xf.
        expect_full = [
            (pl.SK_CTRL, 0xF, pl.SK_VALID),
            (pl.SK_IRQ_STATUS, 0xF, pl.SK_IRQ),
            (pl.SK_IRQ_STATUS, 0xF, 0),
        ]
        self._control(
            "KEYCSR-FULLWORD",
            full_seen == expect_full,
            captured=_wr_text(full_seen),
            expect=_wr_text(expect_full),
        )
        pre_words = tuple(r[1].data)
        self._control(
            "KEYCSR-SK-LIVE",
            bool(r[0].value & pl.SK_VALID) and any(pre_words) and _ok(r[0]) and _ok(r[1]),
            key_ctrl=_h(r[0].value),
            words_nonzero=sum(1 for w in pre_words if w),
        )
        # abr_wrapper_key.rdl:121-123,128: KEY_VALID is wzc, "write 1 has no
        # effect"; the KEY words clear only with KEY_VALID (:89-104).
        self._grade(
            "KEYCSR-SK-WZC-ONE",
            bool(r[3].value & pl.SK_VALID)
            and tuple(r[4].data) == pre_words
            and all(_ok(x) for x in r[2:5]),
            contract="key_manager/regs/abr_wrapper_key.rdl:121-123,128",
            key_ctrl=_h(r[3].value),
            words_sha=word_digest(r[4].data),
            expect_sha=word_digest(pre_words),
            diff_at=diff_words(r[4].data, pre_words),
            resp_ok=all(_ok(x) for x in r[2:5]),
        )
        self._control(
            "KEYCSR-SK-IRQ-LIVE",
            bool(r[5].value & pl.SK_IRQ)
            and not r[9].value & pl.SK_IRQ
            and all(_ok(x) for x in (r[5], r[8], r[9])),
            status_before=_h(r[5].value),
            status_after_w1c=_h(r[9].value),
        )
        # abr_wrapper_key.rdl:154,159: IRQ_STATUS.KEY_VALID is woclr, "write 1
        # to clear"; a write of 0 leaves it 0.
        self._grade(
            "KEYCSR-SK-W1C-ZERO",
            not r[11].value & pl.SK_IRQ and _ok(r[10]) and _ok(r[11]),
            contract="key_manager/regs/abr_wrapper_key.rdl:154,159",
            irq_status=_h(r[11].value),
            expect=_h(0),
            resp_ok=_ok(r[10]) and _ok(r[11]),
        )
        en = [r[i].value & pl.SK_IRQ_EN for i in (12, 16, 20)]
        state_ok = not en[0] and bool(en[1]) and not en[2]
        state_ok &= all(_ok(r[i]) for i in (12, 15, 16, 19, 20))
        state_ok &= bool(sk[0].value & pl.SK_VALID) and _ok(sk[0])
        for b in pl.BANKS:
            x = banks[b.bit]
            state_ok &= bool(x[0].value & b.valid_mask) and not x[4].value & b.valid_mask
            state_ok &= bool(x[8].value & b.valid_mask)
            state_ok &= all(_ok(x[i]) for i in (0, 3, 4, 7, 8))
        self._control(
            "KEYCSR-STATE",
            state_ok,
            irq_enable=[_h(v) for v in en],
            sk_key_ctrl_before_store=_h(sk[0].value),
            banks=["/".join(_v(banks[b.bit][i].value) for i in (0, 4, 8)) for b in pl.BANKS],
        )

        # (name, RDL write action, read before, store, store result, readback,
        # field mask, reserved mask). Write actions: abr_wrapper_key.rdl:159
        # (IRQ_STATUS woclr), :128 (KEY_CTRL wzc), :184 and
        # <engine>_wrapper_key.rdl:71 (sw = rw).
        sk_irq_en = (pl.SK_IRQ_EN, pl.SK_IRQ_EN_RSVD)
        rows = [
            ("sk_irq_status", "woclr", r[5], irq_st, r[6], r[7], pl.SK_IRQ, pl.SK_IRQ_RSVD),
            ("sk_irq_enable", "rw", r[12], en_st[0], r[13], r[14], *sk_irq_en),
            ("sk_irq_enable", "rw", r[16], en_st[1], r[17], r[18], *sk_irq_en),
        ]
        for b in pl.BANKS:
            x, (at1, at0) = banks[b.bit], bank_st[b.bit]
            masks = (b.valid_mask, pl.CTRL_RSVD[b.bit])
            rows.append((b.name, "rw", x[0], at1, x[1], x[2], *masks))
            rows.append((b.name, "rw", x[4], at0, x[5], x[6], *masks))
        rows.append(
            ("sk_key_ctrl", "wzc", sk[0], sk_st, sk[1], sk[2], pl.SK_VALID, pl.SK_CTRL_RSVD)
        )
        rsvd_bad, keep_bad, keep_n, keep_graded = [], [], 0, 0
        for name, onwrite, pre, (a, d, size), st, rb, field, rsvd in rows:
            before = pre.value & field
            bus = self.poke.bus_word(st)
            merged, whole = _keycsr_outcomes(onwrite, before, a, size, d, field, bus)
            got = rb.value & field
            keep = "two_values"
            if whole is None:
                keep = "w_data_unobserved"
                keep_bad.append(f"{name}:w_data=X")
            elif merged == whole:
                keep_n += 1
                keep = "graded" if _ok(st) else "not_graded_error_response"
                if keep == "graded":
                    keep_graded += 1
                    if got != merged or not _ok(pre) or not _ok(rb):
                        keep_bad.append(f"{name}:{int(bool(got))}")
            self.chk.info(
                "KEYCSR-SUBWORD",
                reg=name,
                before=int(bool(before)),
                after=int(bool(got)),
                offset=a & 3,
                size=size,
                data=f"0x{d:x}",
                w_data=_h(bus),
                lanes_merged=int(bool(merged)),
                whole_word="X" if whole is None else int(bool(whole)),
                store_resp=_resp(st),
                keep=keep,
                **({"chk": "CHK-KEYCSR-SUBWORD-KEEP"} if keep == "graded" else {}),
            )
            if rb.value & rsvd or not _ok(rb):
                rsvd_bad.append(f"{name}:{_h(rb.value)}")
        # Reserved bits are sw = r, reset 0 (sep_km_key_bank_register_rand_plan.py
        # CTRL_RSVD and SK_*_RSVD cite the RDL lines).
        self._grade(
            "KEYCSR-RSVD",
            len(rows) == 3 + 2 * pl.N_BANKS + 1 and not rsvd_bad,
            contract="key_manager/regs/<engine>_wrapper_key.rdl:78-84;"
            "abr_wrapper_key.rdl:77-83,132-138,163-169,189-195",
            reads=len(rows),
            expect_reads=3 + 2 * pl.N_BANKS + 1,
            bad=rsvd_bad or "none",
        )
        # IHI0022 AXI4-Lite "Write strobes": an OKAY store used the strobes or
        # wrote the whole word, the W data the tb write capture observed.
        keep_fields = dict(
            stores=keep_n,
            graded=keep_graded,
            not_graded_error=keep_n - keep_graded,
        )
        self._control("KEYCSR-SUBWORD-KEEP-REACH", keep_n >= 1, **keep_fields)
        if keep_n >= 1 and keep_graded == 0 and not keep_bad:
            self.chk.info("KEYCSR-SUBWORD-KEEP", reason="no_okay_store", **keep_fields)
            self.required_evidence = tuple(
                e for e in self.required_evidence if e != "CHK-KEYCSR-SUBWORD-KEEP"
            )
        else:
            self._grade(
                "KEYCSR-SUBWORD-KEEP",
                keep_n >= 1 and not keep_bad,
                contract="key_manager/regs/<engine>_wrapper_key.rdl:71,76;"
                "abr_wrapper_key.rdl:70,75,184,187;IHI0022 AXI4-Lite Write strobes",
                bad=keep_bad or "none",
                **keep_fields,
            )
        self.state = _decode_state(await self._run(_state_ops(words=True)))

    # ------------------------------------------------- unmapped KM address

    async def _unmapped(self) -> None:
        """CHK-KM-UNMAP-DECERR: a KM load and store where no KM window lies."""
        rng = SepSeededRng(self.random_seed() ^ _UNMAP_SALT)
        addr = _UNMAP_HI | rng.randrange(0, _UNMAP_SPAN, 4)
        wdata = rng.getrandbits(32)
        self.chk.info("KM-UNMAP-DRAW", addr=_h(addr), wdata=_h(wdata))
        res = await self._run([kp.rd(addr), kp.wr(addr, wdata)])
        wr_addr = self.rd(self.dut.km_axi_wr_addr_o)
        self._control("KM-UNMAP-REACH", wr_addr == addr, km_axi_wr_addr=_h(wr_addr), addr=_h(addr))
        exp_slv, exp_dec = 0, 1
        for op, r in (("load", res[0]), ("store", res[1])):
            f = r.flags[0]
            self._grade(
                "KM-UNMAP-DECERR",
                r.flags_known
                and f is not None
                and f.clean
                and (f.slv, f.dec) == (exp_slv, exp_dec),
                contract="trm/src/memory_map.adoc:90-92;key_manager/doc/index.adoc:63;"
                "key_manager/regs/gen/adoc/memory_map.adoc;key_manager/doc/architecture.adoc:685-689",
                op=op,
                addr=_h(addr),
                pre_clean=int(f is not None and f.clean),
                slv=f.slv if f else "none",
                dec=f.dec if f else "none",
                expect_slv=exp_slv,
                expect_dec=exp_dec,
            )
        self.chk.info("KM-UNMAP-RDATA", addr=_h(addr), rdata=_h(res[0].value), known=res[0].known)

    # ------------------------------------------------- step 10: engine resets

    async def _iso_read(self, eng: str) -> None:
        """CHK-KM-ISO-RD: a KM load from the engine's key bank while its key path is isolated."""
        path = f"km_{eng}"
        bit = 1 << ISO_BENCH.index(path)
        probe = self.dut.crypto_isolated_probe_o
        for _ in range(_ISO_BOUND):
            if self.rd(probe, bit, allow_unknown=True):
                break
            await RisingEdge(self.dut.clk_i)
        else:
            raise AssertionError(
                f"{path} isolate-complete did not read 1 within {_ISO_BOUND} clocks"
            )
        addr = next(b.ctrl for b in pl.BANKS if b.engine == eng)
        r = (await self._run([kp.rd(addr)]))[0]
        held = int(bool(self.rd(probe, bit, allow_unknown=True)))
        self._control("KM-ISO-RD-HELD", held == 1, eng=eng, path=path, isolated_after=held)
        exp = _ISO_DATA
        f = r.flags[0]
        self._grade(
            "KM-ISO-RD",
            r.known and f is not None and f.clean and (f.slv, f.dec) == (1, 0) and r.value == exp,
            contract="sep/doc/reset_controller.adoc:142-144,156;key_manager/doc/index.adoc:63",
            eng=eng,
            addr=_h(addr),
            rdata=_h(r.value),
            expect_rdata=_h(exp),
            pre_clean=int(f is not None and f.clean),
            slv=f.slv if f else "none",
            dec=f.dec if f else "none",
        )

    async def _hold_reset(self, eng: str) -> str:
        probe = pl.ISO_PROBE.get(eng)
        if probe is None:
            await ClockCycles(self.dut.clk_i, _HOLD_CLKS)
            return f"hold={_HOLD_CLKS}"
        sig = getattr(self.dut, probe)
        for k in range(_ISO_BOUND):
            await RisingEdge(self.dut.clk_i)
            if self.rd(sig, allow_unknown=True) == 1:
                await ClockCycles(self.dut.clk_i, _ISO_EXTRA_CLKS)
                return f"isolated_after={k + 1}"
        raise AssertionError(f"{probe} did not read isolated within {_ISO_BOUND} clocks")

    async def _rearm(self, eng: str) -> dict:
        """Set key_valid of every bank (and redeliver the ABR shared key when it is
        not held) right before the reset of ``eng``; return the state read after."""
        ops = _set_all_ops()
        prior = self.state
        redeliver = eng == "abr" and not (prior["sk_valid"] and any(prior["sk_words"]))
        on_sync = None
        if redeliver:
            ops += _stage_msg_ops(self.plan)
        n_wr = len(ops)
        if redeliver:
            ops += [kp.sync(), self._poll_sk()]

            async def on_sync(_k: int) -> None:
                await self._encaps(4)

        r = await self._run(ops + _state_ops(words=True), on_sync=on_sync)
        if redeliver:
            self._need_delivery(r[len(ops) - 1], "encapsulation before the ABR reset")
        state = _decode_state(r[len(ops) :])
        state["rearm_ok"] = all(_ok(x) for x in r[:n_wr])
        state["redelivered"] = int(redeliver)
        return state

    async def _engine_resets(self) -> None:
        for eng in self.plan.engine_order:
            prior = self.state
            before = await self._rearm(eng)
            await self.poke.prepare_reset()
            await self.swrst.park(eng)
            how = await self._hold_reset(eng)
            await self._iso_read(eng)
            await self.swrst.release(eng)
            await ClockCycles(self.dut.clk_i, _SETTLE_CLKS)
            after = _decode_state(await self._run(_state_ops(words=True)))
            own = pl.ENGINE_BANKS[eng]
            abr = eng == "abr"
            own_cleared = (after["vec"] & own) == 0
            sk_cleared = not after["sk_valid"] and not any(after["sk_words"])
            self._control(
                "BANK-RST-LIVE",
                before["vec"] == pl.ALL_BANKS
                and before["ok"]
                and before["rearm_ok"]
                and (not abr or (before["sk_valid"] and any(before["sk_words"]))),
                eng=eng,
                before=_v(before["vec"]),
                own=_v(own),
                rearm_ok=before["rearm_ok"],
                sk_valid_before=before["sk_valid"] if abr else "not_graded",
                sk_words_nonzero_before=sum(1 for w in before["sk_words"] if w)
                if abr
                else "not_graded",
            )
            self._grade(
                "BANK-RST",
                own_cleared and (not abr or sk_cleared) and after["ok"],
                contract="sep/doc/reset_controller.adoc:133-134,"
                "key_manager/regs/aes_wrapper_key.rdl:75,key_manager/regs/abr_wrapper_key.rdl:103,129",
                eng=eng,
                sw_reset_n_bit=SW_RESET_N_BIT[eng],
                after=_v(after["vec"]),
                own_valid_after=_v(after["vec"] & own),
                expect_own_valid=_v(0),
                sk_valid=after["sk_valid"] if abr else "not_graded",
                sk_words_nonzero=sum(1 for w in after["sk_words"] if w) if abr else "not_graded",
                resp_ok=after["ok"],
                how=how,
            )
            # The gated_rst_ni bit of an engine resets that engine's wrapper only
            # (hw/sys/sep/doc/reset_controller.adoc:133-134).
            others = pl.ALL_BANKS & ~own
            self._grade(
                "BANK-RST-OTHERS",
                (after["vec"] & others) == others and after["ok"],
                contract="sep/doc/reset_controller.adoc:133-134",
                eng=eng,
                before=_v(before["vec"]),
                after=_v(after["vec"]),
                others_after=_v(after["vec"] & others),
                expect_others=_v(others),
                resp_ok=after["ok"],
            )
            self.chk.info(
                "BANK-RST",
                eng=eng,
                own_before_rearm=_v(prior["vec"] & own),
                sk_valid_before_rearm=prior["sk_valid"],
                sk_redelivered=before["redelivered"],
                sk_valid=after["sk_valid"],
                sk_irq=after["sk_irq"],
                sk_words_zero=not any(after["sk_words"]),
            )
            self.state = after

    # ------------------------------------------------- step 11: KM PARK

    async def _park(self) -> None:
        r = await self._run(_set_all_ops() + _ctrl_ops())
        before = _bank_vec(r[pl.N_BANKS :])
        self._control(
            "KM-PARK-LIVE",
            before == pl.ALL_BANKS and all(_ok(x) for x in r),
            before=_v(before),
            expect=_v(pl.ALL_BANKS),
            resp_ok=all(_ok(x) for x in r),
        )
        await self.poke.prepare_reset()
        # The SEP mailbox FIFO keeps its words across a warm reset and the
        # image reads a leftover word as a list header: start the reset empty.
        await self.poke.mbox.flush()
        state_before = self.poke.state()
        await self.swrst.park("km")
        held = await self.swrst.read_back()
        await ClockCycles(self.dut.clk_i, _PARK_HOLD_CLKS)
        await self.swrst.release("km")
        boot_wait = await self.poke.wait_boot()
        km_held = (held >> SW_RESET_N_BIT["km"]) & 1 == 0
        self._control(
            "KM-PARK-REBOOT",
            km_held and state_before is not None and state_before[0] != kp.ST_BOOT,
            sw_reset_n_held=f"0x{held:08x}",
            state_before="none"
            if state_before is None
            else kp.STATE_NAMES.get(state_before[0], hex(state_before[0])),
            boot_wait_clks=boot_wait,
        )
        after = _decode_state(await self._run(_state_ops(words=False)))
        # POKE image: no boot shred runs. The KM warm reset does not list the engine
        # banks (hw/ip/key_manager/doc/architecture.adoc:155-173,
        # hw/sys/sep/doc/reset_controller.adoc:187-191); only a rising edge of
        # wipe_state_i or a CPU trap clears them (architecture.adoc:513-519).
        self._grade(
            "KM-PARK",
            after["vec"] == before and after["ok"],
            contract="key_manager/doc/architecture.adoc:155-173,513-519;"
            "sep/doc/reset_controller.adoc:187-191",
            image="km_rom_poke",
            before=_v(before),
            after=_v(after["vec"]),
            resp_ok=after["ok"],
        )
        self.chk.info("KM-PARK", sk_valid=after["sk_valid"], sk_irq=after["sk_irq"])
