// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Check program and read targets against field locks, lifecycle-state rules, and RMA token checks.
//
// HAS_LC_STATE distinguishes SEP (lifecycle field present) from SMC.
// LC_STATE_BIT_POSITION and TOKEN_MATCH_CODE locate and encode token checks; the SIP and
// chiplet token bit addresses are LC_STATE_BIT_POSITION+1 and +2.
//
// The program and read interfaces sample the lock and secure-TM status when firmware starts a
// command and refuse a blocked start without issuing it; a command already issued completes.
//
// When SUPPLEMENTARY_FIELDS is non-zero, targets at or above SUPPLEMENTARY_BIT_BASE use the supplementary field
// map, at byte offsets from that base, against supplementary_locks_i; targets below it use the harness
// field map and locks_i. The full bit address selects the table, so no supplementary target aliases a
// harness field.
//
// - efuse_err_o sets on a lock-refused start and sticks until error_clear_i.
// - Lock and secure-TM status are exported.

module efuse_guard #(
  parameter int unsigned EFUSE_FIELDS     = 1,  // eFuse field-map entry count.
  parameter int unsigned EFUSE_ADDR_WIDTH = 12,  // eFuse byte-address width.
  parameter int unsigned LOCK_VECTOR_BITS = 2 * (EFUSE_FIELDS - 1),  // Harness lock bits on locks_i.
  parameter int unsigned SUPPLEMENTARY_FIELDS = 0,  // Supplementary field-map entry count; 0 disables the
                                                    // supplementary lookup.
  parameter int unsigned SUPPLEMENTARY_BIT_BASE = 0,  // Fuse bit address of the first supplementary fuse.

  parameter bit HAS_LC_STATE = 1'b0,    // Set for SEP: exempts harness index 0 from locks and gates
                                        // the RMA token bits on token matches; clear for SMC.
  parameter int unsigned LC_STATE_BIT_POSITION = 0,  // Bit address of the lifecycle-state field.

  parameter logic [5:0] TOKEN_MATCH_CODE = 6'b010101,  // Token-match status code that permits
                                                       // programming the corresponding RMA token
                                                       // bit.

  parameter type efuse_addr_t = logic,  // Fuse bit-address type.
  parameter type efuse_data_t = logic [31:0],  // Fuse data-word type; declared but not used in this
                                               // module.

  localparam type efuse_byte_addr_t = logic [EFUSE_ADDR_WIDTH-1:0],  // Fuse byte-address type.
  localparam int unsigned NumSupplementaryRules = SUPPLEMENTARY_FIELDS > 0 ? SUPPLEMENTARY_FIELDS : 1,  // Supplementary field-map
                                                                                                        // port width.
  localparam efuse_addr_t SipTokenBitAddr = efuse_addr_t'(LC_STATE_BIT_POSITION + 1),  // Bit address of the RMA SiP token bit.
  localparam efuse_addr_t ChipletTokenBitAddr = efuse_addr_t'(LC_STATE_BIT_POSITION + 2)  // Bit address of the RMA chiplet token bit.
) (
  input logic clk_i,                    // System clock.
  input logic rst_ni,                   // Active-low synchronous reset; clears efuse_err_o.
  input logic secure_tm_i,              // Secure test mode, active-high; blocks every start
                                        // without raising the error.

  input efuse_pkg::rule_t [EFUSE_FIELDS-1:0] efuse_field_map_i,  // Per-field byte ranges and lock
                                                                 // indices used to find the lock
                                                                 // bits for a harness target.
  input efuse_pkg::rule_t [NumSupplementaryRules-1:0] supplementary_field_map_i,  // Per-region byte ranges, from
                                                                                  // SUPPLEMENTARY_BIT_BASE, and lock
                                                                                  // indices for a supplementary target;
                                                                                  // unused when SUPPLEMENTARY_FIELDS is 0.

  input logic [5:0] rma_sip_token_match_i,  // RMA SiP token-match status code from token
                                            // processing.
  input logic [5:0] rma_chiplet_token_match_i,  // RMA chiplet token-match status code from token
                                                // processing.
  input logic [1:0] sensed_rma_sip_diff_i,  // LC_STATE bit 1 as sensed, {diff_n, diff_p}; the chiplet
                                            // token bit needs it set.

  output logic efuse_err_o,             // Sticky error set when a program or read start is refused
                                        // by a lock or, for a program, by a missing RMA token match
                                        // or, for the chiplet token bit, by LC_STATE bit 1 not
                                        // sensed; not set by secure test mode.
  input  logic error_clear_i,           // Clears the sticky error; a same-cycle new error takes
                                        // priority.

  input logic [LOCK_VECTOR_BITS-1:0] locks_i,  // Harness lock bits: write lock at 2n, read lock
                                               // at 2n+1 for lock index n.
  input logic [efuse_pkg::SupplementaryLockBits-1:0] supplementary_locks_i,  // SUPPLEMENTARY_LOCKS, in the same
                                                                             // layout as locks_i.
  input efuse_addr_t program_target_addr_i,  // Fuse bit address a program start would target.
  input efuse_addr_t read_target_addr_i,  // Fuse bit address a read start would target.
  input logic program_blocked_i,        // One-cycle pulse: a lock refused a program start.
  input logic read_blocked_i,           // One-cycle pulse: a lock refused a read start.

  output logic is_read_locked_o,        // High when the read target address falls in a read-locked
                                        // field.
  output logic is_program_locked_o,     // High when the program target address is write locked, is
                                        // an RMA token bit without a token match, or is the chiplet
                                        // token bit without sensed LC_STATE bit 1.
  output logic secure_tm_blocked_o      // High while secure test mode blocks fuse command starts.
);

  `include "prim_assert.sv"
  `include "ocah_assert.svh"

  // Bounds every mapped idx for the entry_locked lookups, which skip idx '1.
  function automatic logic field_map_idx_in_range();
    logic in_range;
    in_range = 1'b1;
    for (int unsigned i = 0; i < EFUSE_FIELDS; i++) begin
      if ((efuse_field_map_i[i].idx != '1) &&
          (int'(efuse_field_map_i[i].idx) >= int'(LOCK_VECTOR_BITS / 2))) begin
        in_range = 1'b0;
      end
    end
    for (int i = 0; i < int'(SUPPLEMENTARY_FIELDS); i++) begin
      if ((supplementary_field_map_i[i].idx != '1) &&
          (int'(supplementary_field_map_i[i].idx) >= int'(efuse_pkg::SupplementaryLockBits / 2))) begin
        in_range = 1'b0;
      end
    end
    return in_range;
  endfunction

  `OCAH_OT_ASSERT_INIT_NET(EfuseFieldMapIdxInRange_A, field_map_idx_in_range())

  logic is_program_locked;
  logic is_read_locked;
  logic [efuse_pkg::EfuseFieldMapIdxWidth-1:0] rd_index, wr_index;
  efuse_pkg::rule_t rd_rule, wr_rule;
  logic rd_is_supplementary, wr_is_supplementary;
  logic token_write_lock;
  logic field_write_lock;
  logic field_read_lock;
  logic sensed_rma_sip_level, sensed_rma_sip_sigint, sensed_rma_sip;

  prim_diff_decode_multi #(
    .WIDTH(1)
  ) u_sensed_rma_sip_dec (
    .clk_i,
    .rst_ni,
    .data_i  (sensed_rma_sip_diff_i),
    .data_o  (sensed_rma_sip_level),
    .sigint_o(sensed_rma_sip_sigint)
  );

  // A broken pair reads as clear.
  assign sensed_rma_sip = sensed_rma_sip_level && !sensed_rma_sip_sigint;

  // If read or write is from programming interface or read interface
  always_comb begin
    rd_is_supplementary = (SUPPLEMENTARY_FIELDS > 0) && (read_target_addr_i >= efuse_addr_t'(SUPPLEMENTARY_BIT_BASE));
    wr_is_supplementary = (SUPPLEMENTARY_FIELDS > 0) && (program_target_addr_i >= efuse_addr_t'(SUPPLEMENTARY_BIT_BASE));

    rd_rule = find_efuse_field_rule(efuse_byte_addr_t'(read_target_addr_i >> 3)); // >> 3 bit addr --> byte addr
    wr_rule = find_efuse_field_rule(efuse_byte_addr_t'(program_target_addr_i >> 3));
    rd_index = rd_is_supplementary ? find_supplementary_field_index(read_target_addr_i) : rd_rule.idx;
    wr_index = wr_is_supplementary ? find_supplementary_field_index(program_target_addr_i) : wr_rule.idx;

    token_write_lock = 1'b0;

    // RMA token bits are writable only with a token match.
    if (HAS_LC_STATE) begin
      // If we are trying to program the SiP token bit but we don't have a token match, block it
      if ((program_target_addr_i == SipTokenBitAddr) && (rma_sip_token_match_i != TOKEN_MATCH_CODE)) begin
        token_write_lock = 1'b1;
      end
      else if ((program_target_addr_i == ChipletTokenBitAddr) &&
               ((rma_chiplet_token_match_i != TOKEN_MATCH_CODE) || !sensed_rma_sip)) begin
        // The chiplet token bit also needs bit 1 in the fuses, not just in the shadow.
        token_write_lock = 1'b1;
      end
    end

    // SEP's LC_STATE field (harness index 0) is exempt from its own read and write locks, so the
    // program and read interfaces can always reach it; every other target uses its lock pair.
    // Every lock mode's write lock blocks programming; only LOCK_PAIR_FUSE has a read lock.
    field_write_lock =
        (HAS_LC_STATE && !wr_is_supplementary && (wr_index == '0)) ? 1'b0 :
        entry_locked(wr_is_supplementary, wr_index, 1'b0);
    field_read_lock =
        (HAS_LC_STATE && !rd_is_supplementary && (rd_index == '0)) ? 1'b0 :
        (!rd_is_supplementary && (rd_rule.lock_mode != efuse_pkg::LOCK_PAIR_FUSE)) ? 1'b0 :
        entry_locked(rd_is_supplementary, rd_index, 1'b1);

    is_program_locked = field_write_lock || token_write_lock;
    is_read_locked = field_read_lock;
  end

  logic err;

  assign is_program_locked_o = is_program_locked;
  assign is_read_locked_o = is_read_locked;
  assign secure_tm_blocked_o = secure_tm_i;

  always_ff @(posedge clk_i) begin
    if (!rst_ni) begin
      err <= 1'b0;
    end else begin
      if (program_blocked_i || read_blocked_i) begin
        err <= 1'b1;
      end else if (error_clear_i) begin
        err <= 1'b0;
      end
    end
  end

  assign efuse_err_o = err;

  // An unmapped address gets idx '1 (all-ones), like the lock meta-field; both are excluded
  // from hardware lock checks.
  function automatic efuse_pkg::rule_t find_efuse_field_rule(efuse_byte_addr_t address);
    for (int i = 0; i < EFUSE_FIELDS; i = i + 1) begin
      if (address >= efuse_byte_addr_t'(efuse_field_map_i[i].start_addr) && address <= efuse_byte_addr_t'(efuse_field_map_i[i].end_addr)) begin
        return efuse_field_map_i[i];
      end
    end
    return '{lock_mode: efuse_pkg::LOCK_PAIR_FUSE, idx: '1, lock: '0, start_addr: '0, end_addr: '0};
  endfunction

  // Returns '1 for an unused entry or any address outside the supplementary regions.
  //
  // address is a fuse BIT address and the supplementary field map holds BYTE offsets from
  // SUPPLEMENTARY_BIT_BASE, hence the subtraction and >> 3. For example, with the SMC's
  // SUPPLEMENTARY_BIT_BASE of 2048 and the reference tops' regions ending at words 64, 96 and 128,
  // a command to fuse bit 4098:
  //   bit address                  4098
  //   minus SUPPLEMENTARY_BIT_BASE       bit offset 2050
  //   >> 3                         byte offset 256 (0x100)
  //   rule lookup                  region 1, bytes 0x100-0x17F (sensor trims)
  // returns idx 1, so SUPPLEMENTARY_LOCKS bits 2 (write) and 3 (read) govern it.
  function automatic logic [efuse_pkg::EfuseFieldMapIdxWidth-1:0] find_supplementary_field_index(
      efuse_addr_t address);
    efuse_addr_t offset;
    offset = efuse_addr_t'((address - efuse_addr_t'(SUPPLEMENTARY_BIT_BASE)) >> 3);
    for (int i = 0; i < NumSupplementaryRules; i = i + 1) begin
      if (offset >= efuse_addr_t'(supplementary_field_map_i[i].start_addr) &&
          offset <= efuse_addr_t'(supplementary_field_map_i[i].end_addr)) begin
        return supplementary_field_map_i[i].idx;
      end
    end
    return '1;
  endfunction

  // Lock of a map entry: the write lock at bit 2*index of its lock vector, the read lock at
  // 2*index+1. idx '1 has no lock. An idx with no lock pair in its vector comes from a malformed
  // field map and reads as locked.
  function automatic logic entry_locked(
      logic supplementary, logic [efuse_pkg::EfuseFieldMapIdxWidth-1:0] index, logic read);
    if (index == '1) return 1'b0;
    if (supplementary) begin
      if (int'(index) >= int'(efuse_pkg::SupplementaryLockBits / 2)) return 1'b1;
      return supplementary_locks_i[index*2+int'(read)];
    end
    if (int'(index) >= int'(LOCK_VECTOR_BITS / 2)) return 1'b1;
    return locks_i[index*2+int'(read)];
  endfunction

endmodule
