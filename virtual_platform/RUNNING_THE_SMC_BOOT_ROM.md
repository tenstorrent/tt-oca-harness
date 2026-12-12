# Running the SMC boot ROM on `smc-vp`

How to load the SMC production boot ROM
(`hw/sys/smc/bootrom/prod`) into the modeled boot ROM and run it on the
virtual platform — and, just as importantly, what you will and will not be
able to see once it runs.

Everything below was verified against `tt-oca-harness-model` at `a059a25` on 2026-12-11.

---

## TL;DR

```bash
# 1. Build the debug ROM, which prints. It compiles against picolibc, which most host
#    RISC-V toolchains lack; the Makefile builds in the container when RISCV_TOOLCHAIN is
#    unset. make -C virtual_platform smc-rom-build does the same.
make -C hw/sys/smc/bootrom/prod BUILD_TYPE=debug ENABLE_RELEASE_PRINTS=1 toolchain-images

# 2. Copy the SMC ini and point it at the ROM image, in its [string] section:
#      dut.bootrom.init_file : <abs path>/hw/sys/smc/bootrom/prod/build/debug/bin/prod_rom.bin
cp virtual_platform/tt-oca-harness-model/vp/platform/smc/config/smc_platform_vp.ini my_rom.ini

# 3. Run with `none` for the ELF: the harts start at the boot ROM base, 0xC0040000.
smc-vp my_rom.ini none 20 --uart-live
```

