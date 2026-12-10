# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# tclint-disable line-length

# For waiving violations on open-source 3rd party IP

#=======================================================================================================================
# RULE INFO:
#=======================================================================================================================
# STARC05-1_1_1_1: Module name should be the same as file name
# STARC05-3_3_1_4b: Flop should have async set or reset
# W362: Arithmetic comparison with unequal length
# W164b: LHS of assignment wider than RHS
# STARC05-2_1_3_1: width of function arguments must match width of function inputs
# W553: Different bits of a bus are driven in different combinational blocks
# W391: Module driven by both edges of a clock
# STARC05-2_10_6_1: Possible loss of carry or borrow in addition or subtraction when width of LHS = width of RHS
# W401: Clock generated internally in module
# W193: Empty statement (isolated semicolon)
# W123: Signal is read but not set
# W240: Input declared but not read
# STARC05-1_3_1_3: Async reset used as sync reset or non-reset
# STARC05-2_11_3_1: Sequential and combinational parts of FSM described in same "always" block
# W415: Signal has multiple drivers but is not declared a tri-state
# PortTypeMismatch-ML: Port type differs from the type of the connected signal
#=======================================================================================================================

# iDMA

# PULP AXI
# Prefix for Module filters; set by the flow's post_proc script.
# Defaults to empty string so waivers still match unprefixed module names.
if { ![info exists PREFIX] } {
    set PREFIX ""
}
# Substitute the literal ${PREFIX} token in a -filter expression with $PREFIX's
# value. Uses string map rather than brace interpolation so that $clog2, bus
# indices like [i], and embedded quotes inside the filter are preserved verbatim.
proc apply_prefix { filter } {
    return [string map [list {${PREFIX}} $::PREFIX] $filter]
}

