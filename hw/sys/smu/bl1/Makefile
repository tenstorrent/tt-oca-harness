# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

# SMU first-stage boot: the SEP BL1 to SMC BL1 contract, its host tests, and the boot images
# that carry both BL1s.

BL1_SMU_DIR := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
SMC_BL1_DIR := $(abspath $(BL1_SMU_DIR)/../../smc/bl1)
SEP_BL1_DIR := $(abspath $(BL1_SMU_DIR)/../../sep/bl1)
BUILD_TYPE  ?= debug
BUILD_DIR   ?= $(BL1_SMU_DIR)/build

# The platform the images boot on, each in its own build tree: the virtual platform or the SMU
# RTL testbench.
BL1_PLATFORM ?= vp
ifeq ($(BL1_PLATFORM),vp)
  PLATFORM_DIR  := $(BUILD_TYPE)
else ifeq ($(BL1_PLATFORM),rtl)
  PLATFORM_DIR  := rtl/$(BUILD_TYPE)
else
  $(error BL1_PLATFORM must be vp or rtl, not $(BL1_PLATFORM))
endif
SEP_BL1_ARGS := BUILD_TYPE=$(BUILD_TYPE) OUT_DIR=$(SEP_BL1_DIR)/build/$(PLATFORM_DIR)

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

.PHONY: host-test fixtures toolchain-images images vp-preload-check check-release-console clean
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

# SEP BL1 variants with one time limit shortened, for the timeout scenarios.
SEP_BL1_VARIANTS := confirm_short=-DSMU_BL1_CONFIRM_TIMEOUT_US=200 \
	park_short=-DSMU_BL1_PARK_TIMEOUT_US=200

toolchain-images:
	$(MAKE) -C $(SEP_BL1_DIR) $(SEP_BL1_ARGS) toolchain-images
	$(MAKE) -C $(SMC_BL1_DIR) BUILD_TYPE=$(BUILD_TYPE) toolchain-images
ifneq ($(BUILD_TYPE),release)
	@for v in $(SEP_BL1_VARIANTS); do \
	  $(MAKE) -C $(SEP_BL1_DIR) $(SEP_BL1_ARGS) NAME=sep_bl1_$${v%%=*} \
	    EXTRA_DEFINES="$${v#*=}" toolchain-images || exit 1; \
	done
	$(MAKE) -f $(BL1_SMU_DIR)/Makefile BUILD_TYPE=$(BUILD_TYPE) fixtures
endif

# Boot images, packed on the host. Each is <name>:<payload config>:<SEP BL1 bin>:<SMC BL1 bin>,
# paths relative to this directory; a variant's configs are the committed ones with the two
# image paths replaced. Each also gets an ECC hex at the SMC SRAM offset the image is staged
# at, for the RTL bench's backdoor.
SEP_BIN := ../../sep/bl1/build/$(PLATFORM_DIR)
SMC_BIN := ../../smc/bl1/build/$(BUILD_TYPE)
FIX_BIN := build/$(BUILD_TYPE)/fixtures
BOOT_IMAGES := \
	smu_bl1_image:secure:$(SEP_BIN)/sep_bl1.bin:$(SMC_BIN)/smc_bl1.bin \
	smu_bl1_non_secure_image:non_secure:$(SEP_BIN)/sep_bl1.bin:$(SMC_BIN)/smc_bl1.bin \
	smu_bl1_bad_tag_image:secure:$(SEP_BIN)/sep_bl1.bin:$(FIX_BIN)/smc_bl1_bad_tag.bin \
	smu_bl1_wrong_challenge_image:secure:$(SEP_BIN)/sep_bl1.bin:$(FIX_BIN)/smc_bl1_wrong_challenge.bin \
	smu_bl1_self_modify_image:secure:$(SEP_BIN)/sep_bl1.bin:$(FIX_BIN)/smc_bl1_self_modify.bin \
	smu_bl1_silent_image:secure:$(SEP_BIN)/sep_bl1_confirm_short.bin:$(FIX_BIN)/smc_bl1_silent.bin \
	smu_bl1_park_short_image:secure:$(SEP_BIN)/sep_bl1_park_short.bin:$(SMC_BIN)/smc_bl1.bin \
	smu_bl1_silent_non_secure_image:non_secure:$(SEP_BIN)/sep_bl1_confirm_short.bin:$(FIX_BIN)/smc_bl1_silent.bin \
	smu_bl1_park_short_non_secure_image:non_secure:$(SEP_BIN)/sep_bl1_park_short.bin:$(SMC_BIN)/smc_bl1.bin

