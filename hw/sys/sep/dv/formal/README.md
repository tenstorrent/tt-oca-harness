<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. -->
# SEP coverage-exclusion proofs

Each proof here backs an entry of a SEP code-coverage exclusion list
(`hw/sys/sep/dv/cov/config/vcs/*.el`). An entry that rests on a logic argument
rather than a constant names its proof in its `ANNOTATION`: the task file under
`fpv/sby/` and the task names. `hw/sys/sep/dv/docs/SEP_FCOV.adoc`
("Unreachability exclusion lists") states when an entry needs one.
The `csrng_dbg_en` labels of `sep_lcc_demote` back no entry: they prove for every
input the relation that `CHK-CSRNG-LC-DBG-EN` grades in simulation.
The `dma_start` labels of `sep_dma_wrap` back no entry either. They prove two
claims on a Secure DMA start with one side in the internal address space and the
other in a SoC one. The start goes to a request only if the whole internal buffer
is inside the enabled memory range. A start without a size error sets the address
error of the internal side if and only if the buffer is not inside the range, the
engine address is not aligned to the transfer width, the upper address register
is not zero, or the next write of a zero fill is not inside the range.

The proofs use open tools only and follow
`hw/common/dv/docs/formal-property-style.adoc`.

## Layout

| Path | Contents |
|---|---|
| `props/` | Property modules (`ast_` asserts and `tw_` twins) and their bind files |
| `fpv/sby/*.sby` | One task file per formal top, one task per label |
| `fpv/sby/*_sby_env.sv` | Reset models bound to a design top |
| `fpv/sby/*_sby_top.sv` | Formal tops that wire a design block the way SEP does, with free inputs |
| `run_sep_fv.sh` | Generates the filelist, runs the tasks, grades them, writes the summary |
| `build/` | Generated filelist, task work directories and `summary.txt` (not tracked) |

## The assert and twin rule

Every task proves one label, with every other assert removed. The only
assumptions are the reset ones each task file names; the task removes any other
assume after flatten and checks the count of what is left.

* A task named `ast_*` must end `PASS`: the property holds unbounded
  (`abc pdr`).
* A task named `tw_*` is a twin. It asserts that a term an `ast_` label depends
  on never moves, and it must end `FAIL` with a counterexample. The runner
  replays the counterexample with `yosys sim` on the task's prepared model and
  requires the replay to fail the same assertion. A twin that passes would mean
  the model holds the term still, so the `ast_` proof beside it would say
  nothing about the design.

An exclusion is backed only when all of its `ast_` tasks are `PASS` and all of
their twins are `FAIL` with a replayed trace.

## Tools

On `PATH`: `yosys`, `yosys-abc`, `yosys-witness`, `sby` (SymbiYosys),
`bender` and `python3`. No SMT solver is needed: the task files set
`aigsmt none`, and the runner replays traces with `yosys sim`.

Yosys must load the yosys-slang front end with `plugin -i slang`. The shortest
route is the repository dev shell: `nix develop` puts on `PATH` a yosys that
carries the plugin (`nix/packages/yosys-with-slang.nix`), `sby`, `bender` and
`python3` (`ocah_deps.nix`). Without Nix, build the plugin from
<https://github.com/povik/sv-elab> (the revision that
`nix/packages/yosys-slang.nix` pins, built with `BUILD_AS_PLUGIN`) and set
`SEP_FV_SLANG_PLUGIN_DIR` to the directory that holds `slang.so`. The runner
stops with an error that names that variable when the plugin does not load.

## Running

From any directory:

```bash
hw/sys/sep/dv/formal/run_sep_fv.sh -l                         # list SBY:TASK
hw/sys/sep/dv/formal/run_sep_fv.sh -j 8                       # every task
hw/sys/sep/dv/formal/run_sep_fv.sh sep_esrc_extreq            # every task of one file
hw/sys/sep/dv/formal/run_sep_fv.sh sep_esrc_extreq:tw_esrc_extreq_fifo_req   # one task
```

The runner first runs `bender checkout` in the repository root, which creates
or updates `.bender/` there, and writes `build/sep_fv.f` from the SEP DV bender
targets. It then runs each task with `sby -f -d build/<sby>/<task>`. A task's
log is `build/<sby>/<task>.log`; its counterexample, for a twin, is
`build/<sby>/<task>/engine_0/trace.vcd`.

## Reading the summary

`build/summary.txt` has one row per task: the task file, the task, the sby
status, the status the task must have, the replay result for a `FAIL`, and the
verdict. `REPLAY` is `FAILED` when the replayed trace fails the assertion,
`NOFAIL` when it does not, `ERROR` when it cannot run, and `-` when there is no
trace. The verdict is `OK` only for `PASS` on an `ast_` task, or for `FAIL` with
`REPLAY FAILED` on a `tw_` task. `TIMEOUT`, `UNKNOWN`, `ERROR` and a missing
status are mismatches. The runner prints the summary and then one more line,
`tasks=N mismatch=M`, to standard output only; that line is not in
`build/summary.txt`. The runner exits 0 only when `M` is 0.

## Worked example

`ast_esrc_extreq_fifo_rd_only` backs the exclusion `SEP-ESRC-EXT-REQ-RD-ONLY`
(`sep_unreachable_exclusions.el`). The generated entropy_source register block
drives the `req` of the external `FIFO_RDATA` register only for reads, so
`req && req_is_wr` is never 1 and the row that needs it is unreachable.

* `props/sep_esrc_extreq_props.sv` states
  `ast_esrc_extreq_fifo_rd_only: assert (!(fifo_req_i && fifo_is_wr_i))`.
* `fpv/sby/sep_esrc_extreq_sby_top.sv` instantiates `entropy_source_reg` with
  every input free, wired as `entropy_source` wires it.
* `tw_esrc_extreq_fifo_req` asserts `!fifo_req_i`. It must fail: its trace shows
  a read of `FIFO_RDATA` raising `req`, so the request does move and the
  `ast_` proof is about live traffic.

```bash
hw/sys/sep/dv/formal/run_sep_fv.sh \
  sep_esrc_extreq:ast_esrc_extreq_fifo_rd_only sep_esrc_extreq:tw_esrc_extreq_fifo_req
```

Illustrative standard output for those two tasks, the summary rows and then
the count line:

```text
SBY                    TASK                                       STATUS  WANT  REPLAY  VERDICT
sep_esrc_extreq        ast_esrc_extreq_fifo_rd_only               PASS    PASS  -       OK
sep_esrc_extreq        tw_esrc_extreq_fifo_req                    FAIL    FAIL  FAILED  OK
tasks=2 mismatch=0
```

## Adding a proof

1. Write the property module in `props/` with `ocah_fv_macros.svh`: one
   `ast_` label per claim and at least one `tw_` twin per `ast_` label. No label
   may contain another label's name.
2. Bind it to the design module, or write a `*_sby_top.sv` that wires the
   block the way SEP does, with every other input free.
3. Add a task file in `fpv/sby/`, or tasks to an existing one, following the
   existing files: one task per label, the reset assumptions counted, and the
   task's `select -set keep` line.
4. Run the new tasks and check that every row is `OK`.
5. Name the task file and the tasks in the `ANNOTATION` of the exclusion the
   proof backs.
