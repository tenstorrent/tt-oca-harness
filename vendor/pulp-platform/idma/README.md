# idma (vendored, patched)

Upstream: [`tenstorrent/tt-iDMA`](https://github.com/tenstorrent/tt-iDMA) @
`5b97eeaa1774f873a9f405f3e51a944a1f88446d` (`tt/master`): upstream
[`pulp-platform/iDMA`](https://github.com/pulp-platform/iDMA) `v0.7.4` with the common_cells
assertion macros renamed `OCAH_PULP_*` and its dependencies resolved to the TT forks of
common_cells v2, axi and obi. tt-iDMA ships only the iDMA **source** (templates and register
descriptions); its `target/rtl/` is empty, so we vendor the source and keep TT's generated RTL as
overlay collateral (see below).

## Layout

- `upstream/` — bender-managed copy of upstream `src/` only.
- `overlay/target/rtl/` — TT-owned generated RTL OCA compiles (`idma_generated.sv`,
  `include/idma/tracer.svh`, `include/idma/compute.svh`), produced from the patched templates with
  a TT generator config. No upstream equivalent; committed directly, not touched by
  `bender vendor init`.
- `overlay/rdl/` — TT-owned register description (`dma_ctrl.rdl`) of the `idma_reg64_2d` register
  frontend as OCA instantiates it, with its generated C/adoc/html/IP-XACT/py/sv collateral under
  `overlay/rdl/gen/`. Hand-maintained; keep its address map in step with
  `upstream/src/frontend/reg/idma_reg.rdl`.
- `Bender.yml`, `patches/`, this `README.md` — hand-authored at the package root.

## Patches

The TT delta — all in-place edits to upstream files (no new modules) — is applied as numbered
patches in sorted filename order. There is no `0002`: its register-frontend changes are superseded
by the upstream SystemRDL frontend. Patch 0005 updates templates modified by 0001, so it must
follow it. Patch 0006 touches files across 0001-0005, so it follows them.

### `patches/0001-tt-idma-backend.patch` — protocol backends + their templates

Channel-field wiring and fixes for the AXI (`idma_axi_{read,write}`), AXI-Stream
(`idma_axis_write`), OBI (`idma_obi_write`), and TileLink (`idma_tilelink_*`) backends, the
channel coupler and error handler, an optional non-passthrough FIFO in the dataflow element
(`NotPassthroughDataflowElement`), and the mirrored
`backend/tpl/{idma_backend,idma_legalizer,idma_transport_layer}.sv.tpl` generators.

### `patches/0003-tt-idma-typedef.patch` — shared typedef header

Additional option and accumulate request typedef macros in `src/include/idma/typedef.svh`.

### `patches/0004-tt-idma-midend.patch` — midend

Edits to the `midend/idma_{nd,mp_dist,mp_split}_midend` modules.

### `patches/0005-tt-idma-widths.patch` — generated width conversions

Explicitly sizes backend arithmetic, AXI metadata, register-frontend request fields, and neutral
payload values at their destination widths.

### `patches/0006-tt-idma-ocah-registers.patch` — register macros

Replaces the common_cells `registers.svh` macros with the `OCAH_FF*` ones from
`ocah_registers.svh`, spelling out the clock and reset the common_cells defaults supplied.

### `patches/0007-tt-idma-ocah-reg-map.patch` — register map offsets

Places the register frontend's `next_id` bank at `0x48` with an 8-byte stride, `done_id` at
`0xC8` and the descriptor registers from `dst_addr` at `0x108` in
`src/frontend/reg/idma_reg.rdl`. Each `NEXT_ID_n` then occupies its own 64-bit word on a 64-bit
control bus, so a 64-bit read launches at most one transfer and a read of `STATUS` or `DONE`
launches none. The registers after `dst_addr` keep upstream's order and packing.

## Regenerating `overlay/target/rtl/`

After all patches are applied, regenerating from the patched templates reproduces the generated
bundle in `overlay/target/rtl/`. Regenerate from those templates rather than hand-editing the
generated `idma_*` files. From a tt-iDMA checkout at the pinned commit whose `src/` is replaced by
`upstream/src/`:

```bash
IDS="rw_axi r_init_rw_axi r_obi_w_axi r_axi_w_obi rw_axi_rw_axis r_axi_w_axis r_axis_w_axi \
     r_init_rw_obi r_obi_rw_init_w_axi r_axi_rw_init_rw_obi"
R=$PWD/target/rtl
make -f idma.mk BENDER=true IDMA_ROOT=$PWD IDMA_BACKEND_IDS="$IDS" IDMA_REG_CPUIF=axi4-lite-flat \
     $R/idma_generated.sv $R/include/idma/tracer.svh $R/include/idma/compute.svh
```

The register frontends (`idma_reg32_3d`, `idma_reg64_2d`, `idma_reg64_1d`) take an AXI4-Lite
configuration port; `idma_desc64` keeps upstream's APB port.
