<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. -->

Primitive IP-level DV
=====================

IP-level cocotb benches for three primitives, running on the unified DV flow
(`tools/dv/run_dv.py`): the AXI-Lite address demux
`hw/common/ocah_prim/rtl/prim_axil_addr_demux.sv` (DUT name
`prim_axil_addr_demux`), described first, the reference counter
`hw/common/ocah_prim/rtl/prim_refclk_count_w_cdc.sv` (DUT name
`prim_refclk_count_w_cdc`, see [Reference Counter CDC Bench](#reference-counter-cdc-bench))
and the AXI to narrower AXI-Lite converter
`hw/common/ocah_prim/rtl/prim_axi_to_axil_dw.sv` (DUT name
`prim_axi_to_axil_dw`, see [AXI to AXI-Lite Converter Bench](#axi-to-axi-lite-converter-bench)).
The DV root sits outside the `hw/ip/<name>/dv` convention, so the DUTs are
registered in `hw/common/dv/configs/duts.toml`.

Layout
------

* `prim_axil_addr_demux_sim_cfg.toml` — flow configuration (build recipe,
  cocotb framework view, run modes). The build makes Verilator's `USERERROR`
  an error, so a range the demux's static checks reject stops the build.
* `tb/tb_top.sv` — pin-level testbench top (`prim_axil_addr_demux_tb_top`).
  One demux holds five ranges in the 4 KiB page at `0xC000_C000`, and its
  AXI4-Lite slave port is exposed as `axil_*` for the shared AXI VIP's
  AXI4-Lite master. Each range is answered by a `prim_axi_lite_err_slv` set to
  OKAY whose read data names the range, and `range_aw_count[i]` counts the
  write addresses range `i` accepts, so a test sees which range a write
  reached:

  | Range | Offset | Size    | Read data     |
  |-------|--------|---------|---------------|
  | 0     | 0x000  | 0x80    | `0x5107_0000` |
  | 1     | 0x080  | 0x80    | `0x5107_0001` |
  | 2     | 0x100  | 0x100   | `0x5107_0002` |
  | 3     | 0x200  | 0x10    | `0x5107_0003` |
  | 4     | 0x800  | 0x200   | `0x5107_0004` |

  Each range is an aligned power of two. Ranges 0 and 1 are back to back,
  range 2 is twice their size, range 3 is small and range 4 sits past a gap.
  The `any_size` target defines `ADDR_DEMUX_ANY_SIZE_RANGES`, which clears the
  demux's `POW2_RANGES` and moves the ranges to sizes and bases that are not
  aligned powers of two:

  | Range | Offset | Size    |
  |-------|--------|---------|
  | 0     | 0x000  | 0x8C    |
  | 1     | 0x08C  | 0x74    |
  | 2     | 0x100  | 0x104   |
  | 3     | 0x20C  | 0xC     |
  | 4     | 0xC00  | 0x418   |

  Range 4 runs into the next page. The top's `pow2_ranges` output tells the
  tests which set the build holds. Every other address must reach the demux's
  own responder: DECERR, read data `0xBADCAB1E`, and no range counts the write.
* `cocotb/tests/` — test modules; `addr_demux_base_test.py` carries the range
  table, the expected response and range for any address, and the clock,
  reset and VIP bring-up.
* `testlists/all.toml` — testlist and groups (`smoke`, `all`).

The RTL closure comes from the `prim_axil_addr_demux` Bender target plus the
shared `axi_rtl`/`common_cells_rtl` dependency targets.

Running
-------

```bash
# Smoke group (default items)
python3 tools/dv/run_dv.py --dut prim_axil_addr_demux

# Everything
python3 tools/dv/run_dv.py --dut prim_axil_addr_demux --items all --tool verilator
```

Each test's log and `results.xml` land in the `logs/` and `results/`
directories under `build/runs/<run>/<test>@default/seed_<seed>/attempt_<n>/`.

Tests
-----

Each test runs on the `default` and `any_size` targets. Every write is
checked for its response and for the range that counted it.
Each test issues all its writes to a set of addresses before reading them
back, so neither channel's decode can pass on the address the other channel
last carried.

* `addr_demux_smoke_test` — the first and last word of every range (OKAY, the
  range's read data), the words on either side of every range and the last
  word of the page, which include the first and last word of every gap (OKAY
  where that word is in another range, otherwise DECERR with read data
  `0xBADCAB1E`).
* `addr_demux_sweep_test` — every word of the ranges' page and of the pages
  either side of it, then the first word of every range with each address bit
  above the page offset flipped in turn.

Reference Counter CDC Bench
---------------------------

* `prim_refclk_count_w_cdc_sim_cfg.toml` — flow configuration. The Bender
  target `prim_refclk_count_w_cdc` selects the counter and its closure. It defines `OCAH_OT_INC_ASSERT` and passes `--assert`, so
  the counter's assertions are checked.
* `tb/prim_refclk_count_w_cdc_tb_top.sv` — one 64-bit counter with counting
  enabled. Both clocks, the reset and the update port are driven from cocotb.
* `cocotb/tests/refclk_count_reload_test.py` — the reload test.
* `testlists/prim_refclk_count_w_cdc.toml` — the test at three clock ratios.

```bash
python3 tools/dv/run_dv.py --dut prim_refclk_count_w_cdc --items all --tool verilator
```

`refclk_count_reload_test` writes random 64-bit values in three legs: 300
single writes, each followed by a wait until the readback is at or just above
it; 100 runs of three writes exactly eight refclk periods apart; and 100 runs of
three writes, each on the first out_clk cycle the update FIFO accepts one. Two
rules grade every out_clk sample of the readback. It equals the previous sample
or one more, or, while a write is pending, lies within 64 counts above a written
value. For four samples after a refclk edge that changes more than one bit of
the synchronizer input, it equals the sample before that edge.

`+out_clk_ratio=<n>` sets out_clk to n times the refclk frequency; the testlist
runs 1, 2 and 5. At 2 and 5 the test adds `+cdc_instrumentation_enabled=1`,
which lets the synchronizer model delay each changing bit by one destination
cycle at random, so a mixed capture also breaks the first rule. Below 2 the
model can delay one bit over several cycles while the source keeps changing,
which no flop does, so the 1 item runs without it and relies on the second rule.

AXI to AXI-Lite Converter Bench
-------------------------------

* `prim_axi_to_axil_dw_sim_cfg.toml` — flow configuration. The Bender target
  `prim_axi_to_axil_dw` selects the converter; `axi_rtl` and
  `common_cells_rtl` bring its closure.
* `tb/prim_axi_to_axil_dw_tb_top.sv` — one 64-bit to 32-bit converter. The
  write channels of both ports are driven from cocotb, `s_bready` included.
* `cocotb/tests/axi_to_axil_dw_bresp_test.py` — the write response tests.
* `testlists/prim_axi_to_axil_dw.toml` — the testlist.

```bash
python3 tools/dv/run_dv.py --dut prim_axi_to_axil_dw --items all --tool verilator
```

`axi_to_axil_dw_bresp_test` checks that a write is answered with the errors of
its own narrow writes and no others. In every test a response must hold until its
handshake, and no further response may follow in the 32 cycles after the last
expected one:

* `error_stays_with_its_write` — SLVERR for one write and OKAY for the next
  return while a third write still waits for its data. Only the first is
  answered SLVERR.
* `stalled_response_does_not_change` — the same writes, but each response waits
  10 cycles for `s_bready`. The third write gets its data while the response of
  the second one waits, and that response must stay OKAY.
* `split_burst_keeps_its_error` — a 200-beat burst of 64-bit data leaves the
  width converter as two bursts, with an error in the first. The burst is
  answered SLVERR and the write after it OKAY.
* `split_burst_merges_its_errors` — the same burst with an error in the second
  part only, and with SLVERR and DECERR in the two parts in both orders. The
  answer is the one `axi_pkg::resp_precedence` gives: DECERR before SLVERR before
  OKAY.
