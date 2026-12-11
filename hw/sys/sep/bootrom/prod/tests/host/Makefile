# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# Host unit tests for ROM drivers and platform callbacks. Needs only a host C
# compiler: MMIO goes to a fake register file through mock/rom_mmio.h, which
# shadows the ROM's own, and the drivers a test does not exercise are replaced by
# function-level fakes.

HOST_DIR  := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
PROD_DIR  := $(abspath $(HOST_DIR)/../..)
OCAH_ROOT := $(abspath $(PROD_DIR)/../../../../..)
BUILD     ?= $(HOST_DIR)/build

OCAH_FW_REG_OVERLAY_INCLUDE_DIRS_sep :=
OCAH_FW_REG_OVERLAY_INCLUDE_DIRS_smc :=
include $(OCAH_ROOT)/hw/common/dv/fw/reg_includes.mk
include $(PROD_DIR)/oca_config.mk

# The ROM headers include rom_mmio.h by quoted name, which finds the copy beside
# them before any -I directory. The tests read them through links in ROM_INC,
# which has no rom_mmio.h, so that lookup falls through to mock/.
ROM_INC := $(BUILD)/include
# Objects of ROM sources built with the ROM's own flags, and the headers the ROM
# build generates.
ROM_BUILD := $(BUILD)/rom

CFLAGS := -std=c11 -Wall -Wextra -Werror -pedantic -O1 -g -MMD -MP
SANITIZE ?= -fsanitize=address,undefined -fno-sanitize-recover=all
CPPFLAGS := -DABR_DRV_EXPOSE_STEPS -DTEST_BUILD=1 -DDEBUG -DSEP_ENTROPY_BRINGUP=1 \
	-I$(HOST_DIR)/mock -I$(HOST_DIR) -I$(ROM_INC) -I$(ROM_BUILD) $(OCA_CFLAGS) \
	$(call ocah_fw_reg_includes,sep) $(call ocah_fw_reg_includes,smc)

FAKE_SRCS := $(HOST_DIR)/fake_mmio.c $(HOST_DIR)/fake_abr.c $(HOST_DIR)/fake_fuses.c \
	$(HOST_DIR)/fake_dma.c
ABR_SRCS := $(HOST_DIR)/test_abr_driver.c $(FAKE_SRCS) $(PROD_DIR)/src/abr_driver.c
OCA_SRCS := $(HOST_DIR)/test_oca_platform.c $(FAKE_SRCS) $(HOST_DIR)/fake_hmac.c \
	$(HOST_DIR)/fake_otbn.c $(HOST_DIR)/fake_abr_drv.c $(HOST_DIR)/fake_halt.c \
	$(HOST_DIR)/fake_rom_deps.c $(PROD_DIR)/src/oca_platform.c
SPI_SRCS := $(HOST_DIR)/test_ot_spi_dma.c $(FAKE_SRCS) $(HOST_DIR)/fake_halt.c \
	$(PROD_DIR)/src/sep_ot_spi.c $(PROD_DIR)/src/sep_dma.c
VREC_SRCS := $(HOST_DIR)/test_oca_vrec.c $(HOST_DIR)/fake_halt.c $(PROD_DIR)/src/oca_vrec.c
ABR_TEST := $(BUILD)/test_abr_driver
OCA_TEST := $(BUILD)/test_oca_platform
SPI_TEST := $(BUILD)/test_ot_spi_dma
VREC_TEST := $(BUILD)/test_oca_vrec

# Drivers that include sep.h need the ROM's full register include set, and C11 for
# the static_assert the generated headers close with. The mock is force-included
# so that it, not include/rom_mmio.h, defines the MMIO accessors whichever header
# a source includes first.
ROM_CFLAGS := -std=c11 -Wall -Wextra -Werror -pedantic -O1 -g -MMD -MP
ROM_CPPFLAGS := -DDEBUG -include $(HOST_DIR)/mock/rom_mmio.h -I$(HOST_DIR)/mock -I$(HOST_DIR) \
	-I$(PROD_DIR)/include -I$(ROM_BUILD) $(OCA_CFLAGS) $(call ocah_fw_reg_includes,sep) \
	$(call ocah_fw_reg_includes,smc)

DMA_SRCS := $(HOST_DIR)/test_sep_dma.c $(HOST_DIR)/fake_sep_dma.c $(PROD_DIR)/src/sep_dma.c
DMA_TEST := $(BUILD)/test_sep_dma
DMA_OBJS := $(patsubst %.c,$(ROM_BUILD)/%.o,$(notdir $(DMA_SRCS)))

# rom_mem_clear.c is built once per scrub length: off, the whole of SEP SRAM, and
# longer than SEP SRAM (clamped). Each build links its own copy of the clear and
# of its test, with the shared driver and fake.
SCRUB_LENS := 0 0x40000 0x40004
CLEAR_TESTS := $(foreach n,$(SCRUB_LENS),$(BUILD)/test_rom_mem_clear_$(n))
CLEAR_SHARED_OBJS := $(ROM_BUILD)/fake_sep_dma.o $(ROM_BUILD)/sep_dma.o

.PHONY: all clean
all: $(ABR_TEST) $(OCA_TEST) $(SPI_TEST) $(VREC_TEST) $(DMA_TEST) $(CLEAR_TESTS) \
		scrub-length-must-be-words
	$(ABR_TEST)
	$(OCA_TEST)
	$(SPI_TEST)
	$(VREC_TEST)
	$(DMA_TEST)
	$(foreach t,$(CLEAR_TESTS),$(t) &&) true

