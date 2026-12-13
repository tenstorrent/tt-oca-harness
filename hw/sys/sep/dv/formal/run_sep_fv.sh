#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# Runs the SEP coverage-exclusion proofs in fpv/sby/ and grades them.
#
#   run_sep_fv.sh [-j N] [-l] [SBY[:TASK] ...]
#
#   SBY        a task file name without .sby (sep_esrc_extreq); runs all of its tasks.
#   SBY:TASK   one task of that file (sep_esrc_extreq:ast_esrc_extreq_fifo_rd_only).
#   no SBY     every task of every task file.
#   -j N       run N tasks at once (default 1).
#   -l         list the tasks and exit.
#
# A task named ast_* is graded OK when sby reports PASS. A task named tw_* is graded OK when sby
# reports FAIL and the counterexample, replayed with yosys sim on the task's prepared model,
# fails the same assertion. Any other result, a missing status or a missing task is MISMATCH.
# The summary is build/summary.txt, one row per task. The script prints it, then prints
# tasks=N mismatch=M to standard output only, and exits 0 only when every selected task is OK.
#
# Tools on PATH: yosys, yosys-abc, yosys-witness, sby, bender and python3, with the yosys-slang
# plugin loadable by `plugin -i slang`. SEP_FV_SLANG_PLUGIN_DIR, when set, names the directory
# that holds slang.so and is added to YOSYS_PLUGIN_PATH. See README.md.
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd -P)
ROOT=$(cd "$HERE/../../../../.." && pwd -P)
SBY_DIR=$HERE/fpv/sby
BUILD=$HERE/build
JOBS=1
LIST=0

die() { echo "run_sep_fv.sh: error: $*" >&2; exit 2; }

while getopts "j:l" opt; do
  case $opt in
    j) JOBS=$OPTARG ;;
    l) LIST=1 ;;
    *) die "usage: run_sep_fv.sh [-j N] [-l] [SBY[:TASK] ...]" ;;
  esac
done
shift $((OPTIND - 1))
[[ $JOBS =~ ^[1-9][0-9]*$ ]] || die "-j needs a positive integer"

# tasks_of SBY: the task names in the [tasks] section of fpv/sby/SBY.sby.
tasks_of() {
  awk '/^\[tasks\]/ { on = 1; next } /^\[/ { on = 0 } on && NF && $1 !~ /^#/ { print $1 }' \
    "$SBY_DIR/$1.sby"
}

