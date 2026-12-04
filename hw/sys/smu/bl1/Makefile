# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

# SMU first-stage boot: the SEP BL1 to SMC BL1 contract, its host tests, and the boot images
# that carry both BL1s.

BL1_SMU_DIR := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
SMC_BL1_DIR := $(abspath $(BL1_SMU_DIR)/../../smc/bl1)
BUILD_TYPE  ?= debug
BUILD_DIR   ?= $(BL1_SMU_DIR)/build

# SMC BL1 variants that misbehave on purpose, for the SEP BL1's negative scenarios.
FIXTURES := silent bad_tag wrong_challenge self_modify

OCAH_ROOT   := $(abspath $(BL1_SMU_DIR)/../../../..)
UV          ?= uv
# The virtual platform's Python environment, which vp-preload-check needs for sepvp.
VP_PYTHON   ?= $(UV) --project "$(OCAH_ROOT)" run --group vp --locked python3

# The VP's PROD and TEST_DEV fuse preloads live in the model submodule; each must still match
# the TOML the RTL benches load.
EFUSE_TOML_DIR := $(abspath $(BL1_SMU_DIR)/../../sep/dv/tb/efuse_preloads/efuse_configurations)
VP_SMU_CONFIG  := $(OCAH_ROOT)/virtual_platform/tt-oca-harness-model/vp/platform/smu/config

.PHONY: host-test fixtures vp-preload-check clean
host-test:
	$(MAKE) -C $(BL1_SMU_DIR)/test host-test

vp-preload-check:
	$(VP_PYTHON) $(BL1_SMU_DIR)/test/efuse_toml_to_vp_preload.py \
	  $(EFUSE_TOML_DIR)/sep_efuse_lc_prod.toml --check $(VP_SMU_CONFIG)/sep_efuse_prod.preload
	$(VP_PYTHON) $(BL1_SMU_DIR)/test/efuse_toml_to_vp_preload.py \
	  $(EFUSE_TOML_DIR)/sep_efuse_lc_test_dev.toml --check $(VP_SMU_CONFIG)/sep_efuse_test_dev.preload

fixtures:
ifeq ($(BUILD_TYPE),release)
	$(error release builds refuse the SMC BL1 test fixtures)
endif
	@for f in $(FIXTURES); do \
	  $(MAKE) -f $(SMC_BL1_DIR)/Makefile BUILD_TYPE=$(BUILD_TYPE) NAME=smc_bl1_$$f \
	    MAIN_SRC=$(BL1_SMU_DIR)/test/fixtures/$$f/main.c BUILD_DIR=$(BUILD_DIR) \
	    OUT_DIR=$(BUILD_DIR)/$(BUILD_TYPE)/fixtures toolchain-images || exit 1; \
	done

clean:
	rm -rf $(BUILD_DIR)
