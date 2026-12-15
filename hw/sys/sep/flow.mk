# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

# SEP lint/synth flow descriptor, shared by `make lint-slang-all BLOCK=sep`
# and `make synth-yosys-all BLOCK=sep TECH=...`.
FLOW_DIR := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
include $(FLOW_DIR)/../../../flows/preamble.mk

FLOW_DESIGN := sep
FLOW_BENDER_TARGETS := -t sep -t sep_el2
FLOW_VERILATOR_WAIVERS := hw/sys/sep/lint/sep.verilator.vlt
# The reference sep top keeps the all-zero SEP_SEC_DISABLE_TOKEN.
FLOW_TOP_PARAMS := SEP_SEC_DISABLE_TOKEN_INSECURE_OK=1

include $(OCAH_ROOT)/flows/common.mk
include $(OCAH_ROOT)/flows/lint/slang.mk
include $(OCAH_ROOT)/flows/lint/verilator.mk
include $(OCAH_ROOT)/flows/synth/yosys/yosys.mk
