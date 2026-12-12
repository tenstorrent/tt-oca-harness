# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

# Reference SEP BL1.
#
#   make                          # debug build: build/debug/sep_bl1.{elf,bin,dis}
#   make BUILD_TYPE=release       # defines SMU_BL1_RELEASE, no console
#   make RISCV_TOOLCHAIN=<bin>    # build on the host instead of the toolchain container
#   make check-release-override   # passes only if release builds refuse each timeout override
#
# EXTRA_DEFINES and NAME build variants, such as the short-limit images the timeout scenarios
# use; release builds refuse a limit override.

BUILD_TYPE    ?= debug
NAME          ?= sep_bl1
EXTRA_DEFINES ?=

SEP_BL1_DIR := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
OCAH_ROOT   ?= $(abspath $(SEP_BL1_DIR)/../../../..)
OCAH_DOCKER_RUN := $(OCAH_ROOT)/scripts/docker-run.sh
SEP_ROM_DIR := $(OCAH_ROOT)/hw/sys/sep/bootrom/prod
SMU_BL1_DIR := $(OCAH_ROOT)/hw/sys/smu/bl1

BUILD_DIR ?= $(SEP_BL1_DIR)/build
OUT_DIR   ?= $(BUILD_DIR)/$(BUILD_TYPE)

include $(SEP_ROM_DIR)/oca_config.mk
OCAH_FW_REG_OVERLAY_INCLUDE_DIRS_sep :=
OCAH_FW_REG_OVERLAY_INCLUDE_DIRS_smc :=
include $(OCAH_ROOT)/hw/common/dv/fw/reg_includes.mk

RISCV_TOOLCHAIN ?=
_TC_PREFIX := $(if $(RISCV_TOOLCHAIN),$(RISCV_TOOLCHAIN)/)
GCC := $(_TC_PREFIX)riscv64-unknown-elf-gcc
OC  := $(_TC_PREFIX)riscv64-unknown-elf-objcopy
OD  := $(_TC_PREFIX)riscv64-unknown-elf-objdump

ARCH := rv32im_zicsr
ABI  := ilp32
PICOLIBC_SPECS ?= picolibc.specs
ARCHFLAGS := -march=$(ARCH) -mabi=$(ABI) -mno-relax

ifeq ($(BUILD_TYPE),debug)
  BUILD_DEFINES := -DDEBUG=1
else ifeq ($(BUILD_TYPE),release)
  BUILD_DEFINES := -DSMU_BL1_RELEASE=1 -DNDEBUG=1
else
  $(error BUILD_TYPE must be debug or release, not $(BUILD_TYPE))
endif

# The SEP ROM's SHA-256, secure DMA and entropy bring-up drivers, reused unchanged.
SEP_BL1_REUSED_ROM_SRCS := $(SEP_ROM_DIR)/src/hmac_sha256.c $(SEP_ROM_DIR)/src/sep_dma.c \
	$(SEP_ROM_DIR)/src/sep_entropy.c

REG_INCLUDE_DIRS := $(call ocah_fw_reg_includes,sep) $(call ocah_fw_reg_includes,smc)
GEN_DIR := $(OUT_DIR)/gen
INCLUDES := -I$(SEP_BL1_DIR)/include -I$(SMU_BL1_DIR)/include -I$(SEP_ROM_DIR)/include \
	-I$(GEN_DIR) $(OCA_CFLAGS) $(REG_INCLUDE_DIRS)

# sep_smc_map.h takes the SMC LOCAL_BASE reset value from a macro-only header, as the SEP ROM
# build makes it.
SMC_BASE_CONFIG_H := $(firstword $(wildcard $(addsuffix /smc_base_config.h,$(patsubst -I%,%,$(REG_INCLUDE_DIRS)))))
SMC_LOCAL_BASE_H := $(GEN_DIR)/smc_local_base.h

# A forced park restarts SMC hart 0 in the SMC Boot ROM's park loop, whose address comes from
# the disassembly of the ROM the part runs. The virtual platform runs the debug ROM.
SMC_ROM_DIS ?= $(OCAH_ROOT)/hw/sys/smc/bootrom/prod/build/debug/disasm/prod_rom.dis
SMC_ROM_PARK_H := $(GEN_DIR)/smc_rom_park.h

CFLAGS := -std=c11 -Os -g $(ARCHFLAGS) $(BUILD_DEFINES) $(EXTRA_DEFINES) $(INCLUDES) \
	-ffreestanding -fno-builtin -fno-common -ffunction-sections -fdata-sections \
	-Wall -Wextra -Werror --specs=$(PICOLIBC_SPECS) -MMD -MP
LDFLAGS := $(ARCHFLAGS) -nostdlib -nostartfiles -static \
	-Wl,--gc-sections -Wl,--no-relax -Wl,--orphan-handling=error -Wl,-Map=$(OUT_DIR)/$(NAME).map

SRCS := $(SEP_BL1_DIR)/src/start.S \
	$(addprefix $(SEP_BL1_DIR)/src/,main.c status.c handoff.c measure.c message.c \
	  secure_state_cmp.c secure_state.c zones.c ring.c csrng.c dma_guard.c stage.c \
	  smc_park_release.c mailbox.c warm.c) \
	$(SEP_BL1_REUSED_ROM_SRCS) $(OCA_LIB_SRCS)
OBJ_DIR := $(OUT_DIR)/obj/$(NAME)
OBJS := $(foreach s,$(SRCS),$(OBJ_DIR)/$(basename $(notdir $(s))).o)

# The SEP ROM builds its drivers without -Wextra; a release build compiles their console calls
# away and leaves parameters unused.
$(foreach s,$(SEP_BL1_REUSED_ROM_SRCS),$(OBJ_DIR)/$(basename $(notdir $(s))).o): \
	CFLAGS += -Wno-unused-parameter

# Compile-only checks of the contract against the ROMs' own headers.
CONST_CHECKS := $(SEP_BL1_DIR)/src/check_rom_consts.c $(SMU_BL1_DIR)/test/check_smc_rom_consts.c
SMC_ROM_DIR  := $(OCAH_ROOT)/hw/sys/smc/bootrom/prod
CONST_CHECK_INCLUDES := -I$(SMC_ROM_DIR)/include -I$(SMC_ROM_DIR)/lib/include

ELF := $(OUT_DIR)/$(NAME).elf
BIN := $(OUT_DIR)/$(NAME).bin
DIS := $(OUT_DIR)/$(NAME).dis

vpath %.c $(sort $(dir $(SRCS)))
vpath %.S $(SEP_BL1_DIR)/src

.PHONY: all toolchain-images toolchain-images-build check-consts check-release-override \
	check-release-override-build clean
all: toolchain-images

# Runs target $(1) with RISCV_TOOLCHAIN when it is set, otherwise in the toolchain container.
define in_toolchain
@if [ -n "$(RISCV_TOOLCHAIN)" ]; then \
	  $(MAKE) -f $(SEP_BL1_DIR)/Makefile $(1); \
	elif [ -x "$(OCAH_DOCKER_RUN)" ]; then \
	  echo "[sep_bl1] RISCV_TOOLCHAIN is unset; building in the OCAH toolchain container"; \
	  env -u RISCV_TOOLCHAIN -u MAKEFLAGS -u MFLAGS \
	    "$(OCAH_DOCKER_RUN)" run-here \
	    $(MAKE) -f "$(SEP_BL1_DIR)/Makefile" \
	    BUILD_TYPE="$(BUILD_TYPE)" NAME="$(NAME)" EXTRA_DEFINES="$(EXTRA_DEFINES)" \
	    BUILD_DIR="$(BUILD_DIR)" OUT_DIR="$(OUT_DIR)" $(1); \
	else \
	  echo "error: scripts/docker-run.sh is required when RISCV_TOOLCHAIN is unset" >&2; \
	  exit 1; \
	fi
endef

toolchain-images:
	$(call in_toolchain,toolchain-images-build)

toolchain-images-build: check-consts $(ELF) $(BIN) $(DIS)

$(SMC_LOCAL_BASE_H): $(SMC_BASE_CONFIG_H)
	@mkdir -p $(@D)
	grep -E '^#define SMC_BASE_CONFIG__LOCAL_BASE__BASE_reset 0x[0-9a-fA-F]+$$' "$<" > "$@"

$(SMC_ROM_PARK_H): $(SMC_ROM_DIS) $(SMU_BL1_DIR)/test/park_addr.py
	@mkdir -p $(@D)
	python3 $(SMU_BL1_DIR)/test/park_addr.py --dis "$<" --out "$@"

$(SMC_ROM_DIS):
	@echo "error: $@ is missing; build the SMC Boot ROM first:" \
	  "make -C hw/sys/smc/bootrom/prod BUILD_TYPE=debug" >&2; exit 1

$(OBJS): $(SMC_LOCAL_BASE_H) $(SMC_ROM_PARK_H)

# Objects also depend on the compiler and the flags, which Make does not track by itself. The
# stamp is rewritten only when either changes.
BUILD_STAMP := $(OBJ_DIR)/build.stamp
BUILD_ID = $(shell $(GCC) --version 2>/dev/null | head -1) $(CFLAGS)
$(OBJS): $(BUILD_STAMP)
$(BUILD_STAMP): FORCE
	@mkdir -p $(@D)
	@printf '%s\n' '$(subst ','\'',$(BUILD_ID))' > $@.new
	@if cmp -s $@.new $@; then rm -f $@.new; else mv $@.new $@; fi
FORCE:

check-consts: $(SMC_LOCAL_BASE_H)
	@for f in $(CONST_CHECKS); do \
	  $(GCC) $(filter-out -MMD -MP,$(CFLAGS)) $(CONST_CHECK_INCLUDES) -fsyntax-only $$f || exit 1; \
	done

# A release build of the contract header compiles, and each limit override stops it at the
# header's own #error.
check-release-override:
	$(call in_toolchain,check-release-override-build)

RELEASE_PROBE = echo '\#include "smu_bl1_contract.h"' | \
	$(GCC) -x c -std=c11 $(ARCHFLAGS) $(INCLUDES) -DSMU_BL1_RELEASE=1 -fsyntax-only -

check-release-override-build: $(SMC_LOCAL_BASE_H)
	@$(RELEASE_PROBE)
	@for d in SMU_BL1_CONFIRM_TIMEOUT_US SMU_BL1_PARK_TIMEOUT_US; do \
	  if $(RELEASE_PROBE) -D$$d=1000 2>$(OUT_DIR)/release_probe.log; then \
	    echo "error: a release build accepted -D$$d=1000" >&2; exit 1; \
	  fi; \
	  grep -q 'release builds use the default' $(OUT_DIR)/release_probe.log || { \
	    cat $(OUT_DIR)/release_probe.log >&2; exit 1; }; \
	done
	@echo "release builds refuse both timeout overrides"

$(OBJ_DIR)/%.o: %.S
	@mkdir -p $(@D)
	$(GCC) $(CFLAGS) -c -o $@ $<

$(OBJ_DIR)/%.o: %.c
	@mkdir -p $(@D)
	$(GCC) $(CFLAGS) -c -o $@ $<

$(ELF): $(OBJS) $(SEP_BL1_DIR)/link/bl1.ld
	$(GCC) $(LDFLAGS) -T $(SEP_BL1_DIR)/link/bl1.ld -o $@ $(OBJS) -lgcc

$(BIN): $(ELF)
	$(OC) -O binary $< $@

$(DIS): $(ELF)
	$(OD) -d -S $< > $@

clean:
	rm -rf $(BUILD_DIR)

-include $(OBJS:.o=.d)
