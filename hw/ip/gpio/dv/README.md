<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. -->

GPIO Pad Shim DV
================

IP-level cocotb bench for the GPIO pad shim (`../rtl/gpio_shim.sv`), running on
the unified DV flow (`tools/dv/run_dv.py`, DUT name `gpio_shim`).

The bench grades the pad shim only. The SMC bench (`--dut smc`) grades the GPIO
controller, the access filter and the interrupt detector.

Layout
------

* `gpio_shim_sim_cfg.toml` — flow configuration (build recipe, cocotb
  framework view, run modes).
* `tb/gpio_shim_tb_top.sv` — testbench top: three shim instances, one for each
  parameter set. The instances share every stimulus input, and each one has its
  own AXI4-Lite register port.
* `tb/gpio_shim_tb_unit.sv` — one shim with its struct ports flattened to pins.
* `cocotb/tests/` — test modules. `gpio_shim_base_test.py` carries the bring-up,
  the resets, the register access and the reference functions.
* `testlists/all.toml` — testlist and groups (`smoke`, `all`).
* `docs/GPIO_SHIM_VPLAN.adoc` — verification plan: every check, the document
  statement it comes from, and the behaviours that are observed and not graded.
* `models/gpio_model.sv` — behavioural pad model. `models/README.adoc` describes
  its ports.

Running
-------

```bash
# Smoke group (default items)
python3 tools/dv/run_dv.py --dut gpio_shim

# Everything
python3 tools/dv/run_dv.py --dut gpio_shim --items all

# One test with waves
python3 tools/dv/run_dv.py --dut gpio_shim --items gpio_shim_strap_test --waves
```

Verilator is the default tool; VCS and Xcelium are available where licensed.

Tests
-----

* `gpio_shim_sanity_test` — the `CONTROL` reset value, its write and read
  behaviour, the primary data path and the primary reset.
* `gpio_shim_strap_test` — the strap latch follows the pad during cold reset and
  holds the level after the release. A primary reset alone does not change it.
* `gpio_shim_electrical_test` — the source of the drive strength, the pull
  settings and the input conditioning, for every combination of cold reset,
  the two LSIO requests and the LSIO disable gate.
* `gpio_shim_hw2_override_test` — the secondary hardware function replaces the
  primary data path, and `force_primary_i` restores it.

Expected behavior is taken from `../doc/architecture.adoc`,
`../doc/memmap.adoc` and `../regs/gpio_ctrl.rdl`.