`smc-vp` comes from `make -C virtual_platform smc-vp`; `make env` puts it on
`PATH`. To run the ROM as part of the SMU first-stage boot, with the SEP Boot ROM and
both BL1s, see [Running the SMU boot on `smu-vp`](#running-the-smu-boot-on-smu-vp).

---

## Why this works: the pieces line up by design

| | Linker script (`linker/smc/smc_rom.ld`) | VP (`vp/platform/smc/src/smc_platform.cpp`) |
|---|---|---|
| ROM | `rom @ 0xc0040000`, 128 K | `A_BOOTROM = 0xC0040000`, window `0x20000` |
| RAM | `testram @ 0xc0060000`, 1 M | `A_SCRATCH = 0xC0060000`, window `0x100000` |

Exact matches, both base and size.

The 128 K ROM image is also **self-sufficient**: `.data` is placed
`>testram AT>rom`, i.e. its load address is in ROM and its run address is in
testram, with `metal_segment_data_source_start = LOADADDR(.data)`. The ROM's
own startup copies it across, and `.bss` is `NOLOAD`. So preloading the ROM
image is all the memory setup that is needed — you do **not** need the ELF
loaded anywhere.

---

## The two knobs that matter

### `dut.bootrom.init_file` — the ROM contents

The modeled boot ROM is a **read-only** memory preloaded at elaboration; writes
to it are ignored by design. It takes its contents from a CCI parameter:

```ini
[string]
dut.bootrom.init_file        : /abs/path/to/prod_rom.bin
dut.bootrom.init_file_format : auto
```

`auto` picks `bin` for `.img`/`.bin` filenames and `hex` otherwise, so the
`prod_rom.bin` the ROM build already emits works as-is. (`make -C
hw/sys/smc/bootrom/prod` also produces `.hex`, `.preload.hex`, `.ecc.hex` and
`.bin64` if you need a different format.)

Confirm it took effect — the model logs what it loaded:

```
Info: dut.bootrom: bootrom instantiated: size_bytes=131072,
      init_file="/.../prod_rom.bin", init_file_format=bin, access_delay_ns=1
```

If you see `init_file=""` and `init_file_format=hex`, your ini was not read at
all. `smc-vp` warns and continues in that case:
`WARNING: cannot open ini '...' (skipping)`.

### `dut.cluster.isa` — the harts' instruction set

The shipped ini sets the cluster's ISA, which the ROM is built against:

```ini
[string]
dut.cluster.isa : rv64imafdcsu_zba_zbb_zbs
```

Keep it when you copy the ini.

---

## The ELF argument

`smc-vp <ini> <elf|none> [sim_time_ms] [--uart-live] [--uart-interactive]`. With `none`
nothing is loaded and the harts start at the boot ROM base, which is what the ROM needs:

```
smc-vp: no ELF; cores start at the boot ROM base 0xc0040000
```

With an ELF, `smc-vp` loads it into the ISS's fast memory, `[0x80000000, 0x90000000)`,
and starts the harts at its entry point; `dut.cluster.reset_pc` in the ini overrides that.
Do not pass `prod_rom.elf`: its segments are at `0xC004xxxx` and `0xC006xxxx`, outside fast
memory, and loading them before `sc_start()` aborts elaboration:

```
Error: /OSCI_TLM-2/multi_socket: dut.front_port_router.tgt:
  Call to b_transport without a registered callback for b_transport.
```

---

## Seeing what the ROM is doing

### The ROM has no UART console

`simputs()` / `simputshex*()` (`lib/src/virt_console.c`) do not touch a UART.
They pack ASCII or hex into a 32-bit word and write it to **cpu_ctrl
`SCRATCH[2]`** (`0xC0039090` = `SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR(2)` in `smc_addr.h`),
leaving a testbench to decode it. POST codes go the same way to `SCRATCH[1]`
(`0xC0039088`).

The wire format, for reference:

```
[31:8] payload   [7:4] reserved   [3:1] opcode   [0] duplicate-detect toggle

opcode 0 = ASCII : up to 3 bytes at [15:8],[23:16],[31:24], NUL-terminated
opcode 1 = HEX16 : 16-bit value at [23:8], as 4 lowercase hex digits
opcode 2 = DEC24 : 24-bit value at [31:8], as decimal
```

Bit 0 is flipped by the firmware when it re-sends an otherwise identical word;
it is not part of the opcode or payload.

The VP now decodes this and prints whole lines:

```
[SMC_VCONSOLE] <text>
```

It is on by default and can be turned off with `dut.cluster.vconsole_enable :
false` in the `[bool]` section. See "Model changes this needed" below.

A line with no trailing newline still appears — it is flushed when the cluster
is destroyed. (Not from `end_of_simulation()`: SystemC only calls that from
`sc_stop()`, which the ordinary time-limited run never reaches.)

### Prints are compiled out by default

`simputs` is a no-op unless `DEBUG` is defined. For a release ROM build, ask
for it explicitly:

```bash
./scripts/docker-run.sh run-here \
  make -C hw/sys/smc/bootrom/prod ENABLE_RELEASE_PRINTS=1 clean all
```

(`ENABLE_RELEASE_PRINTS=1` adds `-DDEBUG=1`. Plain `BUILD_TYPE=debug` defines
it too, but produces a much larger image.)

### What a standalone run shows

The debug ROM prints its progress, then stops at the lifecycle check:

```
[SMC_VCONSOLE] === SMC Production ROM v1.0 ===
[SMC_VCONSOLE] [MAIN] POST codes and scratchpad initialized
[SMC_VCONSOLE] [MAIN] SEP safe SRAM region information configured
[SMC_VCONSOLE] [MAIN] SRAM initialization status signaled to SEP
[SMC_VCONSOLE] [MAIN] Reading hardware straps and fuses
[SMC_VCONSOLE] [error] Device is in invalid mode
```

That is expected in `smc-vp`: the SMC's lifecycle comes from the SEP, and `smc-vp` has
none, so the ROM reads an invalid lifecycle, reports it and parks hart 0. `smu-vp` supplies
it.

---

## Gotchas worth knowing

**Use 32-bit MMIO accesses.** A byte store to a modeled peripheral does not
fault gracefully — it kills the process inside the ISS:

```
Hart.hpp:3268: void WdRiscv::Hart<URV>::memWrite(...):
  Assertion `0 && "Error: Assertion failed"' failed.
```

The test firmware's `REG_WRITE` is `uint32_t` for this reason, and the ROM's
`write_scratch()` is a `volatile uint32_t *` store.

**UART0 needs initialising before TX.** `sw/smc-vp-tests/common/start.S` does
it in `uart_init` (8N1, divisor 1) before `main`. Skipping it gives you a
silent UART, or a hang if you poll `LSR.THRE`:

```asm
li t0, 0xC0006100
li t1, 0x80    ; sw t1, 0x0C(t0)   # LCR: DLAB=1
li t1, 0x01    ; sw t1, 0x00(t0)   # DLL = 1
sw zero, 0x04(t0)                  # DLM = 0  -> divisor 1
li t1, 0x03    ; sw t1, 0x0C(t0)   # LCR: 8N1, DLAB=0
```

**Park the other harts.** The cluster runs four harts, all from the same reset
vector. Test firmware gates on `mhartid` and spins the rest in `wfi`; without
that, four copies of your output interleave.

**Keep the ini inside the repo if you use the container.**
`docker-run.sh run-here` bind-mounts only the repository, so an ini under
`/tmp` or a scratch directory is invisible inside the container and you get
`WARNING: cannot open ini`. Either keep it in the tree or use a natively built
`smc-vp`.

---

## Running the SMU boot on `smu-vp`

`smu-vp <smc-ini> <smc-elf|none> <sep-ini> <sep-elf> [sim_time_ms]` runs the SMC and the SEP
in one process. The SMU first-stage boot scenarios drive it:

```bash
make -C virtual_platform smu-test-boot                    # all of them
make -C virtual_platform smu-test-boot SMU_BOOT_ARGS=smc_sram_secure_boot
```

`smu-test-boot` builds the SEP Boot ROM, the debug SMC Boot ROM and both BL1s, packs the
boot images (`hw/sys/smu/bl1`), and runs `tests/smu_boot` through `sepvp/smu_harness.py`.
The harness passes `none` for the SMC ELF, stages the boot image in SMC SRAM, and selects
the PROD or TEST_DEV SEP configuration. The knobs it uses to stand in for an OCCP host, to
force park paths, to corrupt state at a named status or to warm-reset the SEP are listed
in the model's `vp/platform/smu/docs/README.md` ("Test knobs").

---

## Reference

| Thing | Where |
|---|---|
| ROM sources / build | `hw/sys/smc/bootrom/prod` (`README.adoc`, `Makefile`) |
| ROM memory layout | `hw/sys/smc/bootrom/prod/linker/smc/smc_rom.ld` |
| ROM scratch/console addresses | `hw/sys/smc/bootrom/prod/include/smc_rom_defs.h`, `lib/src/virt_console.c` |
| Authoritative cpu_ctrl map | `hw/sys/smc/regs/blocks/cpu_ctrl/cpu_ctrl.rdl` |
| VP address map | `…/vp/platform/smc/src/smc_platform.cpp` (`A_*` constants, `add_route` calls) |
| VP CLI + ini handling | `…/vp/platform/smc/main.cpp`, `…/vp/platform/smu/main.cpp` |
| Default SMC ini | `…/vp/platform/smc/config/smc_platform_vp.ini` (`smc_smu_vp.ini` under `smu-vp`) |
| SMU knobs and configurations | `…/vp/platform/smu/docs/README.md` |
| Boot ROM model | `…/smc/peripherals/bootrom/include/bootrom.h` |
| Console decoder | `…/common/include/virt_console_decoder.h` |
| Building the VPs | `virtual_platform/README.md`, `make -C virtual_platform help` |
