<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. -->

# SEP BL1

Reference first-stage bootloader for the SEP. The SEP Boot ROM authenticates the boot image,
copies SEP BL1 into ICCM and runs it. SEP BL1 stages the SMC BL1 image from the same payload
into SMC SRAM, measures it and releases SMC hart 0 into it. `hw/sys/smu/bl1` holds the stage
contract the two BL1s share and builds the boot images that carry both. `doc/index.adoc` is
the stage document, an appendix of the Programmer's Guide.

## Build

```bash
make -C hw/sys/sep/bl1                        # debug: build/debug/sep_bl1.{elf,bin,dis}
make -C hw/sys/sep/bl1 BUILD_TYPE=release     # no console, default time limits only
make -C hw/sys/sep/bl1 check-release-override # release refuses each time-limit override
```

Build the SMC Boot ROM first (`make -C hw/sys/smc/bootrom/prod BUILD_TYPE=debug
ENABLE_RELEASE_PRINTS=1 toolchain-images`): SEP BL1 takes the address of the ROM's park loop
from its disassembly, `SMC_ROM_DIS`. With `RISCV_TOOLCHAIN` unset the build runs in the OCAH
toolchain container, as the SEP Boot ROM's does. Every build first compiles the contract header against the SEP and SMC Boot ROM
headers, so a value the two sides disagree on stops it.

## Layout

| Path | Contents |
|---|---|
| `include/` | Stage logic interfaces, status values (`sep_bl1_status.h`) and `bl1_state` |
| `src/` | Start-up, stage logic and the hardware-facing steps |
| `link/bl1.ld` | Code in ICCM; data in DCCM below `bl1_state` and `bl0_state` |

`src/handoff.c`, `measure.c`, `message.c`, `secure_state_cmp.c` and `zones.c` touch no
hardware, and `csrng.c`, `ring.c` and `dma_guard.c` run against a fake register bus;
`make -C hw/sys/smu/bl1 host-test` tests all of them on the host.
