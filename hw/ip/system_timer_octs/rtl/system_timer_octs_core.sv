// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Run the OCTS credit-based primary/secondary timer counter.
//
// Primary emits sync and credit; secondary consumes them and may step by
// timer_cnt_step_i.
// A primary loads the preset on its first reg_start_i after reset, ignores later ones, and
// counts up by one per cycle. It pulses timer_cnt_credit_o every reg_credit_val_i cycles. It
// pulses timer_sync_load_o on that start, and when its count reaches the preset captured on
// reg_preset_commit_i, once per capture; a match does not reload the count. The two pulses are
// independent and can overlap.
// A secondary ignores reg_start_i and loads the preset on a sync pulse. It then adds
// timer_cnt_step_i each cycle until the steps since the last pulse reach reg_credit_val_i;
// the last step adds only the credits left.
// On each credit pulse it jumps to the expected count, which grows by reg_credit_val_i per
// pulse. After a load it ignores sync pulses until reset or reg_resync_i, and it ignores
// credit pulses for reg_load_guard_i cycles. Inbound pulses are synchronized into clk_i and
// edge detected.
// Once started, the timer runs until reset.
// Register ports are bus-agnostic.
// credit_expired_o counts clk_i cycles a secondary spends without credits and clears on an
// accepted credit or sync pulse or on credit_expired_clr_i.
// timer_cnt_step_i, reg_resync_i, reg_load_guard_i, reg_synced_o and credit_expired_* apply
// in secondary mode only; reg_preset_commit_i applies in primary mode only.

`include "ocah_registers.svh"

module system_timer_octs_core
    import system_timer_octs_pkg::DataWidth;

    `include "prim_assert.sv"
