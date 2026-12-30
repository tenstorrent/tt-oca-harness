# GPIO

Programmable GPIO used by the SMC for straps and general I/O.

## Documentation

Authoritative description and register maps: `hw/ip/gpio/doc/` (published in the TRM).

## Location

- RTL: `hw/ip/gpio/rtl/`
- Registers: `hw/ip/gpio/regs/`

## Verification

Block-level bench of the pad shim on the unified DV flow: `dv/README.md`
(`python3 tools/dv/run_dv.py --dut gpio_shim`). SMC DV covers the GPIO controller.
