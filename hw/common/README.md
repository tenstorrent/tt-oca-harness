# hw/common

Shared RTL, packages, and bus infrastructure used across OCAH subsystems. The
primitive libraries under this directory sit beside vendored OpenTitan
`prim` / `prim_generic` sources; together they are the cell inventory product
RTL and DV flows compile against.

| Path | Role |
|------|------|
| [`ocah_prim_generic/`](ocah_prim_generic/) | Behavioral standard cells a synthesis flow swaps one-for-one with a technology library |
| [`ocah_prim/`](ocah_prim/) | Composed TT building blocks with no OpenTitan counterpart |
| [`tc_sync.sv`](tc_sync.sv) | Synchronizer for the vendored PULP `common_cells` — not product RTL |
| [`rstgen_bypass.sv`](rstgen_bypass.sv) | PULP `common_cells` reset synchronizer shim for vendored code — not product RTL |
| [`axi/`](axi/), [`tlul/`](tlul/), [`ot_chip_cfg/`](ot_chip_cfg/), … | Shared buses, packages, and integration helpers |

## Primitive layering

OpenTitan ships the baseline leaf cells (`prim_flop_2sync`, `prim_clock_gating`,
`prim_buf`, …) under `vendor/lowRISC/opentitan/.../prim_generic/`. OCAH adds
TT-only cells in two further layers rather than duplicating what OpenTitan
already provides.

```
Product RTL and TT blocks
        │
        ├─► OpenTitan prim / prim_generic     (2-stage sync, gates, flops, …)
        │
        ├─► ocah_prim wrappers & composed CDC  (prim_sync3/4*, reset sync, autohs, …)
        │         │
        │         └─► ocah_prim_generic leaf cells (prim_flop_3sync*, gates, latch, …)
        │
        └─► tc_sync, rstgen_bypass  (vendored PULP code only — see below)
```

Nothing in [`ocah_prim/`](ocah_prim/) or [`ocah_prim_generic/`](ocah_prim_generic/)
reimplements a cell that already exists in OpenTitan `prim_generic`. When
OpenTitan has the primitive, instantiate it.

The exhaustive list of behavioral leaf cells an adopter must technology-map at
synthesis (`not(synth)`, 27 modules across OpenTitan and `ocah_prim_generic`) lives
in [`ocah_prim_generic/README.md`](ocah_prim_generic/README.md#technology-swap-inventory).

## CDC and synchronizers

Synchronizer-related sources split by caller and by abstraction:

| Layer | Location | Instantiate from |
|-------|----------|------------------|
| OpenTitan 2-stage leaf | `vendor/.../prim_generic/rtl/prim_flop_2sync.sv` | TT product RTL for a plain 2-FF sync |
| TT 3/4-stage leaf flops | [`ocah_prim_generic/rtl/`](ocah_prim_generic/rtl/) | Only inside TT wrappers or tech-aware leaf logic |
| TT width / CDC wrappers | [`ocah_prim/rtl/`](ocah_prim/rtl/) (`prim_sync3`, `prim_sync3r`, `prim_sync4`, `prim_sync4r`, …) | TT product RTL when a parametrized multi-bit sync or simulation CDC instrumentation is needed |
| Composed CDC blocks | [`ocah_prim/rtl/`](ocah_prim/rtl/) (`prim_sync_reset`, `prim_sync_data_autohs`, `prim_sync3_pulse`, …) | TT product RTL for reset crossing, coherent multi-bit transfer, or pulse crossing |
| PULP adapter | [`tc_sync.sv`](tc_sync.sv) | **Never** — compiled only for vendored `common_cells` |
| PULP adapter | [`rstgen_bypass.sv`](rstgen_bypass.sv) | **Never** — compiled only for the vendored `riscv-dbg` `tdr2axi` bridge |

Product RTL must not instantiate `tc_sync`. It implements the
`tech_cells_generic` synchronizer that the PULP CDC cells (`cc_cdc_fifo_gray`,
`cc_cdc_4phase`, …) instantiate, built from OpenTitan and TT primitives instead
of a generic flop chain, so `tech_cells_generic` is not vendored.

Flows pass `-t common_cell_sync_shim`, which also leaves out the legacy `sync`
wrapper in `common_cells`; see
[`vendor/pulp-platform/common_cells/Bender.yml`](../vendor/pulp-platform/common_cells/Bender.yml).

Product RTL must not instantiate `rstgen_bypass` either; use `prim_sync_reset`.
The vendored `common_cells` manifest does not compile the upstream
`rstgen_bypass`, which needs a technology clock mux cell that is not in the tree.
[`rstgen_bypass.sv`](rstgen_bypass.sv) has the upstream module name, parameter and
ports and wraps `prim_sync_reset`, so the reset synchronizers of `tdr2axi` use the
TT reset synchronizer and its scan bypass. The root `Bender.yml` lists the file
for the `dtp` target.

## Where to add new code

| Need | Add to |
|------|--------|
| Same job as an OpenTitan `prim_*` / `prim_generic` cell | The TT OpenTitan fork (`tenstorrent/tt-opentitan`), repinned in `Bender.yml`, or instantiate the existing OT cell |
| New mappable standard cell (gate, latch, N-stage sync flop chain) | [`ocah_prim_generic/`](ocah_prim_generic/) |
| New composed block (mux, arbiter, reset sequencer, CDC handshake) | [`ocah_prim/`](ocah_prim/) |
| Change how PULP `common_cells` builds its synchronizers | [`tc_sync.sv`](tc_sync.sv) |

See [`ocah_prim/README.md`](ocah_prim/README.md) and
[`ocah_prim_generic/README.md`](ocah_prim_generic/README.md) for the module
inventories and guarding rules.
