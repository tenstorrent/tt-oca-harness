<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. -->

Entropy Source DV
=================

IP-level cocotb bench for the entropy source, running on the unified DV flow
(`tools/dv/run_dv.py`, DUT name `entropy_source`).

Layout
------

* `entropy_source_sim_cfg.toml` — flow configuration, build recipe, cocotb
  framework view, and run modes.
* `tb/tb_top.sv` — pin-level testbench top (`entropy_source_tb_top`): the
  AXI4-Lite CSR port is flattened as `axil_*` pins for the AXI VIP, while
  deterministic leaf harnesses expose FIFO, health-test, decorrelator,
  conditioner, noise-source, sampler-clock, and debug-monitor behavior.
* `cocotb/models/` — entropy-source DV models for noise, decorrelation, BIW,
  and SHA conditioning. SEP system DV imports these models.
* `cocotb/tests/` — test modules; `entropy_source_base_test.py` carries the
  bench setup and AXI sequencer, while `entropy_source_scenarios.py` and
  `entropy_source_register_scenarios.py` carry reusable scenario helpers.
* `testlists/all.toml` — testlist and groups (`smoke`, `all`).

Zero-delay ring oscillators carry no defined noise in simulation, so the bench
drives the production DUT's noise lanes from a model seeded with the test seed
(`dut_rosc_noise_inject`, selected while `dut_rosc_noise_inject_enable` is
high, which `EntropySourceTb` sets from reset). The DUT generates its own stream
from those lanes. The health tests reset to enabled, and
`EntropySourceTb.configure_fast_path` disables them unless the caller passes
`health_enable`. A test that needs a known stream holds lanes at a constant with
the model's `stuck0`/`stuck1` lane modes (`EntropySourceTb.set_noise`).
`dut_rosc_noise_detune` and
`dut_rosc_shared_detune` are monitor taps of the DUT's `rosc_ctrl_o` detune
controls.

The RTL closure comes from the `entropy_source` Bender target plus the
`axi_rtl` and `common_cells_rtl` dependency targets. Register transactions use
the AXI4-Lite VIP, and register expectations come from the generated Python
register header.

Running
-------

```bash
# CSR and interrupt smoke test
python3 tools/dv/run_dv.py --dut entropy_source

# Complete IP-level suite
python3 tools/dv/run_dv.py --dut entropy_source --items all

# One scenario with waves
python3 tools/dv/run_dv.py --dut entropy_source \
  --items entropy_source_fifo_test --waves
```

Verilator is the default simulator. VCS and Xcelium are supported where
licensed. Under four-state simulators the pin-level harness disables the
assertions of each `prim_count` instance in the standalone FIFO and
health-test instances, whose `AssertConnected_A` needs an alert-binding
declaration that only the production DUT makes, and the SHA-256 mode-flag
assertions of both SHA-256 instances. All other assertions stay enabled. The
suite still observes the standalone FIFO and health-test error outputs
directly.

Tests
-----

* `entropy_source_sanity_test` — reset defaults, AXI4-Lite access, interrupt
  injection, and status clearing.
* `entropy_source_register_walk_test` and `entropy_source_axi_random_test` —
  generated CSR-map walking and randomized AXI4-Lite transactions.
* `entropy_source_decorrelator_modes_test` — bypass-mask classes, sampling
  rates, byte masks, a bypass change between enables and disable, graded on the
  standalone leaf decorrelators against the decorrelator model every cycle; and
  the production DUT's BIW word on `FIFO_RDATA` for lane patterns whose result
  does not depend on which lanes feed each `gf_muladd` input. The lane-to-byte assignment has no
  specification source, so the test logs it and does not grade it.
* `entropy_source_fifo_test` — ordering, wraparound, simultaneous traffic,
  flush, overflow, underflow, parity, hardened pointer operation, and security
  alerts.
* `entropy_source_health_test` and
  `entropy_source_health_algorithms_test` — repetition,
  adaptive-proportion, and Markov thresholds, boundaries, recovery,
  interrupts, and oscillator tuning; the count CSRs, the real-decorrelator
  path, manual detune, and autotune after a real lane failure run on the
  production DUT.
* `entropy_source_sampling_test` — ring-noise enable/detune behavior and
  sample-clock division.
* `entropy_source_debug_monitor_test` — signal selection and divider
  boundaries.
* `entropy_source_downsample_rate_test` — `CTRL.DOWNSAMPLE_RATE` storage, the
  leaf decorrelator divider, and on the production DUT the compressor-bypass
  stream push count for rates 0, 1 and 7.
* `entropy_source_pipeline_integration_test` — on the production DUT, the
  decorrelator, BIW, SHA-256 and FIFO path graded as digest words on
  `FIFO_RDATA` with every lane carrying the same constant stream, which cannot
  show word loss or reordering within a SHA block, the BIW byte order, or the
  SHA input byte order; and leaf legs that
  chain the standalone decorrelator, SHA-256 and FIFO leaves through the bench
  (the model packs the observed samples in the compressor-bypass word order).
* `entropy_source_conditioning_test` — SHA-256 conditioning, bypass, an enable
  cleared mid-block, and status counters.
* `entropy_source_integrated_test` — production-DUT entropy generation,
  compressor-bypass FIFO byte and word order, AXI4-Lite FIFO auto-pop and write
  gating, the FIFO access gate (`fifo_access_en_i`) on all three readable
  FIFOs, hardware-sourced FIFO and health interrupts, hardened-pointer and
  parity fault propagation, health counters and recovery, the 32-bit health
  test held off in compressor bypass, automatic tuning, SHA progress,
  debug-monitor routing, and downsampling.

SEP-level entropy bring-up, FIPS locking, watermark arming, alert delivery,
entropy-pool integration, and coordinated reset remain in `hw/sys/sep/dv`.
Those tests import `cocotb/models/` rather than keeping subsystem-local copies.
