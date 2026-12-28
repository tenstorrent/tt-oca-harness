// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_efuse_token_sha_props to efuse_token_digest_sha256
// (hw/ip/efuse/rtl/efuse_token_digest_sha256.sv), the formal top. The claim reads only the module's
// own logic and its inputs, so the proof covers each instance in the eFuse token processing.

bind efuse_token_digest_sha256 sep_efuse_token_sha_props u_sep_efuse_token_sha_props (
  .clk_i         (clk_i),
  .rst_ni        (rst_ni),
  .feeder_idle_i (state_q == ST_IDLE),
  .idle_i        (idle),
  .hash_done_i   (hash_done)
);