IMAGE_DIR := $(BUILD_DIR)/$(PLATFORM_DIR)/images
ECC_HEX_ORIGIN := 2000
BIN_TO_VERILOG := $(OCAH_ROOT)/hw/sys/smc/dv/fw/scripts/bin_to_verilog.py

include $(OCAH_ROOT)/hw/sys/sep/bootrom/prod/pack.mk

ifeq ($(BUILD_TYPE),release)
images:
	$(pack_refuse_release)
else
images: ensure-pack-deps
	@mkdir -p $(IMAGE_DIR)
	@for spec in $(BOOT_IMAGES); do \
	  name=$$(echo $$spec | cut -d: -f1); cfg=$$(echo $$spec | cut -d: -f2); \
	  sep=$$(echo $$spec | cut -d: -f3); smc=$$(echo $$spec | cut -d: -f4); \
	  sed -e "s|\"../../sep/bl1/build/debug/sep_bl1.bin\"|\"$$sep\"|" \
	      -e "s|\"../../smc/bl1/build/debug/smc_bl1.bin\"|\"$$smc\"|" \
	      configs/smu_bl1_$$cfg.yaml > $(IMAGE_DIR)/$$name.payload.yaml || exit 1; \
	  sed -e "s|config: configs/smu_bl1_secure.yaml|config: $(IMAGE_DIR)/$$name.payload.yaml|" \
	      configs/smu_bl1_image.yaml > $(IMAGE_DIR)/$$name.yaml || exit 1; \
	  (cd $(BL1_SMU_DIR) && $(PACK_RUN) --config $(IMAGE_DIR)/$$name.yaml \
	      --out $(IMAGE_DIR)/$$name.bin) > $(IMAGE_DIR)/$$name.pack.log 2>&1 || { \
	    cat $(IMAGE_DIR)/$$name.pack.log >&2; exit 1; }; \
	  $(MANIFEST_PYTHON) $(BIN_TO_VERILOG) $(IMAGE_DIR)/$$name.bin \
	    --out_file $(IMAGE_DIR)/$$name.ecc.hex.tmp --data_width 72 || exit 1; \
	  sed '1s/^@0$$/@$(ECC_HEX_ORIGIN)/' $(IMAGE_DIR)/$$name.ecc.hex.tmp > $(IMAGE_DIR)/$$name.ecc.hex; \
	  rm -f $(IMAGE_DIR)/$$name.ecc.hex.tmp; \
	  echo "$(IMAGE_DIR)/$$name.bin"; \
	done
	$(MAKE) -C $(BL1_SMU_DIR)/test scenario-addrs SCENARIO_ADDRS=$(IMAGE_DIR)/scenario_addrs.txt
endif

# A release BL1 has no console: neither release disassembly may store to its core's console
# register. Each debug build must, which shows the scan still finds such stores. Needs the
# debug and release toolchain-images of both BL1s.
CONSOLE_ADDRS := $(BUILD_DIR)/console_addrs.txt
check-release-console:
	$(MAKE) -C $(BL1_SMU_DIR)/test scenario-addrs SCENARIO_ADDRS=$(CONSOLE_ADDRS)
	@for core in sep smc; do \
	  addr=$$(awk -v k=$$(echo $$core | tr a-z A-Z)_CONSOLE '$$1 == k { print $$2 }' $(CONSOLE_ADDRS)); \
	  dis=$(OCAH_ROOT)/hw/sys/$$core/bl1/build; \
	  python3 $(BL1_SMU_DIR)/test/check_release_console.py --console $$addr --expect \
	    --dis $$dis/debug/$${core}_bl1.dis || exit 1; \
	  python3 $(BL1_SMU_DIR)/test/check_release_console.py --console $$addr \
	    --dis $$dis/release/$${core}_bl1.dis || exit 1; \
	done
	@echo "release BL1 builds store nothing to their consoles"

clean:
	rm -rf $(BUILD_DIR)
