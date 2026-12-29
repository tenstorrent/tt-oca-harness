# idma (vendored)

Upstream: [`tenstorrent/tt-iDMA`](https://github.com/tenstorrent/tt-iDMA) @
`1a25d28c40f1a02d41dde8e193b3edc36685e759` on `tt/master`: upstream
[`pulp-platform/iDMA`](https://github.com/pulp-platform/iDMA) `v0.7.4` with the common_cells
assertion macros renamed `OCAH_PULP_*`, its dependencies resolved to the TT forks of
common_cells v2, axi and obi, and the TT delta below. tt-iDMA ships only the iDMA **source**
(templates and register descriptions); its `target/rtl/` is empty, so we vendor the source and keep
TT's generated RTL as overlay collateral (see below).

## Layout

- `upstream/` — bender-managed copy of the fork's `src/` only, without local patches.
- `overlay/target/rtl/` — TT-owned generated RTL OCA compiles (`idma_generated.sv`,
  `include/idma/tracer.svh`, `include/idma/compute.svh`), produced from the vendored templates with
  a TT generator config. No upstream equivalent; committed directly, not touched by
  `bender vendor init`.
- `overlay/rdl/` — TT-owned register description (`dma_ctrl.rdl`) of the `idma_reg64_2d` register
  frontend as OCA instantiates it, with its generated C/adoc/html/IP-XACT/py/sv collateral under
  `overlay/rdl/gen/`. Hand-maintained; keep its address map in step with
  `upstream/src/frontend/reg/idma_reg.rdl`.
- `Bender.yml`, this `README.md` — hand-authored at the package root. `patches/` is empty;
  change the vendored sources on the fork and repin.

## TT delta on the fork

All of it is in-place edits to upstream files (no new modules).

- **Backends** — explicit `always_ff` state in the AXI, AXI-Stream, OBI and TileLink backends, the
  channel coupler, error handler and legalizer; an optional non-passthrough FIFO in the dataflow
  element (`NotPassthroughDataflowElement`); a `NumAxInFlight`-deep combined AW+W read-meta buffer.
- **Typedefs** — data-conversion, extended and accumulate option and request typedef macros in
  `src/include/idma/typedef.svh`.
- **Midends** — explicit `always_ff` state in `midend/idma_{nd,mp_dist,mp_split}_midend`.
- **Generated widths** — backend arithmetic, AXI metadata, register-frontend request fields, and
  neutral payload values sized at their destination widths.
- **Register macros** — the `OCAH_FF*` macros from `ocah_registers.svh` in place of the
  common_cells `registers.svh` ones, spelling out the clock and reset.
- **Register map** — the register frontend's `next_id` bank at `0x48` with an 8-byte stride,
  `done_id` at `0xC8` and the descriptor registers from `dst_addr` at `0x108` in
  `src/frontend/reg/idma_reg.rdl`. Each `NEXT_ID_n` then occupies its own 64-bit word on a 64-bit
  control bus, so a 64-bit read launches at most one transfer and a read of `STATUS` or `DONE`
  launches none. The registers after `dst_addr` keep upstream's order and packing.
- **Compute enable** — the register frontend sets the compute enable of a launched request only when
  `compute_op` selects an operation, so an enable without an operation launches a plain copy.

## Regenerating `overlay/target/rtl/`

Regenerating from the vendored templates reproduces the generated bundle in
`overlay/target/rtl/`. Regenerate from those templates rather than hand-editing the generated
`idma_*` files. From a tt-iDMA checkout at the pinned commit:

```bash
IDS="rw_axi r_init_rw_axi r_obi_w_axi r_axi_w_obi rw_axi_rw_axis r_axi_w_axis r_axis_w_axi \
     r_init_rw_obi r_obi_rw_init_w_axi r_axi_rw_init_rw_obi"
R=$PWD/target/rtl
make -f idma.mk BENDER=true IDMA_ROOT=$PWD IDMA_BACKEND_IDS="$IDS" IDMA_REG_CPUIF=axi4-lite-flat \
     $R/idma_generated.sv $R/include/idma/tracer.svh $R/include/idma/compute.svh
```

The register frontends (`idma_reg32_3d`, `idma_reg64_2d`, `idma_reg64_1d`) take an AXI4-Lite
configuration port; `idma_desc64` keeps upstream's APB port.
