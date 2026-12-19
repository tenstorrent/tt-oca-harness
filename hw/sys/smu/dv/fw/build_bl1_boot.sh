#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# Builds what the SMU first-stage boot tests load:
#   - the SEP production Boot ROM (boot_rom.vmem);
#   - the SMC production Boot ROM with the OCA I3C core (release_hci/hex/prod_rom.bin64), and
#     the disassembly in which the checks find its park loop;
#   - the debug SMC production Boot ROM (build/debug/bin/prod_rom.bin) that smu-vp loads;
#   - the SEP BL1 and SMC BL1 boot images;
#   - the PROD and TEST_DEV SEP eFuse images and the default SMC eFuse image.
# Each Makefile picks its own toolchain: RISCV_TOOLCHAIN when its gcc has picolibc, otherwise the
# toolchain container. The eFuse generators need Python 3.11 (tomllib), run through uv.
set -euo pipefail
cd "$(dirname "$0")/../../../../.."

if [ -n "${RISCV_TOOLCHAIN:-}" ] &&
  ! "$RISCV_TOOLCHAIN/riscv64-unknown-elf-gcc" -specs=picolibc.specs \
    -E - </dev/null >/dev/null 2>&1; then
  echo "[bl1_boot] $RISCV_TOOLCHAIN has no picolibc; building in the toolchain container"
  unset RISCV_TOOLCHAIN RISCV_PREFIX
fi

# The toolchain container cannot see the host Python behind the caller's uv environment, and
# uv in it would replace that environment with one that lacks the dv group. The container gets
# its own, as hw/sys/sep/dv/sep_sim_cfg.toml gives it.
toolchain_env=()
if [ -z "${RISCV_TOOLCHAIN:-}" ]; then
  toolchain_env=(-u UV -u VIRTUAL_ENV
    UV_PROJECT_ENVIRONMENT="$PWD/local/bwrap-venv"
    UV_CACHE_DIR="$PWD/local/bwrap-uv-cache"
    UV_PYTHON_INSTALL_DIR="$PWD/local/bwrap-uv-python")
fi
tc_make() { env "${toolchain_env[@]}" make "$@"; }

tc_make -C hw/sys/sep/bootrom/prod toolchain-images
tc_make -C hw/sys/smc/bootrom/prod I3C_CORE=chipsalliance ENABLE_RELEASE_PRINTS=1
tc_make -C hw/sys/smc/bootrom/prod BUILD_TYPE=debug ENABLE_RELEASE_PRINTS=1 toolchain-images
tc_make -C hw/sys/smu/bl1 toolchain-images images

out=hw/sys/smu/dv/build/firmware/bl1_boot
mkdir -p "$out"
efuse_cfg=hw/sys/sep/dv/tb/efuse_preloads/efuse_configurations
uv run --no-project --python 3.11 hw/sys/sep/dv/cocotb/env/sep_generate_efuse_preload.py \
  --emit "$efuse_cfg/sep_efuse_lc_prod.toml" "$efuse_cfg/sep_efuse_lc_test_dev.toml" \
  --output-dir "$out"
uv run --no-project --python 3.11 hw/sys/smc/dv/efuse_preload/generate_efuse_preload.py \
  hw/sys/smc/dv/efuse_preload/configurations/default_efuse.toml \
  --output_file "$out/smc_efuse_generated.hex"