# The flags are part of the build: a change to them rebuilds the tests.
$(BUILD)/cflags: FORCE | $(BUILD)
	@echo '$(CC) $(CFLAGS) $(SANITIZE) $(CPPFLAGS)' | cmp -s - $@ || echo '$(CC) $(CFLAGS) $(SANITIZE) $(CPPFLAGS)' > $@

# Relinked whenever a header is added to or removed from the ROM's include/.
$(ROM_INC)/.stamp: $(PROD_DIR)/include | $(BUILD)
	rm -rf $(ROM_INC)
	mkdir -p $(ROM_INC)
	for h in $(filter-out %/rom_mmio.h,$(wildcard $(PROD_DIR)/include/*.h)); do ln -s $$h $(ROM_INC)/; done
	touch $@

ABR_OBJS := $(patsubst %.c,$(BUILD)/%.o,$(notdir $(ABR_SRCS)))
OCA_OBJS := $(patsubst %.c,$(BUILD)/%.o,$(notdir $(OCA_SRCS)))
SPI_OBJS := $(patsubst %.c,$(BUILD)/%.o,$(notdir $(SPI_SRCS)))
VREC_OBJS := $(patsubst %.c,$(BUILD)/%.o,$(notdir $(VREC_SRCS)))
vpath %.c $(HOST_DIR) $(PROD_DIR)/src

$(ABR_TEST): $(ABR_OBJS)
	$(CC) $(SANITIZE) -o $@ $^

$(OCA_TEST): $(OCA_OBJS)
	$(CC) $(SANITIZE) -o $@ $^

$(SPI_TEST): $(SPI_OBJS)
	$(CC) $(SANITIZE) -o $@ $^

$(VREC_TEST): $(VREC_OBJS)
	$(CC) $(SANITIZE) -o $@ $^

$(BUILD)/%.o: %.c $(BUILD)/cflags $(ROM_INC)/.stamp $(ROM_BUILD)/smc_local_base.h | $(BUILD)
	$(CC) $(CFLAGS) $(SANITIZE) $(CPPFLAGS) -c -o $@ $<

-include $(sort $(ABR_OBJS:.o=.d) $(OCA_OBJS:.o=.d) $(SPI_OBJS:.o=.d) $(VREC_OBJS:.o=.d))

$(ROM_BUILD)/cflags: FORCE | $(ROM_BUILD)
	@echo '$(CC) $(ROM_CFLAGS) $(SANITIZE) $(ROM_CPPFLAGS)' | cmp -s - $@ || echo '$(CC) $(ROM_CFLAGS) $(SANITIZE) $(ROM_CPPFLAGS)' > $@

# The same macro-only header the ROM build extracts for vector.S.
SMC_BASE_CONFIG_H := $(firstword $(wildcard $(addsuffix /smc_base_config.h,$(patsubst -I%,%,$(call ocah_fw_reg_includes,smc)))))
ifeq ($(SMC_BASE_CONFIG_H),)
$(error smc_base_config.h not found on the SMC register include path; run make regen-regs)
endif
$(ROM_BUILD)/smc_local_base.h: $(SMC_BASE_CONFIG_H) | $(ROM_BUILD)
	grep -E '^#define SMC_BASE_CONFIG__LOCAL_BASE__BASE_reset 0x[0-9a-fA-F]+$$' "$<" > "$@"

$(DMA_TEST): $(DMA_OBJS)
	$(CC) $(SANITIZE) -o $@ $^

$(ROM_BUILD)/%.o: %.c $(ROM_BUILD)/cflags $(ROM_BUILD)/smc_local_base.h | $(ROM_BUILD)
	$(CC) $(ROM_CFLAGS) $(SANITIZE) $(ROM_CPPFLAGS) -c -o $@ $<

-include $(DMA_OBJS:.o=.d)

define clear_test
$(ROM_BUILD)/scrub_$(1):
	mkdir -p $$@
$(ROM_BUILD)/scrub_$(1)/%.o: %.c $(ROM_BUILD)/cflags $(ROM_BUILD)/smc_local_base.h | $(ROM_BUILD)/scrub_$(1)
	$$(CC) $$(ROM_CFLAGS) $$(SANITIZE) $$(ROM_CPPFLAGS) -DSRAM_SCRUB_BYTES=$(1) -c -o $$@ $$<
$(BUILD)/test_rom_mem_clear_$(1): $(ROM_BUILD)/scrub_$(1)/test_rom_mem_clear.o \
		$(ROM_BUILD)/scrub_$(1)/rom_mem_clear.o $(CLEAR_SHARED_OBJS)
	$$(CC) $$(SANITIZE) -o $$@ $$^
-include $(ROM_BUILD)/scrub_$(1)/*.d
endef
$(foreach n,$(SCRUB_LENS),$(eval $(call clear_test,$(n))))

# A scrub length that is not whole words must not build.
.PHONY: scrub-length-must-be-words
scrub-length-must-be-words: $(ROM_BUILD)/smc_local_base.h
	@if $(CC) $(ROM_CFLAGS) $(ROM_CPPFLAGS) -MF /dev/null -DSRAM_SCRUB_BYTES=0x3 -fsyntax-only \
		$(PROD_DIR)/src/rom_mem_clear.c 2>&1 | grep -q 'must be a whole number of 32-bit words'; then \
		echo "ok   rom_mem_clear.c refuses SRAM_SCRUB_BYTES=0x3"; \
	else echo "FAIL rom_mem_clear.c does not refuse SRAM_SCRUB_BYTES=0x3"; exit 1; fi

$(BUILD) $(ROM_BUILD):
	mkdir -p $@

clean:
	rm -rf $(BUILD)

.PHONY: FORCE
FORCE:
