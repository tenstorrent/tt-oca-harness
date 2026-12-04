// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Toggle-lane scenarios of the toggle_lanes build. The cocotb twin is
// seq_lib/dtp_xtrig_toggle_test_seq.py. One parameterized sequence,
// dispatched on `scenario`:
//
//   toggle             every toggle lane transmits a directed and a seeded
//                      ct_src pattern, judged against the toggle model, and
//                      receives a seeded level sequence on both edges; the
//                      acknowledges stay unused throughout
//   toggle_reset       a system reset with toggle outputs and peer levels
//                      high, the first level after it, and a reset of the
//                      peer alone with the lanes' routes open and then closed
//   ctm_toggle_routes  routes between a toggle lane and a wire-OR lane, a
//                      second toggle lane, and an external CTP in each mode,
//                      both ways
//
// Each scenario needs two toggle lanes and two wire-OR lanes.

class dtp_xtrig_toggle_test_seq extends dtp_xtrig_base_test_seq;
  `uvm_object_utils(dtp_xtrig_toggle_test_seq)

  // Window cycles a seeded transmit pattern spans, and the percent chance
  // that a cycle of it carries a ct_src pulse.
  localparam int unsigned TxRandomCycles = 40;
  localparam int unsigned TxRandomDensityPct = 40;
  // Cycles from the last ct_src pulse of a pattern until its window closes,
  // past the hold and the two-cycle transmit latency.
  localparam int unsigned TxDrainCycles = 4;
  // Cycles from a wire-OR source request to the ct_src it gives, through the
  // receive latency and the CTM.
  localparam int unsigned TxSourceCycles = 6;
  // Level changes in a seeded receive sequence, and the cycles each level
  // holds; the first two hold the two-cycle minimum the peer must keep.
  localparam int unsigned RxChanges = 8;
  localparam int unsigned RxHoldMinCycles = 2;
  localparam int unsigned RxHoldMaxCycles = 6;
  localparam int unsigned RxDrainCycles = DtpCtDstLatency + 3;
  // Cycles the system reset holds, and the cycles watched after its
  // release: past the second cycle after the input enable rises, when the
  // edge detector starts reporting.
  localparam int unsigned ResetHoldCycles = 3;
  localparam int unsigned ResetTailCycles = 8;

  typedef struct {
    string       name;
    int unsigned source;
    int unsigned destination;
    int unsigned mode;
  } toggle_route_t;

  // Observables of a transmit window: the lane's ct_src, its request level
  // and level change, and the acknowledge outputs.
  protected string tx_names[$];
  // Observables of a receive window: the peer levels, the receive pulses,
  // and the acknowledge outputs.
  protected string rx_names[$];
  // Observables of a reset window.
  protected string toggle_reset_names[$];
  // Observables of a peer-reset window: the receive pulses and every output
  // a route can reach.
  protected string peer_reset_names[$];
  protected int unsigned toggle_lanes[$];
  protected int unsigned wire_or_lanes[$];

  function new(string name = "dtp_xtrig_toggle_test_seq");
    super.new(name);
    tx_names = '{
        "xtrig_int_ct_src",
        "xtrig_ctm_src_req",
        "xtrig_ctm_src_req_edge",
        "xtrig_ctm_dst_ack"
    };
    rx_names = '{"xtrig_ctm_dst_req", "xtrig_int_ct_dst", "xtrig_ctm_dst_ack"};
    toggle_reset_names = '{
        "xtrig_ctm_src_req",
        "xtrig_ctm_src_req_edge",
        "xtrig_ctm_dst_req",
        "xtrig_int_ct_dst"
    };
    peer_reset_names = '{
        "xtrig_int_ct_dst",
        "xtrig_ctm_src_trig",
        "xtrig_ctp_req_out_dout_en",
        "xtrig_ctp_req_out_dout"
    };
    mask_lanes(DtpXtrigIntToggleMask, toggle_lanes);
    mask_lanes(DtpXtrigIntWireOrMask, wire_or_lanes);
  endfunction

  virtual task dispatch_scenario();
    if (toggle_lanes.size() < 2 || wire_or_lanes.size() < 2)
      `uvm_fatal(get_type_name(), $sformatf(
                 {
                   "%s needs two toggle and two wire-OR internal lanes; ",
                   "run it on the toggle_lanes build target"
                 },
                 scenario
                 ))
    case (scenario)
      "toggle":            run_toggle();
      "toggle_reset":      run_toggle_reset();
      "ctm_toggle_routes": run_ctm_toggle_routes();
      default:             super.dispatch_scenario();
    endcase
  endtask

  // ------------------------------------------------------------------
  // Lanes and traces
  // ------------------------------------------------------------------
  static function void mask_lanes(bit [31:0] mask, ref int unsigned lanes[$]);
    lanes.delete();
    for (int unsigned lane = 0; lane < XtrigNumIntCt; lane++) if (mask[lane]) lanes.push_back(lane);
  endfunction

  static function bit [31:0] lane_mask(int unsigned lanes[$]);
    bit [31:0] mask = '0;
    foreach (lanes[i]) mask |= 32'd1 << lanes[i];
    return mask;
  endfunction

  static function bit queues_equal(int unsigned a[$], int unsigned b[$]);
    if (a.size() != b.size()) return 1'b0;
    foreach (a[i]) if (a[i] != b[i]) return 1'b0;
    return 1'b1;
  endfunction

  static function bit contains(int unsigned values[$], int unsigned value);
    foreach (values[i]) if (values[i] == value) return 1'b1;
    return 1'b0;
  endfunction

  // A seeded non-empty subset of `lanes`, in ascending order.
  function void seeded_subset(int unsigned lanes[$], ref int unsigned subset[$]);
    int unsigned picks[$];
    pick_distinct(lanes.size(), $urandom_range(lanes.size(), 1), picks);
    subset.delete();
    foreach (picks[i]) subset.push_back(lanes[picks[i]]);
    subset.sort();
  endfunction

  function bit [31:0] toggle_levels(string name);
    return xtrig_pin(name) & 32'(DtpXtrigIntToggleMask);
  endfunction

  function dtp_xtrig_toggle_model toggle_model(int unsigned lane);
    dtp_xtrig_toggle_model model = new(dtp_xtrig_int_lane_stretch(lane));
    return model;
  endfunction

  // ------------------------------------------------------------------
  // Transmit, hold, burst, receive and acknowledges
  // ------------------------------------------------------------------
  protected task run_toggle();
    int unsigned lanes[$] = toggle_lanes;
    `uvm_info(get_type_name(), "XTRIG toggle lanes: transmit, hold, burst, receive, acknowledges",
              UVM_LOW)
    lanes.shuffle();
    foreach (lanes[l]) begin
      int unsigned picks[$];
      int unsigned sources[2];
      int unsigned lane = lanes[l];
      pick_distinct(wire_or_lanes.size(), 2, picks);
      sources = '{wire_or_lanes[picks[0]], wire_or_lanes[picks[1]]};
      `uvm_info(get_type_name(), $sformatf(
                "Toggle lane %0d (stretch_mult=%0d) fed by wire-OR lanes %0d and %0d",
                lane,
                dtp_xtrig_int_lane_stretch(
                    lane
                ),
                sources[0],
                sources[1]
                ), UVM_LOW)
      program_routes((32'd1 << internal_ct_port(sources[0])) | (32'd1 << internal_ct_port(sources[1]
                     )), 32'd1 << internal_ct_port(lane), $sformatf("toggle.lane%0d.tx", lane));
      run_toggle_transmit_directed(lane, sources);
      run_toggle_transmit_random(lane, sources);
      `uvm_info(get_type_name(), $sformatf("Toggle lane %0d receives a seeded level sequence", lane
                ), UVM_LOW)
      run_toggle_receive(lane);
    end
    clear_ctm_routes();
  endtask

  // Give the lane the two sources route to a ct_src pulse at every offset.
  // Each pulse is a one-cycle request on the source the offset's parity
  // selects, so two pulses one cycle apart come from different sources and
  // each source's requests have a low cycle between them.
  task drive_ct_src_pattern(int unsigned sources[2], int unsigned offsets[$]);
    bit wanted[int unsigned];
    int unsigned last = 0;
    foreach (offsets[i]) begin
      wanted[offsets[i]] = 1'b1;
      if (offsets[i] > last) last = offsets[i];
    end
    for (int unsigned cycle = 0; cycle <= last; cycle++) begin
      bit [31:0] levels = toggle_levels("xtrig_ctm_dst_req");
      if (wanted.exists(cycle)) levels |= 32'd1 << sources[cycle%2];
      set_ctm_dst_req(levels);
      wait_sys_cycles(1);
    end
    set_ctm_dst_req(toggle_levels("xtrig_ctm_dst_req"));
  endtask

  // Drive `offsets` onto the lane's ct_src and judge what it transmits.
  // Returns the window cycles of its ct_src pulses, of its level changes,
  // and of the changes the model predicts from that ct_src. The pattern
  // reaches ct_src as driven (CHK-XTRIG-SIGNAL); the lane changes its level
  // once per accepted pulse, two cycles after it (CHK-XTRIG-TOGGLE-TX); each
  // level lasts the hold at least (CHK-XTRIG-TOGGLE-HOLD); and the
  // acknowledge outputs of the toggle lanes stay low (CHK-XTRIG-TOGGLE-ACK).
  task transmit_window(input int unsigned lane, input int unsigned sources[2],
                       input int unsigned offsets[$], input string label,
                       output int unsigned ct_src[$], output int unsigned changes[$],
                       output int unsigned predicted[$]);
    dtp_xtrig_toggle_model model = toggle_model(lane);
    bit ct_src_trace[$];
    bit edge_trace[$];
    int unsigned accepted[$];
    int unsigned discarded[$];
    int unsigned driven[$];
    int unsigned seen[$];
    int unsigned shortest = model.hold_cycles();
    start_activity_window_on(tx_names, 1'b1);
    wait_sys_cycles(2);
    drive_ct_src_pattern(sources, offsets);
    wait_sys_cycles(TxSourceCycles + model.hold_cycles() + TxDrainCycles);
    stop_activity_window();
    window_bit_trace("xtrig_int_ct_src", lane, ct_src_trace);
    window_bit_trace("xtrig_ctm_src_req_edge", lane, edge_trace);
    dtp_xtrig_toggle_model::high_cycles(ct_src_trace, ct_src);
    dtp_xtrig_toggle_model::high_cycles(edge_trace, changes);
    model.transmit(ct_src_trace, accepted, discarded, predicted);
    foreach (offsets[i]) driven.push_back(offsets[i] - offsets[0]);
    foreach (ct_src[i]) seen.push_back(ct_src[i] - ct_src[0]);
    check_evidence(ChkSignal, {label, ".ct_src_pattern"}, 64'(queues_equal(seen, driven)), 64'd1,
                   $sformatf("ct_src@%p offsets=%p", ct_src, offsets));
    check_evidence(
        ChkToggleTx, {label, ".changes"}, 64'(queues_equal(changes, predicted)), 64'd1, $sformatf(
        "changed@%p predicted@%p accepted@%p discarded@%p", changes, predicted, accepted, discarded
        ));
    check_evidence(ChkToggleTx, {label, ".one_change_per_accept"}, 64'(changes.size()),
                   64'(accepted.size()));
    for (int i = 1; i < changes.size(); i++)
      if (changes[i] - changes[i-1] < shortest) shortest = changes[i] - changes[i-1];
    check_evidence(ChkToggleHold, {label, ".min_level"}, 64'(shortest >= model.hold_cycles()),
                   64'd1, $sformatf(
                   "shortest level %0d cycles, hold %0d", shortest, model.hold_cycles()));
    check_evidence(ChkToggleAck, {label, ".dst_ack_idle"},
                   64'(window_activity["xtrig_ctm_dst_ack"] & 32'(DtpXtrigIntToggleMask)), 64'd0);
  endtask

  // A pulse in the last cycle of a hold, the first free cycle, and a burst
  // filling the next hold. With hold h the pulses are at 0, h-1, h to 2h-1,
  // and 2h: the lane accepts 0, h and 2h. The source acknowledge input of
  // every toggle lane is held high throughout, which leaves the transmit as
  // the model predicts (CHK-XTRIG-TOGGLE-ACK).
  protected task run_toggle_transmit_directed(int unsigned lane, int unsigned sources[2]);
    string label = $sformatf("toggle.lane%0d.directed", lane);
    dtp_xtrig_toggle_model model = toggle_model(lane);
    int unsigned hold = model.hold_cycles();
    int unsigned offsets[$];
    int unsigned ct_src[$];
    int unsigned changes[$];
    int unsigned predicted[$];
    int unsigned first;
    int unsigned in_burst = 0;
    offsets = '{0, hold - 1};
    for (int unsigned c = hold; c <= 2 * hold; c++) offsets.push_back(c);
    idle_inputs();
    xtrig_vif.xtrig_ctm_src_ack <= DtpXtrigIntToggleMask;
    transmit_window(lane, sources, offsets, label, ct_src, changes, predicted);
    xtrig_vif.xtrig_ctm_src_ack <= '0;
    first = ct_src.size() ? ct_src[0] : 0;
    check_evidence(
        ChkToggleHold, {label, ".hold_ends"},
        64'(changes.size() >= 2 && changes[1] - changes[0] == hold), 64'd1, $sformatf(
        "changed@%p: the pulse at +%0d is discarded, +%0d accepted", changes, hold - 1, hold));
    foreach (changes[i])
      if (changes[i] >= first + hold + 2 && changes[i] < first + 2 * hold + 2) in_burst++;
    check_evidence(ChkToggleBurst, {label, ".one_change"}, 64'(in_burst), 64'd1, $sformatf(
                   "changed@%p: %0d pulses from +%0d give one change", changes, hold, hold));
    check_evidence(ChkToggleAck, {label, ".src_ack_ignored"}, 64'(queues_equal(changes, predicted)),
                   64'd1, $sformatf("ctm_src_ack=0x%0h changed@%p", DtpXtrigIntToggleMask, changes
                   ));
  endtask

  // A seeded ct_src pattern judged against the model.
  protected task run_toggle_transmit_random(int unsigned lane, int unsigned sources[2]);
    int unsigned offsets[$];
    int unsigned ct_src[$];
    int unsigned changes[$];
    int unsigned predicted[$];
    for (int unsigned c = 0; c < TxRandomCycles; c++)
      if ($urandom_range(99) < TxRandomDensityPct) offsets.push_back(c);
    if (offsets.size() == 0) offsets.push_back(0);
    idle_inputs();
    transmit_window(lane, sources, offsets, $sformatf("toggle.lane%0d.random", lane), ct_src,
                    changes, predicted);
  endtask

  // A seeded level sequence on the lane gives one ct_dst per change, three
  // cycles later. CHK-XTRIG-TOGGLE-RX compares the receive pulses with the
  // model and counts them on rising and on falling levels; the acknowledge
  // outputs stay low (CHK-XTRIG-TOGGLE-ACK).
  protected task run_toggle_receive(int unsigned lane);
    string label = $sformatf("toggle.lane%0d.receive", lane);
    int unsigned holds[$] = '{RxHoldMinCycles, RxHoldMinCycles};
    bit levels[$];
    bit ct_dst_trace[$];
    int unsigned received[$];
    int unsigned predicted[$];
    int unsigned changed[$];
    int unsigned rises[$];
    int unsigned rises_received = 0;
    int unsigned falls = 0;
    int unsigned falls_received = 0;
    while (holds.size() < RxChanges)
      holds.push_back($urandom_range(RxHoldMaxCycles, RxHoldMinCycles));
    idle_inputs();
    start_activity_window_on(rx_names, 1'b1);
    wait_sys_cycles(2);
    foreach (holds[i]) begin
      set_ctm_dst_req(toggle_levels("xtrig_ctm_dst_req") ^ (32'd1 << lane));
      wait_sys_cycles(holds[i]);
    end
    wait_sys_cycles(RxDrainCycles);
    stop_activity_window();
    window_bit_trace("xtrig_ctm_dst_req", lane, levels);
    window_bit_trace("xtrig_int_ct_dst", lane, ct_dst_trace);
    dtp_xtrig_toggle_model::high_cycles(ct_dst_trace, received);
    dtp_xtrig_toggle_model::receive(levels, predicted);
    check_evidence(ChkToggleRx, {label, ".ct_dst"}, 64'(queues_equal(received, predicted)), 64'd1,
                   $sformatf("holds=%p ct_dst@%p predicted@%p", holds, received, predicted));
    dtp_xtrig_toggle_model::level_changes(levels, changed);
    dtp_xtrig_toggle_model::rise_cycles(levels, rises);
    foreach (changed[i]) begin
      bit hit = contains(received, changed[i] + DtpCtDstLatency);
      if (contains(rises, changed[i])) rises_received += hit;
      else begin
        falls++;
        falls_received += hit;
      end
    end
    check_evidence(ChkToggleRx, {label, ".rises_received"}, 64'(rises_received), 64'(rises.size()),
                   $sformatf("rises@%p ct_dst@%p", rises, received));
    check_evidence(ChkToggleRx, {label, ".falls_received"}, 64'(falls_received), 64'(falls),
                   $sformatf("changes@%p ct_dst@%p", changed, received));
    check_evidence(ChkToggleAck, {label, ".dst_ack_idle"},
                   64'(window_activity["xtrig_ctm_dst_ack"] & 32'(DtpXtrigIntToggleMask)), 64'd0);
  endtask

  // ------------------------------------------------------------------
  // Reset
  // ------------------------------------------------------------------
  protected task run_toggle_reset();
    int unsigned outputs_high[$];
    int unsigned peer_high[$];
    int unsigned peer_reset[$];
    int unsigned destination;
    `uvm_info(get_type_name(), "XTRIG toggle lanes: first level after reset, one-end reset",
              UVM_LOW)
    seeded_subset(toggle_lanes, outputs_high);
    seeded_subset(toggle_lanes, peer_high);
    set_toggle_outputs(lane_mask(outputs_high));
    set_ctm_dst_req(lane_mask(peer_high));
    wait_sys_cycles(RxHoldMinCycles + RxDrainCycles);
    `uvm_info(get_type_name(), $sformatf(
                                   "System reset with toggle outputs %p and peer levels %p high",
                                   outputs_high, peer_high), UVM_LOW)
    run_toggle_system_reset(outputs_high, peer_high);
    `uvm_info(get_type_name(), "Every toggle lane's peer changes its level once", UVM_LOW)
    run_toggle_first_change();
    seeded_subset(toggle_lanes, peer_reset);
    destination = pick_one(wire_or_lanes);
    `uvm_info(
        get_type_name(),
        $sformatf(
            "The peer of lanes %p resets, routed to wire-OR lane %0d, then with routes closed",
            peer_reset, destination), UVM_LOW)
    run_toggle_peer_reset(peer_reset, destination, 1'b1);
    run_toggle_peer_reset(peer_reset, destination, 1'b0);
  endtask

  // Bring the toggle lane outputs to `mask` with one trigger on each lane
  // that differs. A seeded wire-OR lane routed to those lanes requests once;
  // the routes close again once the longest hold has passed
  // (CHK-XTRIG-SIGNAL).
  task set_toggle_outputs(bit [31:0] mask);
    bit [31:0] flips = toggle_levels("xtrig_ctm_src_req") ^ mask;
    if (flips != '0) begin
      int unsigned source = pick_one(wire_or_lanes);
      int unsigned longest = 0;
      foreach (toggle_lanes[i]) begin
        dtp_xtrig_toggle_model model = toggle_model(toggle_lanes[i]);
        if (model.hold_cycles() > longest) longest = model.hold_cycles();
      end
      program_routes(32'd1 << internal_ct_port(source), flips << XtrigNumCtp,
                     "toggle_reset.set_outputs");
      pulse_ctm_dst_req(32'd1 << source);
      wait_sys_cycles(TxSourceCycles + longest);
      clear_ctm_routes();
    end
    check_evidence(ChkSignal, "toggle_reset.outputs_set", 64'(toggle_levels("xtrig_ctm_src_req")),
                   64'(mask));
  endtask

  // A system reset changes each high toggle output once and gives no
  // trigger on release. The toggle register resets to 0, so each output
  // that was high falls once, which is the one trigger the peer sees, and
  // the others do not move (CHK-XTRIG-TOGGLE-RESET). The peer holds its
  // levels through the reset; the first level after it is the reference, so
  // no toggle lane gives a ct_dst (CHK-XTRIG-TOGGLE-FIRST). The reset is
  // counted (CHK-RESET-COUNT) and the CSR shadows reset with the DUT.
  protected task run_toggle_system_reset(int unsigned outputs_high[$], int unsigned peer_high[$]);
    logic [31:0] before_count = tb_vif.sys_rst_assert_count;
    bit [31:0] toggle = 32'(DtpXtrigIntToggleMask);
    bit [31:0] peer = lane_mask(peer_high);
    start_activity_window_on(toggle_reset_names, 1'b1);
    wait_sys_cycles(1);
    tb_vif.sys_rst_n <= 1'b0;
    wait_sys_cycles(ResetHoldCycles);
    tb_vif.sys_rst_n <= 1'b1;
    ctm_model = new();
    p_sequencer.m_xtrig_ctp_shadow.clear();
    wait_sys_cycles(ResetTailCycles);
    stop_activity_window();
    check_xtrig_reset_counted("sys_rst_assert_count", before_count, tb_vif.sys_rst_assert_count,
                              $sformatf("toggle_reset cycles=%0d", ResetHoldCycles));
    foreach (toggle_lanes[i]) begin
      int unsigned lane = toggle_lanes[i];
      bit edge_trace[$];
      int unsigned changes[$];
      window_bit_trace("xtrig_ctm_src_req_edge", lane, edge_trace);
      dtp_xtrig_toggle_model::high_cycles(edge_trace, changes);
      check_evidence(ChkToggleReset, $sformatf("toggle_reset.dut.lane%0d.changes", lane),
                     64'(changes.size()), 64'(contains(outputs_high, lane)), $sformatf(
                     "changed@%p outputs_high=%p", changes, outputs_high));
    end
    check_evidence(ChkToggleReset, "toggle_reset.dut.outputs_low",
                   64'(window_last["xtrig_ctm_src_req"] & toggle), 64'd0);
    check_evidence(ChkSignal, "toggle_reset.peer_held",
                   64'((window_activity["xtrig_ctm_dst_req"] & toggle) == peer &&
                       (window_hold["xtrig_ctm_dst_req"] & toggle) == peer),
                   64'd1, $sformatf("peer levels 0x%0h", peer));
    check_evidence(ChkToggleFirst, "toggle_reset.first_level",
                   64'(window_activity["xtrig_int_ct_dst"] & toggle), 64'd0, $sformatf(
                   "peer levels 0x%0h through the reset and %0d cycles", peer, ResetTailCycles));
  endtask

  // The first level change after the reset gives one ct_dst on every toggle
  // lane. The reference is the level the peer held through the reset, so a
  // lane held high gives its trigger on the fall and a lane held low on the
  // rise (CHK-XTRIG-TOGGLE-FIRST).
  protected task run_toggle_first_change();
    start_activity_window_on(rx_names, 1'b1);
    wait_sys_cycles(2);
    set_ctm_dst_req(toggle_levels("xtrig_ctm_dst_req") ^ 32'(DtpXtrigIntToggleMask));
    wait_sys_cycles(RxHoldMinCycles + RxDrainCycles);
    stop_activity_window();
    foreach (toggle_lanes[i]) begin
      int unsigned lane = toggle_lanes[i];
      bit levels[$];
      bit ct_dst_trace[$];
      int unsigned received[$];
      int unsigned predicted[$];
      window_bit_trace("xtrig_ctm_dst_req", lane, levels);
      window_bit_trace("xtrig_int_ct_dst", lane, ct_dst_trace);
      dtp_xtrig_toggle_model::high_cycles(ct_dst_trace, received);
      dtp_xtrig_toggle_model::receive(levels, predicted);
      check_evidence(ChkToggleFirst, $sformatf("toggle_reset.lane%0d.first_change", lane),
                     64'(queues_equal(received, predicted) && received.size() == 1), 64'd1,
                     $sformatf("from level %0d ct_dst@%p", levels[0], received));
    end
  endtask

  // The peer of `lanes` resets alone while their levels are high. Each lane
  // receives the fall as one trigger (CHK-XTRIG-TOGGLE-RESET). With the
  // lanes routed to the wire-OR `destination` it requests once; with every
  // route closed no output moves.
  protected task run_toggle_peer_reset(int unsigned lanes[$], int unsigned destination, bit routed);
    string label = $sformatf("toggle_reset.peer.%s", routed ? "routed" : "closed");
    bit [31:0] mask = lane_mask(lanes);
    clear_ctm_routes();
    set_ctm_dst_req(toggle_levels("xtrig_ctm_dst_req") | mask);
    wait_sys_cycles(RxHoldMinCycles + RxDrainCycles);
    if (routed) program_routes(mask << XtrigNumCtp, 32'd1 << internal_ct_port(destination), label);
    start_activity_window_on(peer_reset_names);
    wait_sys_cycles(2);
    set_ctm_dst_req(toggle_levels("xtrig_ctm_dst_req") & ~mask);
    wait_sys_cycles(TxSourceCycles + IsolationTailCycles);
    stop_activity_window();
    foreach (toggle_lanes[i])
      check_evidence(ChkToggleReset, $sformatf("%s.lane%0d.ct_dst", label, toggle_lanes[i]),
                     64'(window_rise_count("xtrig_int_ct_dst", toggle_lanes[i])), 64'(contains(
                     lanes, toggle_lanes[i])));
    check_evidence(ChkToggleReset, {label, ".outputs"}, 64'(fired_vector()),
                   routed ? 64'(32'd1 << internal_ct_port(destination)) : 64'd0);
    if (routed)
      check_evidence(ChkToggleReset, {label, ".one_trigger"}, 64'(window_rise_count(
                     "xtrig_ctm_src_trig", destination)), 64'd1);
    clear_ctm_routes();
  endtask

  // ------------------------------------------------------------------
  // Routes
  // ------------------------------------------------------------------
  protected task run_ctm_toggle_routes();
    int unsigned picks[$];
    int unsigned lane, other, wire_or, ctp_wire_or, ctp_p2p, toggle;
    toggle_route_t routes[$];
    `uvm_info(get_type_name(), "XTRIG CTM routes through a toggle lane", UVM_LOW)
    pick_distinct(toggle_lanes.size(), 2, picks);
    lane = toggle_lanes[picks[0]];
    other = toggle_lanes[picks[1]];
    wire_or = pick_one(wire_or_lanes);
    pick_distinct(XtrigNumCtp, 2, picks);
    ctp_wire_or = picks[0];
    ctp_p2p = picks[1];
    toggle = internal_ct_port(lane);
    routes = '{
        '{"toggle_to_wire_or_lane", toggle, internal_ct_port(wire_or), CtpModeWireOr},
        '{"wire_or_lane_to_toggle", internal_ct_port(wire_or), toggle, CtpModeWireOr},
        '{"toggle_to_toggle", toggle, internal_ct_port(other), CtpModeWireOr},
        '{"toggle_to_wire_or_ctp", toggle, external_ctp_port(ctp_wire_or), CtpModeWireOr},
        '{"wire_or_ctp_to_toggle", external_ctp_port(ctp_wire_or), toggle, CtpModeWireOr},
        '{"toggle_to_p2p_ctp", toggle, external_ctp_port(ctp_p2p), CtpModeP2p},
        '{"p2p_ctp_to_toggle", external_ctp_port(ctp_p2p), toggle, CtpModeP2p}
    };
    routes.shuffle();
    foreach (routes[r]) begin
      `uvm_info(get_type_name(), $sformatf(
                "%s: CTM port %0d to %0d", routes[r].name, routes[r].source, routes[r].destination),
                UVM_LOW)
      verify_route(routes[r].source, 32'd1 << routes[r].destination, routes[r].mode, {
                   "toggle_route.", routes[r].name});
    end
    program_ctp(ctp_p2p, CtpModeWireOr);
    clear_ctm_routes();
  endtask

endclass : dtp_xtrig_toggle_test_seq