SEL=()
if [ $# -eq 0 ]; then
  for f in "$SBY_DIR"/*.sby; do
    s=$(basename "$f" .sby)
    for t in $(tasks_of "$s"); do SEL+=("$s $t"); done
  done
else
  for a in "$@"; do
    s=${a%%:*}
    [ -f "$SBY_DIR/$s.sby" ] || die "no task file fpv/sby/$s.sby"
    if [ "$a" = "$s" ]; then
      for t in $(tasks_of "$s"); do SEL+=("$s $t"); done
    else
      t=${a#*:}
      tasks_of "$s" | grep -qx "$t" || die "fpv/sby/$s.sby has no task $t"
      SEL+=("$s $t")
    fi
  done
fi

if [ "$LIST" -eq 1 ]; then
  printf '%s\n' "${SEL[@]}" | tr ' ' ':'
  exit 0
fi

for t in yosys yosys-abc yosys-witness sby bender python3; do
  command -v "$t" > /dev/null || die "$t is not on PATH (README.md, Tools)"
done
if [ -n "${SEP_FV_SLANG_PLUGIN_DIR:-}" ]; then
  [ -f "$SEP_FV_SLANG_PLUGIN_DIR/slang.so" ] \
    || die "SEP_FV_SLANG_PLUGIN_DIR=$SEP_FV_SLANG_PLUGIN_DIR holds no slang.so"
  export YOSYS_PLUGIN_PATH=$SEP_FV_SLANG_PLUGIN_DIR${YOSYS_PLUGIN_PATH:+:$YOSYS_PLUGIN_PATH}
fi
yosys -q -p 'plugin -i slang' > /dev/null 2>&1 \
  || die "yosys cannot load the slang plugin; build it (README.md, Tools) and set" \
         "SEP_FV_SLANG_PLUGIN_DIR to the directory that holds slang.so"

mkdir -p "$BUILD"

# The SEP DV filelist from bender, as the formal model reads it: the yosys prim_assert shim and
# the formal macros first, the vendor defines after the option lines, `..` segments folded. The
# list carries no SIMULATION define; read_slang adds SYNTHESIS.
( cd "$ROOT" && bender checkout > /dev/null \
  && bender script flist-plus -t axi_rtl -t apb_rtl -t common_cells_rtl -t common_cell_sync_shim \
       -t sep -t sep_el2 -t sep_wrapper ) > "$BUILD/sep_bender.f" \
  || die "bender could not write the SEP filelist"
{
  echo "+incdir+$ROOT/hw/common/assert/yosys"
  echo "+incdir+$ROOT/hw/common/assert"
  awk -v hdr="$ROOT/hw/common/defs/ocah_vendor_defines.svh" '
    function fold(p,   n, a, o, i, k, r) {
      n = split(p, a, "/"); k = 0
      for (i = 1; i <= n; i++) {
        if (a[i] == ".." && k > 0 && o[k] != "..") k--
        else if (a[i] != ".") o[++k] = a[i]
      }
      r = o[1]; for (i = 2; i <= k; i++) r = r "/" o[i]
      return r
    }
    {
      line = $0
      if (line ~ /^\+incdir\+/) line = "+incdir+" fold(substr(line, 9))
      else if (line ~ /^\//) line = fold(line)
      isopt = line ~ /^\+/ || line ~ /^-/ || line ~ /^[[:space:]]*$/
      if (!ins && !isopt) { print hdr; ins = 1 }
      print line
    }
    END { if (!ins) print hdr }' "$BUILD/sep_bender.f"
} > "$BUILD/sep_fv.f"
grep -q '^+define+SIMULATION' "$BUILD/sep_fv.f" && die "build/sep_fv.f defines SIMULATION"
while read -r p; do
  p=${p#+incdir+}
  case $p in /*) [ -e "$p" ] || die "build/sep_fv.f names a missing path: $p" ;; esac
done < "$BUILD/sep_fv.f"

# replay WORKDIR TASK: converts the AIGER witness of a FAIL task to a Yosys witness and replays
# it on the prepared model with yosys sim. Prints FAILED when the replay reports assertion TASK
# failing, NOFAIL when it does not, ERROR when the replay cannot run. AIGER inputs that the
# witness map does not name (memory words of a register file) are left unassigned.
replay() {
  local wd=$1 task=$2 log=$1/engine_0/replay.log
  [ -f "$wd/engine_0/trace.aiw" ] || { echo ERROR; return; }
  python3 - "$wd/engine_0/trace.aiw" "$wd/model/design_aiger.ywa" "$wd/engine_0/trace_mapped.aiw" \
    > "$log" 2>&1 <<'PY'
import json, sys
m = json.load(open(sys.argv[2]))
named = {x["input"] for s in ("inputs", "seqs", "inits") for x in m[s]}
n = m["input_count"]
free = [i for i in range(n) if i not in named]
out = []
for line in open(sys.argv[1]).read().split("\n"):
    if len(line) == n:
        b = list(line)
        for i in free:
            b[i] = "x"
        line = "".join(b)
    out.append(line)
open(sys.argv[3], "w").write("\n".join(out))
PY
  yosys-witness aiw2yw --skip-x "$wd/engine_0/trace_mapped.aiw" "$wd/model/design_aiger.ywa" \
    "$wd/engine_0/trace.yw" >> "$log" 2>&1 || { echo ERROR; return; }
  yosys -q -p "read_rtlil $wd/model/design_prep.il; sim -hdlname -r $wd/engine_0/trace.yw \
    -vcd $wd/engine_0/trace.vcd" >> "$log" 2>&1 || { echo ERROR; return; }
  if grep -q "Assertion .*$task.* failed" "$log"; then echo FAILED; else echo NOFAIL; fi
}

# run_one SBY TASK: runs one task and writes its summary row to build/rows/SBY.TASK.
run_one() {
  local s=$1 t=$2 wd=$BUILD/$1/$2 want st rp=- verdict=MISMATCH
  case $t in ast_*) want=PASS ;; tw_*) want=FAIL ;; *) want=NONE ;; esac
  mkdir -p "$BUILD/$s"
  ( cd "$SBY_DIR" && sby -f -d "$wd" "$s.sby" "$t" ) > "$BUILD/$s/$t.log" 2>&1
  st=$(awk 'NR == 1 { print $1 }' "$wd/status" 2>/dev/null)
  st=${st:-NONE}
  [ "$st" = FAIL ] && rp=$(replay "$wd" "$t")
  if [ "$st" = "$want" ]; then
    if [ "$want" = PASS ] || [ "$rp" = FAILED ]; then verdict=OK; fi
  fi
  printf '%-22s %-42s %-7s %-5s %-7s %s\n' "$s" "$t" "$st" "$want" "$rp" "$verdict" \
    > "$BUILD/rows/$s.$t"
}

rm -rf "$BUILD/rows"
mkdir -p "$BUILD/rows"
for e in "${SEL[@]}"; do
  read -r s t <<< "$e"
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n; done
  run_one "$s" "$t" &
done
wait

{
  printf '%-22s %-42s %-7s %-5s %-7s %s\n' SBY TASK STATUS WANT REPLAY VERDICT
  for e in "${SEL[@]}"; do
    read -r s t <<< "$e"
    if [ -f "$BUILD/rows/$s.$t" ]; then
      cat "$BUILD/rows/$s.$t"
    else
      printf '%-22s %-42s %-7s %-5s %-7s %s\n' "$s" "$t" NONE - - MISMATCH
    fi
  done
} > "$BUILD/summary.txt"
cat "$BUILD/summary.txt"
bad=$(tail -n +2 "$BUILD/summary.txt" | grep -vc ' OK$')
echo "tasks=${#SEL[@]} mismatch=$bad"
[ "$bad" -eq 0 ]
