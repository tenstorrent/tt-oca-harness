<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. -->

# System Timer OCTS timing diagrams

The load guard timing diagrams are generated from WaveDrom sources. Edit the
`.json5` file and regenerate its SVG with Node.js/npm:

```sh
cd hw/ip/system_timer_octs/doc/assets
for name in inside before after; do
  npx --yes wavedrom@3.7.0 --input "octs-load-guard-credit-$name.json5" \
    > "octs-load-guard-credit-$name.svg"
done
```

Each diagram shows the primary raising its sync-load pulse and a credit pulse
in the same cycle, and a secondary receiving them with different delays. The
diagrams use a credit interval of 8 cycles and a load guard of 3. Each
diagram uses its own load and credit delays, which cover the wire and the
synchronizer together.