waive_violation -add {W193_axi_lite_mailbox_slave} -comment {PULP axi component. Lint category is for visual cleanliness only. Created by nbetik on 27-Feb-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_mailbox_slave")}] -app { lint } -tag { W193 } -user { nbetik } -timestamp { 27-02-2026 15:42:58 }
waive_violation -add {W193_axi_lite_to_apb} -comment {PULP axi component. Lint category is for visual cleanliness only. Created by nbetik on 27-Feb-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_to_apb")}] -app { lint } -tag { W193 } -user { nbetik } -timestamp { 27-02-2026 15:43:44 }
waive_violation -add {W193_axi_lite_from_mem} -comment {PULP axi component. Lint category is for visual cleanliness only. Created by nbetik on 27-Feb-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_from_mem")}] -app { lint } -tag { W193 } -user { nbetik } -timestamp { 27-02-2026 15:44:14 }
waive_violation -add {W193_axi_isolate_inner} -comment {PULP axi component. Lint category is for visual cleanliness only. Created by nbetik on 27-Feb-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_isolate_inner")}] -app { lint } -tag { W193 } -user { nbetik } -timestamp { 27-02-2026 15:44:41 }
waive_violation -add {NoGenLabel-ML_axi_isolate} -comment {PULP axi component. Lint category is for visual cleanliness only. Created by nbetik on 27-Feb-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_isolate")}] -app { lint } -tag { NoGenLabel-ML } -user { nbetik } -timestamp { 27-02-2026 15:45:42 }
waive_violation -add {NoGenLabel-ML_axi_err_slv} -comment {PULP axi component. Lint category is for visual cleanliness only. Created by nbetik on 27-Feb-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_err_slv")}] -app { lint } -tag { NoGenLabel-ML } -user { nbetik } -timestamp { 27-02-2026 15:46:25 }

# common_cells
waive_violation -add {PragmaComments_cc_sync_set_reset} -comment {Third-party common_cells FFARNC/FFLARNC register macros emit a synopsys sync_set_reset pragma so synthesis infers the synchronous clear (clr_i, flush or FIFO clear) as a set/reset rather than data-path logic; the pragma is necessary for correct register inference.} -filter [apply_prefix {(Module =~ "${PREFIX}cc_*") AND (PragmaName == "synopsys") AND (NodeName == "sync_set_reset")}] -app { lint } -tag { PragmaComments-ML } -user { bmelton } -timestamp { 14-05-2026 16:41:00 }
waive_violation -add {W240_cc_spill_register_flushable} -comment {Third-party common_cells cc_spill_register_flushable. clk_i, rst_ni, clr_i and flush_i are declared but not read in this instantiation context because the bypassed variant reduces to a passthrough. Upstream component; not modifiable.} -filter [apply_prefix {(Module == "${PREFIX}cc_spill_register_flushable")}] -app { lint } -tag { W240 } -user { bmelton } -timestamp { 14-05-2026 16:41:00 }
waive_violation -add {W240_axi_lite_to_axi} -comment {Third-party PULP axi_lite_to_axi. mst_resp_i is a full AXI response struct; fields b.id, b.user, r.id, r.last, r.user are AXI4 extensions not used in the AXI4-Lite context.} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_to_axi")}] -app { lint } -tag { W240 } -user { bmelton } -timestamp { 14-05-2026 16:41:00 }

# PortTypeMismatch-ML: PULP axi, common_cells, register_interface and iDMA, type-parameter ports. One waiver per module, instantiated module and reason, pinned to the checked port-type/net-type pairs.
waive_violation -add {DTP_PortTypeMismatch_axi_err_slv_cc_fifo_param} -comment {The port and the signal connected to it have different type names but are the same type: the instantiated module's type parameter is set to the signal's type. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_err_slv") AND (HDLModName == "${PREFIX}cc_fifo") AND (((NodeType == "data_t") AND (NodeType1 == "id_t")) OR ((NodeType == "data_t") AND (NodeType1 == "r_data_t")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_axi_err_slv_cc_fifo_vectors} -comment {The port and the signal connected to it have different type names but are both plain logic vectors of the same width. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_err_slv") AND (HDLModName == "${PREFIX}cc_fifo") AND (((NodeType == "data_t") AND (NodeType1 == "logic")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_axi_lite_demux_cc_fifo_param} -comment {The port and the signal connected to it have different type names but are the same type: the instantiated module's type parameter is set to the signal's type. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_demux") AND (HDLModName == "${PREFIX}cc_fifo") AND (((NodeType == "data_t") AND (NodeType1 == "select_t")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_axi_lite_demux_cc_spill_register_param} -comment {The port and the signal connected to it have different type names but are the same type: the instantiated module's type parameter is set to the signal's type. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_demux") AND (HDLModName == "${PREFIX}cc_spill_register") AND (((NodeType == "data_t") AND (NodeType1 == "ar_chan_select_flat_t")) OR ((NodeType == "data_t") AND (NodeType1 == "aw_chan_select_flat_t")) OR ((NodeType == "data_t") AND (NodeType1 == "b_chan_t")) OR ((NodeType == "data_t") AND (NodeType1 == "dtp_axil_32_32_b_chan_t")) OR ((NodeType == "data_t") AND (NodeType1 == "dtp_axil_32_32_r_chan_t")) OR ((NodeType == "data_t") AND (NodeType1 == "dtp_axil_32_32_w_chan_t")) OR ((NodeType == "data_t") AND (NodeType1 == "r_chan_t")) OR ((NodeType == "data_t") AND (NodeType1 == "w_chan_t")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_axi_lite_mux_cc_spill_register_param} -comment {The port and the signal connected to it have different type names but are the same type: the instantiated module's type parameter is set to the signal's type. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_mux") AND (HDLModName == "${PREFIX}cc_spill_register") AND (((NodeType == "data_t") AND (NodeType1 == "dtp_axil_32_32_ar_chan_t")) OR ((NodeType == "data_t") AND (NodeType1 == "dtp_axil_32_32_aw_chan_t")) OR ((NodeType == "data_t") AND (NodeType1 == "dtp_axil_32_32_b_chan_t")) OR ((NodeType == "data_t") AND (NodeType1 == "dtp_axil_32_32_r_chan_t")) OR ((NodeType == "data_t") AND (NodeType1 == "dtp_axil_32_32_w_chan_t")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_axi_lite_xbar_cc_addr_decode_vectors} -comment {The port and the signal connected to it have different type names but are both plain logic vectors of the same width. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_xbar") AND (HDLModName == "${PREFIX}cc_addr_decode") AND (((NodeType == "idx_t") AND (NodeType1 == "logic")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_axi_lite_xbar_axi_err_slv_param} -comment {The port and the signal connected to it have different type names but are the same type: the instantiated module's type parameter is set to the signal's type. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_xbar") AND (HDLModName == "${PREFIX}axi_err_slv") AND (((NodeType == "axi_req_t") AND (NodeType1 == "full_req_t")) OR ((NodeType == "axi_resp_t") AND (NodeType1 == "full_resp_t")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_axi_lite_xbar_axi_lite_demux_vectors} -comment {The port and the signal connected to it have different type names but are both plain logic vectors of the same width. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_xbar") AND (HDLModName == "${PREFIX}axi_lite_demux") AND (((NodeType == "select_t") AND (NodeType1 == "mst_port_idx_t")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_axi_lite_xbar_axi_lite_to_axi_param} -comment {The port and the signal connected to it have different type names but are the same type: the instantiated module's type parameter is set to the signal's type. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_lite_xbar") AND (HDLModName == "${PREFIX}axi_lite_to_axi") AND (((NodeType == "axi_req_t") AND (NodeType1 == "full_req_t")) OR ((NodeType == "axi_resp_t") AND (NodeType1 == "full_resp_t")) OR ((NodeType == "req_lite_t") AND (NodeType1 == "axi_req_t")) OR ((NodeType == "resp_lite_t") AND (NodeType1 == "axi_resp_t")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_cc_cdc_reset_ctrlr_half_cc_cdc_4phase_dst_param} -comment {The port and the signal connected to it have different type names but are the same type: the instantiated module's type parameter is set to the signal's type. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}cc_cdc_reset_ctrlr_half") AND (HDLModName == "${PREFIX}cc_cdc_4phase_dst") AND (((NodeType == "data_t") AND (NodeType1 == "cdc_clear_seq_phase_e")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }
waive_violation -add {DTP_PortTypeMismatch_cc_cdc_reset_ctrlr_half_cc_cdc_4phase_src_param} -comment {The port and the signal connected to it have different type names but are the same type: the instantiated module's type parameter is set to the signal's type. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}cc_cdc_reset_ctrlr_half") AND (HDLModName == "${PREFIX}cc_cdc_4phase_src") AND (((NodeType == "data_t") AND (NodeType1 == "cdc_clear_seq_phase_e")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }

# PortTypeMismatch-ML: vendored and generated instantiations, plain and typedef ports. One waiver per module, instantiated module and reason, pinned to the checked port-type/net-type pairs.
waive_violation -add {DTP_PortTypeMismatch_axi_err_slv_cc_counter_vectors} -comment {The port and the signal connected to it have different type names but are both plain logic vectors of the same width. Third-party PULP IP shouldn't be modified. Created by gchang on 16-Nov-2026} -filter [apply_prefix {(Module == "${PREFIX}axi_err_slv") AND (HDLModName == "${PREFIX}cc_counter") AND (((NodeType == "logic") AND (NodeType1 == "len_t")))}] -app { lint } -tag { PortTypeMismatch-ML } -user { gchang } -timestamp { 16-11-2026 12:00:00 }

# STARC05-2.10.6.1: package helper functions, same waivers as sep.
waive_violation -add {DTP_STARC05-2_10_6_1_axi_pkg} -comment {PULP axi_pkg. ret_addr beat-address helper arithmetic (aligned_addr + i_beat*num_bytes); carry/borrow width flag only. Vendor IP unmodified. Created by nbetik on 14-Jul-2026} -filter {(((LHSExpr == "ret_addr") AND (RHSExpr == "(aligned_addr(addr,size) + (i_beat * num_bytes(size)))")))} -app { lint } -tag { STARC05-2.10.6.1 } -user { nbetik } -timestamp { 14-07-2026 10:00:00 }