(
    input  logic                  clk_i,                    // System clock.
    input  logic                  rst_ni,                   // Async reset, active-low.

    input  logic                  is_primary_i,             // Runtime primary/secondary mode
                                                            // select; 1 selects primary.

    input  logic                  reg_start_i,              // Software start pulse; loads the preset
                                                            // and emits timer_sync_load_o. Ignored
                                                            // in secondary mode and once the timer
                                                            // has started.
    input  logic                  reg_resync_i,             // Software resync pulse; clears
                                                            // reg_synced_o so the next sync pulse
                                                            // loads the preset. Ignored in primary
                                                            // mode.
    input  logic [7:0]            reg_credit_val_i,         // Credit period in cycles for a primary
                                                            // and count advance per credit pulse
                                                            // for a secondary; must exceed the
                                                            // pulse width.
    input  logic [DataWidth-1:0]  reg_preset_lo_i,          // Preset count low half.
    input  logic [DataWidth-1:0]  reg_preset_hi_i,          // Preset count high half.
    input  logic                  reg_preset_commit_i,      // Capture the preset that a running
                                                            // primary compares its count against
                                                            // to pulse timer_sync_load_o, once per
                                                            // capture.
    input  logic [7:0]            reg_pulse_width_i,        // Sync/credit pulse width in clk_i
                                                            // cycles; zero acts as one.
    input  logic [7:0]            reg_load_guard_i,         // clk_i cycles after a secondary loads
                                                            // on a sync pulse in which it drops
                                                            // credit pulses.

    output logic                  reg_mode_o,               // Reports mode: 0 for primary, 1 for
                                                            // secondary.
    output logic                  reg_running_o,            // Timer is started and its count is
                                                            // nonzero.
    output logic                  reg_synced_o,             // Secondary has loaded its preset from
                                                            // a sync pulse and ignores further
                                                            // ones. Low in primary mode.
    output logic [DataWidth-1:0] reg_count_lo_o,            // Count low half.
    output logic [DataWidth-1:0] reg_count_hi_o,            // Count high half.

    input  logic                  timer_sync_load_i,        // Inbound sync-load pulse; ignored in
                                                            // primary mode and while reg_synced_o
                                                            // is high.
    input  logic                  timer_cnt_credit_i,       // Inbound credit pulse; ignored in
                                                            // primary mode.
    output logic                  timer_sync_load_o,        // Outbound sync-load pulse; low in
                                                            // secondary mode.
    output logic                  timer_cnt_credit_o,       // Outbound credit pulse; low in
                                                            // secondary mode.

    input  logic [7:0]            timer_cnt_step_i,         // Secondary count increment per clk_i
                                                            // cycle while credits remain.

    input  logic                  credit_expired_clr_i,     // Clear the credit-expired counter.
    output logic [31:0]           credit_expired_o,         // Secondary clk_i cycles without
                                                            // credits since the last accepted
                                                            // credit or sync pulse.

    output logic [63:0]           timer_count_o,            // Live 64-bit timer count.

    output logic [8:0]            cur_credits_debug_o,      // Secondary steps consumed since the
                                                            // last accepted credit or sync pulse.
    output logic                  credits_left_debug_o,     // High while cur_credits_debug_o is
                                                            // below reg_credit_val_i.
    output logic [1:0]            pulse_state_debug_o       // Outbound pulse generators: bit 0 is
                                                            // high during a sync-load pulse, bit 1
                                                            // during a credit pulse.
);

    /////////////////////////
    // Signal Declarations //
    /////////////////////////

    // Register enable signals
    logic                      enable;
    logic                      primary_start;

    // Timer preset signals
    logic [63:0]               timer_preset;
    logic [63:0]               match_preset_q;
    logic                      match_armed_q;
    logic                      preset_match;

    // Internal signals
    logic [63:0]               timer_count_q, timer_count_d;
    logic [7:0]                credit_counter_q, credit_counter_d;
    logic [63:0]               expected_count_q, expected_count_d;
    logic                      credit_gen_pulse;

    // Synchronized input signals (from edge detectors)
    logic                      timer_sync_load_sync_posedge_raw;
    logic                      timer_cnt_credit_sync_posedge_raw;
    logic                      timer_sync_load_sync_posedge;
    logic                      timer_cnt_credit_sync_posedge;

    // Inbound pulse qualification (SECONDARY only)
    logic                      in_sync_q;
    logic [7:0]                load_guard_cnt_q, load_guard_cnt_d;
    logic                      sync_load_accept;
    logic                      credit_accept;

    // Credit counter signals (SECONDARY only)
    logic [8:0]                cur_credits; // 9 bits to handle the case where cur_credits = reg_credit_val_i
    logic                      credits_left;
    logic [7:0]                credits_avail;
    logic [7:0]                credit_step;

    assign credits_left = (cur_credits < {1'b0, reg_credit_val_i});

    // A step larger than the credits left takes only those, so a credit pulse never moves the
    // count back. credits_avail is meaningful only while credits_left is high.
    assign credits_avail = reg_credit_val_i - cur_credits[7:0];
    assign credit_step   = (timer_cnt_step_i < credits_avail) ? timer_cnt_step_i : credits_avail;

    // Carry-select adder outputs
    logic [63:0]               timer_count_plus_one;
    logic [63:0]               expected_count_plus_credit;
    logic [63:0]               timer_count_plus_step;

    // Pulse generation signals
    logic                       sync_load_trigger;
    logic                       sync_pulse_q;
    logic [7:0]                 sync_pulse_counter;
    logic                       credit_pulse_q;
    logic [7:0]                 credit_pulse_counter;

    /////////////////////////////////////////
    // CDC Synchronization and Pulse Logic //
    /////////////////////////////////////////

    // First flop the inputs to the edge detectors to ensure they are stable when sampled.
    logic timer_sync_load_flopped;
    logic timer_cnt_credit_flopped;
    `OCAH_FF(timer_sync_load_flopped, timer_sync_load_i, 1'b0, clk_i, rst_ni)
    `OCAH_FF(timer_cnt_credit_flopped, timer_cnt_credit_i, 1'b0, clk_i, rst_ni)

    // A secondary has no path to the preset other than a sync-load pulse, so enabling it any
    // other way leaves it counting from zero. A primary takes only its first START after reset:
    // a later one would move its count, and synchronized secondaries ignore the pulse.
    assign primary_start = is_primary_i & reg_start_i & ~enable;

    `OCAH_FF(enable, enable | primary_start | sync_load_accept, 1'b0, clk_i, rst_ni)

    // Always instantiate edge detectors (can't conditionally instantiate at runtime)
    prim_edge_detector u_sync_load_detector (
        .clk_i              (clk_i),
        .rst_ni             (rst_ni),
        .d_i                (timer_sync_load_flopped),
        .q_sync_o           (),
        .q_posedge_pulse_o  (timer_sync_load_sync_posedge_raw),
        .q_negedge_pulse_o  ()
    );

    prim_edge_detector u_credit_cnt_detector (
        .clk_i              (clk_i),
        .rst_ni             (rst_ni),
        .d_i                (timer_cnt_credit_flopped),
        .q_sync_o           (),
        .q_posedge_pulse_o  (timer_cnt_credit_sync_posedge_raw),
        .q_negedge_pulse_o  ()
    );

    // Gate outputs when in primary mode (primary doesn't use these sync signals)
    assign timer_sync_load_sync_posedge  = is_primary_i ? 1'b0 : timer_sync_load_sync_posedge_raw;
    assign timer_cnt_credit_sync_posedge = is_primary_i ? 1'b0 : timer_cnt_credit_sync_posedge_raw;

    assign sync_load_accept = timer_sync_load_sync_posedge & ~in_sync_q;

    `OCAH_FF(in_sync_q, ~is_primary_i & ((in_sync_q & ~reg_resync_i) | sync_load_accept), 1'b0,
             clk_i, rst_ni)

    // A primary raises a credit pulse together with a sync pulse on a credit boundary. Nothing
    // requires the two to reach a secondary in the same cycle, and the synchronizers can move
    // either edge by a cycle. A secondary that takes the load drops credit edges in the load
    // cycle and for the next reg_load_guard_i cycles. Software sizes that window so the credit
    // pulse falls clearly inside or outside it.
    always_comb begin
        load_guard_cnt_d = load_guard_cnt_q;

        if (sync_load_accept) begin
            load_guard_cnt_d = reg_load_guard_i;
        end else if (load_guard_cnt_q != 8'h0) begin
            load_guard_cnt_d = load_guard_cnt_q - 8'h1;
        end
    end

    `OCAH_FF(load_guard_cnt_q, load_guard_cnt_d, 8'h0, clk_i, rst_ni)

    assign credit_accept = timer_cnt_credit_sync_posedge & ~sync_load_accept &
                           (load_guard_cnt_q == 8'h0);

    ///////////////////////////
    // Carry-Select Adders   //
    ///////////////////////////

    // Carry-select adder for timer_count + 1 (PRIMARY mode)
    prim_carry_select_adder #(
        .DATA_WIDTH(64),
        .NUM_CHUNKS(2)
    ) u_adder_timer_inc (
        .a_i   (timer_count_q),
        .b_i   (64'h1),
        .sum_o (timer_count_plus_one),
        .c_o   ()  // unused
    );

    // Carry-select adder for expected_count + credit_val (SECONDARY mode)
    prim_carry_select_adder #(
        .DATA_WIDTH(64),
        .NUM_CHUNKS(2)
    ) u_adder_expected_credit (
        .a_i   (expected_count_q),
        .b_i   ({56'h0, reg_credit_val_i}),
        .sum_o (expected_count_plus_credit),
        .c_o   ()  // unused
    );

    // Carry-select adder for timer_count + step (SECONDARY mode)
    prim_carry_select_adder #(
        .DATA_WIDTH(64),
        .NUM_CHUNKS(2)
    ) u_adder_timer_step (
        .a_i   (timer_count_q),
        .b_i   ({56'h0, credit_step}),
        .sum_o (timer_count_plus_step),
        .c_o   ()  // unused
    );

    //////////////////////////////
    // Main Timer Counter Logic //
    //////////////////////////////

    assign timer_preset = {reg_preset_hi_i, reg_preset_lo_i};

    // Software writes the preset one half at a time. The match uses a copy taken after the
    // high half is written, so it never sees a half-written preset.
    `OCAH_FFL(match_preset_q, timer_preset, reg_preset_commit_i, 64'h0, clk_i, rst_ni)

    always_comb begin
        timer_count_d = timer_count_q;

        if (~enable && ~primary_start && ~sync_load_accept) begin
            timer_count_d = 64'b0;
        end else if (is_primary_i) begin
            if (primary_start) begin
                timer_count_d = timer_preset;
            end else begin
                timer_count_d = timer_count_plus_one;
            end
        end else begin
            if (sync_load_accept) begin
                timer_count_d = timer_preset;
            end else if (credit_accept) begin
                timer_count_d = expected_count_plus_credit;
            end else if (credits_left) begin
                timer_count_d = timer_count_plus_step;
            end
        end
    end

    `OCAH_FF(timer_count_q, timer_count_d, 64'h0, clk_i, rst_ni)

    ////////////////////////
    // PRIMARY Mode Logic //
    ////////////////////////

    always_comb begin
        credit_counter_d = credit_counter_q;

        if (is_primary_i) begin
            // PRIMARY logic
            if (~enable) begin
                credit_counter_d = 8'h0;
            end else begin
                if (credit_counter_q >= (reg_credit_val_i - 1)) begin
                    credit_counter_d = 8'h0;
                end else begin
                    credit_counter_d = credit_counter_q + 8'h1;
                end
            end
        end else begin
            // SECONDARY: hold at 0
            credit_counter_d = 8'h0;
        end
    end

    `OCAH_FF(credit_counter_q, credit_counter_d, 8'h0, clk_i, rst_ni)

    assign credit_gen_pulse = is_primary_i && enable && (credit_counter_q == (reg_credit_val_i - 1));

    `OCAH_OT_ASSERT(CreditCounterValid_A, credit_counter_q <= reg_credit_val_i) // Credit counter should never exceed credit value

    //////////////////////////
    // SECONDARY Mode Logic //
    //////////////////////////

    always_comb begin
        expected_count_d = expected_count_q;

        if (~is_primary_i) begin
            // SECONDARY logic
            // Before the first load there is no count for a credit to advance.
            if (sync_load_accept) begin
                expected_count_d = timer_preset;
            end else if (credit_accept && enable) begin
                expected_count_d = expected_count_plus_credit;
            end
        end else begin
            // PRIMARY: hold at 0
            expected_count_d = 64'h0;
        end
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin
        if (~rst_ni) begin
            expected_count_q <= 64'h0;
            cur_credits      <= 8'h0;
            credit_expired_o <= 32'h0;
        end else if (is_primary_i) begin
            // PRIMARY: hold at 0
            expected_count_q <= 64'h0;
            cur_credits      <= 8'h0;
            credit_expired_o <= 32'h0;
        end else begin
            // SECONDARY logic
            expected_count_q <= expected_count_d;
            if (credit_accept | sync_load_accept) begin
                cur_credits <= 8'h0;
            end else if (credits_left) begin
                cur_credits <= cur_credits[7:0] + credit_step;
            end

            if (credit_accept | sync_load_accept | credit_expired_clr_i) begin
                credit_expired_o <= 32'h0;
            end else if (!credits_left) begin
                credit_expired_o <= credit_expired_o + 32'h1;
            end
        end
    end

    `OCAH_OT_ASSERT(ExpectedCountValid_A, is_primary_i || (timer_count_q - expected_count_q <= reg_credit_val_i)) // Expected count should never exceed timer count by more than credit value (SECONDARY only)

    ////////////////////////////
    // Pulse Generation Logic //
    ////////////////////////////

    // Set pulse width to 1 if pulse width is 0
    wire [7:0] pulse_width = (reg_pulse_width_i == 8'h0) ? 8'b1 : reg_pulse_width_i;

    // Compare count + 1 so the pulse rises in the cycle the count equals the preset, the same
    // timing as after a START.
    assign preset_match = is_primary_i & enable & match_armed_q &
                          (timer_count_plus_one == match_preset_q);

    // Each preset commit allows one match pulse. The preset written before START is the start
    // value, not a match target, so START disarms the match.
    `OCAH_FF(match_armed_q, reg_preset_commit_i | (match_armed_q & ~preset_match & ~primary_start),
             1'b0, clk_i, rst_ni)

    assign sync_load_trigger = primary_start | preset_match;

    // Each generator drops, rather than queues, a trigger that arrives while its pulse is high.
    always_ff @(posedge clk_i or negedge rst_ni) begin
        if (!rst_ni) begin
            sync_pulse_q       <= 1'b0;
            sync_pulse_counter <= 8'h0;
        end else if (!sync_pulse_q) begin
            sync_pulse_q       <= sync_load_trigger;
            sync_pulse_counter <= 8'h0;
        end else if (sync_pulse_counter < (pulse_width - 8'b1)) begin
            sync_pulse_counter <= sync_pulse_counter + 8'h1;
        end else begin
            sync_pulse_q       <= 1'b0;
            sync_pulse_counter <= 8'h0;
        end
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin
        if (!rst_ni) begin
            credit_pulse_q       <= 1'b0;
            credit_pulse_counter <= 8'h0;
        end else if (!credit_pulse_q) begin
            credit_pulse_q       <= credit_gen_pulse;
            credit_pulse_counter <= 8'h0;
        end else if (credit_pulse_counter < (pulse_width - 8'b1)) begin
            credit_pulse_counter <= credit_pulse_counter + 8'h1;
        end else begin
            credit_pulse_q       <= 1'b0;
            credit_pulse_counter <= 8'h0;
        end
    end

    `OCAH_OT_ASSERT(SyncPulseCounterValid_A, sync_pulse_counter < pulse_width) // Sync-load pulse counter should never exceed pulse width
    `OCAH_OT_ASSERT(CreditPulseCounterValid_A, credit_pulse_counter < pulse_width) // Credit pulse counter should never exceed pulse width
    `OCAH_OT_ASSERT(CreditValGreaterThanPulseWidth_A, reg_credit_val_i > pulse_width) // Credit value must be greater than pulse width, otherwise pulses will be missed
    `OCAH_OT_ASSERT(StartPulsesSyncLoad_A, primary_start |=> sync_pulse_q) // The START that starts a primary always sends a sync-load pulse

    ////////////////////////
    // Output Assignments //
    ////////////////////////

    assign timer_count_o            = timer_count_q;
    assign timer_sync_load_o        = is_primary_i ? sync_pulse_q   : 1'b0;
    assign timer_cnt_credit_o       = is_primary_i ? credit_pulse_q : 1'b0;

    `OCAH_OT_ASSERT(TimerCountZero_A, (~enable && ~primary_start && ~sync_load_accept) -> (timer_count_q == 64'h0)) // Timer count should be 0 when enable is 0 and not starting
    `OCAH_OT_ASSERT(TimerCntCreditZero_A, (~enable && ~primary_start) -> (~timer_cnt_credit_o)) // Timer credit should be 0 when enable is 0 and not starting
    `OCAH_OT_ASSERT(TimerSyncLoadZero_A, (~enable && ~primary_start) -> (~timer_sync_load_o)) // Timer sync load should be 0 when enable is 0 and not starting

    // Register interface outputs
    assign reg_mode_o               = is_primary_i ? 1'b0 : 1'b1;
    assign reg_running_o            = enable && (timer_count_q > 64'h0);
    assign reg_synced_o             = in_sync_q;
    assign reg_count_lo_o           = timer_count_q[31:0];
    assign reg_count_hi_o           = timer_count_q[63:32];

    // Debug outputs
    assign cur_credits_debug_o      = cur_credits;
    assign credits_left_debug_o     = credits_left;
    assign pulse_state_debug_o      = {credit_pulse_q, sync_pulse_q};

endmodule
