# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Graded-window gate of the FCOV sampler (docs/SEP_FCOV.adoc).

The sampler ``u_sep_fcov`` (cov/sv/sep_fcov.sv) samples a graded bin only
while its variable ``graded_owner`` holds the code of an owning test. A leaf
writes its own code at the first step of its graded stimulus and 0 before a
control leg, a bring-up or clean-up step, a reset that is not graded, and at
the end of the leaf.

The codes come from one table, ``tb/sep_fcov_owner_codes.svh``, which the
sampler includes. This module reads the same file, so the leaf and the sampler
cannot disagree on a code.

``u_sep_fcov`` exists on every simulator. On Verilator every call here is a
no-op and returns False: ``_sampler_expected`` reads ``cocotb.SIM_NAME`` and
skips the handle lookup, so a leaf writes no gate variable of ``u_sep_fcov``
there. A check of a leaf never depends on the gate. On any other simulator a
missing sampler or ``graded_owner`` is a testbench error, so a build that lost
the sampler fails instead of leaving the owner-gated bins empty.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import cocotb

_CODES_SVH = Path(__file__).resolve().parents[2] / "tb" / "sep_fcov_owner_codes.svh"
_LINE = re.compile(r"^\s*localparam\s+int\s+unsigned\s+FcovOwn(\w+)\s*=\s*(\d+)\s*;", re.M)
_CAMEL_BREAK = re.compile(r"(?<!^)(?=[A-Z])")


@lru_cache(maxsize=1)
def owner_codes() -> dict[str, int]:
    """Map test name (lower case) to its owner code; ``none`` maps to 0."""
    text = _CODES_SVH.read_text()
    codes = {_CAMEL_BREAK.sub("_", name).lower(): int(code) for name, code in _LINE.findall(text)}
    if codes.get("none") != 0:
        raise RuntimeError(f"{_CODES_SVH}: FcovOwnNone must be 0")
    if len(set(codes.values())) != len(codes):
        raise RuntimeError(f"{_CODES_SVH}: an owner code is used twice")
    return codes


def owner_code(test_name: str) -> int:
    """The owner code of ``test_name``. A missing name is a testbench error."""
    try:
        return owner_codes()[test_name.lower()]
    except KeyError as exc:
        raise KeyError(
            f"{test_name} has no FcovOwn line in {_CODES_SVH.name}; add one before it opens a window"
        ) from exc


def _sampler_expected() -> bool:
    return "verilator" not in str(getattr(cocotb, "SIM_NAME", "") or "").lower()


def _gate_handle():
    if not _sampler_expected():
        return None
    dut = cocotb.top
    if not hasattr(dut, "u_sep_fcov"):
        raise AttributeError(
            f"{cocotb.SIM_NAME}: tb_top has no u_sep_fcov; the FCOV sampler must exist on "
            "every simulator (tb/tb_top.sv, cov/sv/sep_fcov.sv)"
        )
    fcov = dut.u_sep_fcov
    if not hasattr(fcov, "graded_owner"):
        raise AttributeError("u_sep_fcov has no graded_owner variable (cov/sv/sep_fcov.sv)")
    return fcov.graded_owner


def fcov_present() -> bool:
    """True when a leaf can write the sampler's variables (every simulator except Verilator)."""
    return _gate_handle() is not None


def open_graded_window(test_name: str, log=None) -> bool:
    """Write the owner code of ``test_name``. Returns True when written."""
    code = owner_code(test_name)
    gate = _gate_handle()
    if gate is None:
        return False
    gate.value = code
    if log is not None:
        log.info("FCOV-GATE open owner=%s code=%d", test_name, code)
    return True


def set_quiet_window(on: bool, log=None) -> bool:
    """Write ``u_sep_fcov.quiet_win`` (1 inside a quiet window, else 0).

    The mailbox leaf sets it at the end of the settle wait of a check cycle and
    clears it before the next access to the mailbox unit (docs/SEP_FCOV.adoc,
    mailbox, IRQ and PIC sampling rules). Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the
    variable is a testbench error.
    """
    if _gate_handle() is None:
        return False
    fcov = cocotb.top.u_sep_fcov
    if not hasattr(fcov, "quiet_win"):
        raise AttributeError("u_sep_fcov has no quiet_win variable (cov/sv/sep_fcov.sv)")
    fcov.quiet_win.value = 1 if on else 0
    if log is not None:
        log.info("FCOV-QUIET %s", "open" if on else "closed")
    return True


def set_abr_reject_class(reason_class: int, log=None) -> bool:
    """Write ``u_sep_fcov.abr_reject_class`` (1 to 4, or 0 for none).

    The stimulus label of ``sep_abr_completion_cg.cp_verify_outcome``: the ACVP
    reason class of the sigVer reject row that the ABR leaf writes to the DUT
    (1 modified message, 2 modified signature - commitment, 3 modified
    signature - hint, 4 modified signature - z). The leaf sets it before the
    reject verify and writes 0 after the last ``MLDSA_VERIFY_RES`` read of that
    verify. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if not 0 <= reason_class <= 4:
        raise ValueError(f"abr_reject_class {reason_class} is not 0 to 4")
    if _gate_handle() is None:
        return False
    fcov = cocotb.top.u_sep_fcov
    if not hasattr(fcov, "abr_reject_class"):
        raise AttributeError("u_sep_fcov has no abr_reject_class variable (cov/sv/sep_fcov.sv)")
    fcov.abr_reject_class.value = reason_class
    if log is not None:
        log.info("FCOV-ABR-REJECT-CLASS %d", reason_class)
    return True


# First bit of each point of ``sep_crypto_bus_access_cg`` in
# ``u_sep_fcov.crypto_bus_pass``: bin value v of the point passes on bit
# offset + v. Bits 15 and 26 to 30 are unused.
CRYPTO_BUS_PASS_ABR_ACCESS = 0  # x_abr_access, v 0 to 14
CRYPTO_BUS_PASS_DRBG_LANE = 16  # x_drbg_lane, v 0 to 7
CRYPTO_BUS_PASS_LANE_REFUSE = 24  # cp_lane_refuse, v 0 to 1
CRYPTO_BUS_PASS_LANE_ARB = 31  # x_drbg_lane_arb legal cell, v = lane 0 to 1
CRYPTO_BUS_PASS_ABR_CONCURRENT = 33  # x_abr_concurrent, v 0 to 5
CRYPTO_BUS_PASS_BITS = 39


def set_crypto_bus_pass(cells: int, log=None) -> bool:
    """Write ``u_sep_fcov.crypto_bus_pass`` (the passed cells, or 0).

    The pass label of ``x_drbg_lane``, ``cp_lane_refuse``, ``x_abr_access``,
    ``x_abr_concurrent`` and the legal cells of ``x_drbg_lane_arb``
    (``sep_crypto_bus_access_cg``); the ``CRYPTO_BUS_PASS_*`` offsets give the
    bit of each cell. The sampler holds a cell as seen at its DUT event inside
    the window of its owner, and samples it only when the bit of that cell
    rises inside that window; the window close drops the cells not sampled.
    An owner writes the cells a check graded after that check passes, holds
    them for at least one clk_i edge, and writes 0 before the next check
    writes its cells. Same rules as ``graded_owner``: a no-op that returns
    False on Verilator. On VCS a sampler without the variable is a testbench
    error.
    """
    if cells < 0 or cells >> CRYPTO_BUS_PASS_BITS:
        raise ValueError(f"crypto_bus_pass cells {cells:#x} are out of range")
    if _gate_handle() is None:
        return False
    fcov = cocotb.top.u_sep_fcov
    if not hasattr(fcov, "crypto_bus_pass"):
        raise AttributeError("u_sep_fcov has no crypto_bus_pass variable (cov/sv/sep_fcov.sv)")
    fcov.crypto_bus_pass.value = cells
    if log is not None:
        log.info("FCOV-CRYPTO-BUS-PASS 0x%010x", cells)
    return True


def set_otbn_sw_err_pass(kind: int, log=None) -> bool:
    """Write ``u_sep_fcov.otbn_sw_err_pass`` (1 to 4, or 0 for none).

    The pass label of ``sep_otbn_err_lock_cg.cp_sw_err_kind``: the software error
    whose check passed in the OTBN command-status leaf (1 ``bad_data_addr``, 2
    ``bad_insn_addr``, 3 ``call_stack``, 4 ``loop``). The sampler holds the kind
    bits of the first ``ERR_BITS`` read after an EXECUTE that ended at IDLE, and
    samples the kind of this label only when the label rises and that kind bit is
    held. The leaf writes it after its check of that error passes, and 0 after.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator. On
    VCS a sampler without the variable is a testbench error.
    """
    if not 0 <= kind <= 4:
        raise ValueError(f"otbn_sw_err_pass {kind} is not 0 to 4")
    if _gate_handle() is None:
        return False
    fcov = cocotb.top.u_sep_fcov
    if not hasattr(fcov, "otbn_sw_err_pass"):
        raise AttributeError("u_sep_fcov has no otbn_sw_err_pass variable (cov/sv/sep_fcov.sv)")
    fcov.otbn_sw_err_pass.value = kind
    if log is not None:
        log.info("FCOV-OTBN-SW-ERR-PASS %d", kind)
    return True


def set_aes_busy_write_pass(kind: int, log=None) -> bool:
    """Write ``u_sep_fcov.aes_busy_write_pass`` (1 to 3, or 0 for none).

    The pass label of ``sep_aes_op_status_cg.cp_busy_write``: 1 key_ignored, 2
    iv_ignored, 3 partial_iv_no_start. The sampler holds the bin of a busy KEY_SHARE0
    or IV write, or of a partial IV, as pending at the next OUTPUT_VALID rise, and
    samples it only when this value rises to that bin. The AES stream-status leaf
    writes 0 at the start of each case and the bin value after the check of that case
    passes. Same rules as ``graded_owner``: a no-op that returns False on Verilator. On
    VCS a sampler without the variable is a testbench error.
    """
    if not 0 <= kind <= 3:
        raise ValueError(f"aes_busy_write_pass {kind} is not 0 to 3")
    return _set_bound("aes_busy_write_pass", kind, "FCOV-AES-BUSY-WRITE-PASS", log)


def set_kmac_stream_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.kmac_stream_pass`` (1 after a passed cell, or 0).

    The pass label of the owner cells of the KMAC stream-config leaf in
    ``sep_kmac_cfg_cmd_cg`` (``x_cmd_stage`` legal cells, ``x_endian``,
    ``x_len_corner``, ``cp_run_block``) and of its ``kmac_done`` cells of
    ``sep_crypto_intr_cg``. The sampler holds those cells for the command cycle
    of one cell and samples them only when this value rises; the next
    ``CMD.start`` and the window close drop them. The leaf writes 1 after every
    check and control of a cell passed, holds it for at least one clk_i edge,
    and writes 0 before the next cell starts. Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the variable
    is a testbench error.
    """
    return _set_bound("kmac_stream_pass", int(bool(passed)), "FCOV-KMAC-STREAM-PASS", log)


def set_kmac_mode_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.kmac_mode_pass`` (1 after a passed cell, or 0).

    The pass label of the cells of the KMAC mode-and-strength leaf in
    ``sep_kmac_ms_cg`` (``cp_prefix_custom``, ``cp_cell_digest_ok``). The sampler
    holds the mode, strength and customization class of one cell and samples them
    only when this value rises; the next ``CMD.start`` and the window close drop
    them. The leaf writes 1 after the digest check of a cell passed, holds it for
    at least one clk_i edge, and writes 0 before the next cell starts. Same rules
    as ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    return _set_bound("kmac_mode_pass", int(bool(passed)), "FCOV-KMAC-MODE-PASS", log)


# Bits of ``u_sep_fcov.hmac_fifo_pass``: one per held cell of the HMAC FIFO leaf.
HMAC_FIFO_PASS_LEN_CLASS = 1 << 0  # x_len_class
HMAC_FIFO_PASS_FIFO_STATE = 1 << 1  # x_fifo_state_mode
HMAC_FIFO_PASS_BACKPRESSURE = 1 << 2  # cp_backpressure
HMAC_FIFO_PASS_EMPTY_AFTER_FULL = 1 << 3  # cp_hmac_fifo_empty_qual empty_after_full
HMAC_FIFO_PASS_EMPTY_NOT_FULL = 1 << 4  # cp_hmac_fifo_empty_qual empty_not_full
HMAC_FIFO_PASS_HW_RAISE = 1 << 5  # cp_hw_raise hmac_fifo_empty
HMAC_FIFO_PASS_WIPE_DIGEST = 1 << 6  # cp_wipe_secret digest_reads_w
HMAC_FIFO_PASS_WIPE_KEY = 1 << 7  # cp_wipe_secret next_hmac_all_w_key
HMAC_FIFO_PASS_BITS = 8


def set_hmac_fifo_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.hmac_fifo_pass`` (a mask of ``HMAC_FIFO_PASS_*``, or 0).

    The pass label of the points of ``sep_hmac_fifo_stream_rand_test``: the sampler
    holds a legal cell as pending at its DUT event inside the owner window and samples
    it only when its bit rises inside that window; the window close drops the pending
    cells. The leaf writes the bits of the cells a check graded after that check passes,
    holds them for at least one clk_i edge, and writes 0. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler without
    the variable is a testbench error.
    """
    if bits < 0 or bits >> HMAC_FIFO_PASS_BITS:
        raise ValueError(f"hmac_fifo_pass bits {bits:#x} are out of range")
    return _set_bound("hmac_fifo_pass", bits, "FCOV-HMAC-FIFO-PASS", log)


def set_kmac_unsup_pass(check: int, log=None) -> bool:
    """Write ``u_sep_fcov.kmac_unsup_pass`` (1 to 4, or 0 for none).

    The pass label of the bins of the KMAC unsupported-configuration leaf: 1 the
    blocked cell passed its blocked-start and error-code checks, 2 its recovery
    passed, 3 the enabled cell passed its absorb check, 4 an error-code leg passed
    its error-code check (``cp_kmac_err_code_class``). The sampler holds a legal
    outcome as pending at its DUT event and samples it only when this value rises
    from 0 to the check that grades it; illegal outcomes sample at once, except a
    ``cp_kmac_err_code_class`` code, which samples only on the rise to 4. The leaf
    writes the value after that check passes, holds it, then writes 0. Same rules
    as ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    if not 0 <= check <= 4:
        raise ValueError(f"kmac_unsup_pass {check} is not 0 to 4")
    return _set_bound("kmac_unsup_pass", check, "FCOV-KMAC-UNSUP-PASS", log)


def set_abr_cmd_pass(kind: int, log=None) -> bool:
    """Write ``u_sep_fcov.abr_cmd_pass`` (1 to 6, or 0 for none).

    The pass label of the ABR command matrix leaf for ``sep_abr_completion_cg``:
    1 / 2 CHK-ABR-COMBO passed on ML-DSA / ML-KEM (``cp_combined_cmd``), 3 / 4
    CHK-ABR-PARK passed on the single-step cell of ML-DSA / ML-KEM with its result
    windows equal to the vector (``x_op_protocol`` single-step cells), 5 / 6
    CHK-ABR-REARM passed on ML-DSA / ML-KEM (``x_op_protocol`` ready-after-zeroize
    and ready-after-reset cells). The sampler holds each of these outcomes as
    pending at its DUT event and samples it only when this value rises to its
    value. The leaf writes the value after the check passes, holds it, then writes
    0. Same rules as ``graded_owner``: a no-op that returns False on Verilator. On VCS
    a sampler without the variable is a testbench error.
    """
    if not 0 <= kind <= 6:
        raise ValueError(f"abr_cmd_pass {kind} is not 0 to 6")
    return _set_bound("abr_cmd_pass", kind, "FCOV-ABR-CMD-PASS", log)


# Bits of ``u_sep_fcov.aes_shadow_pass`` (owner sep_crypto_shadow_update_err_rand_test).
AES_SHADOW_PASS_SP_MISMATCHED = 0  # x_shadow_pair_aes.mismatched, CHK-SHADOW-ERR
AES_SHADOW_PASS_SP_MATCHED = 1  # x_shadow_pair_aes.matched, CHK-SHADOW-CTRL
AES_SHADOW_PASS_RECOVERY = 2  # cp_update_err_recovery, CHK-SHADOW-RESTART
AES_SHADOW_PASS_AUX_MISMATCHED = 3  # x_shadow_pair_aux.mismatched, CHK-AUX-SHADOW-ERR
AES_SHADOW_PASS_AUX_MATCHED = 4  # x_shadow_pair_aux.matched, CHK-AUX-SHADOW-WRITE
AES_SHADOW_PASS_GCM_MISMATCHED = 5  # x_shadow_pair_gcm.mismatched, CHK-GCM-SHADOW-ERR
AES_SHADOW_PASS_GCM_MATCHED = 6  # x_shadow_pair_gcm.matched, CHK-GCM-SHADOW-WRITE
AES_SHADOW_PASS_AUX_REGWEN = 7  # cp_aux_regwen (both cells), CHK-AUX-REGWEN
AES_SHADOW_PASS_RESET_RESTORE = 8  # cp_reset_restore (both cells), CHK-AUX-RESET
AES_SHADOW_PASS_ALERT = 9  # x_alert_source cell of block b on bit 9 + b, CHK-ALERT-MALFORMED
AES_SHADOW_PASS_BITS = 15


def set_aes_shadow_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.aes_shadow_pass`` (the passed cells, or 0).

    The pass label of the owner-134 bins (``sep_aes_fault_cg``, ``cp_aux_regwen``
    of ``sep_crypto_reg_lock_cg`` and ``x_alert_source`` of
    ``sep_crypto_alert_cg``); the ``AES_SHADOW_PASS_*`` constants give the bit of
    each cell. The sampler holds a legal cell as seen at its DUT event inside the
    owner window and samples it only on the rise of its bit; the window close
    drops it. The shadow update-error leaf writes the bits of the cells a check
    graded after that check passes, holds them for at least one clk_i edge, and
    writes 0. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if bits < 0 or bits >> AES_SHADOW_PASS_BITS:
        raise ValueError(f"aes_shadow_pass bits {bits:#x} are out of range")
    return _set_bound("aes_shadow_pass", bits, "FCOV-AES-SHADOW-PASS", log)


# Bits of ``u_sep_fcov.otbn_cmd_pass`` (owner sep_otbn_cmd_status_rand_test): one per
# check; the bins each bit releases are in cov/sv/sep_fcov.sv (CyOcp*).
OTBN_CMD_PASS_CMD_BUSY = 1 << 0  # cp_cmd, x_cmd_first_busy: CHK-OTBN-CMD-BUSY
OTBN_CMD_PASS_CMD_END = 1 << 1  # cp_done_event: CHK-OTBN-CMD-END
OTBN_CMD_PASS_IGNORE = 1 << 2  # cp_cmd_ignored: CHK-OTBN-CMD-IGNORE
OTBN_CMD_PASS_IGN_ERR = 1 << 3  # cp_cmd_ignored_err: CHK-OTBN-CMDIGN-ERR
OTBN_CMD_PASS_INSN = 1 << 4  # cp_insn_cnt, cp_post_reset_arc: CHK-OTBN-INSN
OTBN_CMD_PASS_BUSYWR = 1 << 5  # cp_ctrl_write_legality: CHK-OTBN-BUSYWR
OTBN_CMD_PASS_SWERR_FATAL = 1 << 6  # cp_sw_error_end fatal: CHK-OTBN-SWERR-FATAL
OTBN_CMD_PASS_LOCKED_HOLD = 1 << 7  # cp_locked_hold_exit: CHK-OTBN-LOCKED-HOLD
OTBN_CMD_PASS_SWERR_RECOV = 1 << 8  # cp_sw_error_end recoverable: CHK-OTBN-SWERR-RECOV
OTBN_CMD_PASS_ERRCLR = 1 << 9  # cp_err_bits_clear: CHK-OTBN-ERRCLR
OTBN_CMD_PASS_IMEM_INTG = 1 << 10  # cp_intg_violation_end imem: CHK-OTBN-IMEM-INTG
OTBN_CMD_PASS_DMEM_INTG = 1 << 11  # cp_intg_violation_end dmem: CHK-OTBN-DMEM-INTG
OTBN_CMD_PASS_ILLEGAL_BUS = 1 << 12  # cp_fatal_cause: CHK-OTBN-ILLEGAL-BUS
# sep_crypto_intr_cg otbn_done x_line_gate, cp_w1c_clear, cp_enable_flip: CHK-OTBN-DONE-LINE
OTBN_CMD_PASS_DONE_LINE = 1 << 13
OTBN_CMD_PASS_BITS = 14


def set_otbn_cmd_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.otbn_cmd_pass`` (a mask of ``OTBN_CMD_PASS_*``, or 0).

    The pass label of the owner bins of the OTBN command-status leaf in
    ``sep_otbn_op_cg`` and ``sep_otbn_err_lock_cg`` (all but ``cp_sw_err_kind``,
    ``cp_rnd_clean`` and the ignored ``cp_post_reset_done``), and of its legal
    ``otbn_done`` cells of ``sep_crypto_intr_cg`` (``cp_hw_raise``,
    ``x_line_gate``, ``cp_w1c_clear``, ``cp_enable_flip``). The sampler holds a
    legal outcome as pending at its DUT event inside the owner window, also across
    a window close, and samples it only when the bit of the check that grades it
    rises inside the owner window. The pending ``x_line_gate``, ``cp_w1c_clear``
    and ``cp_enable_flip`` cells are dropped at an OTBN reset and outside the owner
    window, so each graded done-line run releases only its own cells.
    The leaf writes the bit after that check passes, only while no check or
    control of the run failed, holds it for at least one clk_i edge, and writes 0.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator. On VCS
    a sampler without the variable is a testbench error.
    """
    if bits < 0 or bits >> OTBN_CMD_PASS_BITS:
        raise ValueError(f"otbn_cmd_pass bits {bits:#x} are out of range")
    return _set_bound("otbn_cmd_pass", bits, "FCOV-OTBN-CMD-PASS", log)


# Bits of ``u_sep_fcov.aes_stream_pass`` (owner sep_aes_stream_status_rand_test): one
# per check; the bins each bit releases are in cov/sv/sep_fcov.sv (CyAsp*).
AES_STREAM_PASS_STALL = 1 << 0  # x_mode_status automatic cells, cp_nonidle_cause stall
AES_STREAM_PASS_LOST = 1 << 1  # x_mode_status manual_output_lost, cp_lost_clear
AES_STREAM_PASS_START_AUTO = 1 << 2  # cp_start_suppress automatic_no_start
AES_STREAM_PASS_START_MANUAL = 1 << 3  # cp_start_suppress manual_legal_idle_falls
AES_STREAM_PASS_INPUT_READY = 1 << 4  # cp_input_ready_hold legal cells
AES_STREAM_PASS_IDLE = 1 << 5  # cp_nonidle_cause core_running
AES_STREAM_PASS_BITS = 6


def set_aes_stream_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.aes_stream_pass`` (a mask of ``AES_STREAM_PASS_*``, or 0).

    The pass label of the owner bins of the AES stream-status leaf in
    ``sep_aes_op_status_cg`` other than ``cp_busy_write`` (``x_mode_status``,
    ``cp_lost_clear``, ``cp_nonidle_cause``, ``cp_start_suppress`` kinds 0 and 2,
    ``cp_input_ready_hold``). The sampler holds a legal outcome as pending at its
    DUT event inside the owner window, also across a window close and an AES
    reset, and samples it only when the bit of the check that grades it rises
    inside the owner window. The leaf writes the bit after that check passes,
    only while no check or control of the run failed, holds it for at least one
    clk_i edge, and writes 0. Same rules as ``graded_owner``: a no-op that returns
    False on Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if bits < 0 or bits >> AES_STREAM_PASS_BITS:
        raise ValueError(f"aes_stream_pass bits {bits:#x} are out of range")
    return _set_bound("aes_stream_pass", bits, "FCOV-AES-STREAM-PASS", log)


def _set_bound(var: str, value: int, tag: str, log=None) -> bool:
    if value < 0:
        raise ValueError(f"{var} {value} is negative")
    if _gate_handle() is None:
        return False
    fcov = cocotb.top.u_sep_fcov
    if not hasattr(fcov, var):
        raise AttributeError(f"u_sep_fcov has no {var} variable (cov/sv/sep_fcov.sv)")
    getattr(fcov, var).value = value
    if log is not None:
        log.info("%s %d", tag, value)
    return True


def set_esrc_af_clear_bound(strobes: int, log=None) -> bool:
    """Write ``u_sep_fcov.esrc_af_clear_bound`` (strobes, or 0 for none).

    The persistent-alert leaf writes its count-clear bound (2W strobes of
    ``esrc_decor_valid_o``) after the last failing word of a burst and 0 when its
    polls end. ``cp_any_fail`` "falls to 0" samples only a fall of
    ``ANY_FAIL_COUNT`` to 0 at most that many strobes after the write, the bound
    the leaf grades (docs/SEP_FCOV.adoc). Same rules as ``graded_owner``: a no-op
    that returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    return _set_bound("esrc_af_clear_bound", strobes, "FCOV-ESRC-AF-CLEAR-BOUND", log)


def set_rel_terms_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.rel_terms_pass`` (pass bits of the boot release leaf).

    The pass label of ``sep_reset_source_cg.cp_release_order``
    ``release_after_sense_rise`` (bit 0) under ``sep_boot_release_terms_test``.
    The sampler holds the event as pending and samples it only when bit 0
    rises. The leaf writes 0 at the start of each epoch and sets bit 0 after
    ``CHK-REL-GATE`` of the epoch passes. Same rules as ``graded_owner``: a no-op that
    returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    return _set_bound("rel_terms_pass", bits, "FCOV-REL-TERMS-PASS", log)


def set_alert_rise_bound(clocks: int, log=None) -> bool:
    """Write ``u_sep_fcov.alert_rise_bound`` (clk_i clocks, or 0 for none).

    The shadow-update leaf writes the rise bound of a malformed-alert trial
    (WINDOW_FACTOR x the ``ALERT_TEST`` delay c of the block) together with the
    inject and 0 when the rise wait ends. ``x_alert_source`` samples only a rise of
    vector bit 32 on a clock 2 to bound - 1 (inclusive) after the leaf's watcher
    mark, the window the leaf grades (docs/SEP_FCOV.adoc). Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    return _set_bound("alert_rise_bound", clocks, "FCOV-ALERT-RISE-BOUND", log)


def set_efuse_sdis_hold_bound(clocks: int, log=None) -> bool:
    """Write ``u_sep_fcov.efuse_sdis_hold_bound`` (clk_i clocks, or 0 for none).

    The SEC_DIS timing leaf writes its hold window W (a multiple of the sense time
    it measures) before the hold under the SEC_DIS match and 0 when the wait ends.
    ``sep_sec_dis_robustness_cg.cp_stops_sense`` samples only a hold of exactly that
    many clocks with the sensed shadow unchanged, the window the leaf grades
    (docs/SEP_FCOV.adoc). Same rules as ``graded_owner``: a no-op that returns False
    on Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("efuse_sdis_hold_bound", clocks, "FCOV-EFUSE-SDIS-HOLD-BOUND", log)


def set_otbn_cap_kind(kind: int, log=None) -> bool:
    """Write ``u_sep_fcov.otbn_cap_kind`` (1 to 5, or 0 for none).

    The stimulus label of ``sep_otbn_op_cg.cp_capability``: the program class
    that the OTBN compute leaf runs (1 loop, 2 branch, 3 call and return, 4
    ``bn.addc`` carry, 5 ``bn.addm`` reduction). The leaf sets it only after
    the check of that program passed (after its ``ERR_BITS`` read and DMEM
    compare) and writes 0 at least one clock later. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if not 0 <= kind <= 5:
        raise ValueError(f"otbn_cap_kind {kind} is not 0 to 5")
    return _set_bound("otbn_cap_kind", kind, "FCOV-OTBN-CAP-KIND", log)


def set_rom_flip_bits(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.rom_flip_bits`` (1 or 2, or 0 for none).

    The stimulus label of ``sep_mem_aperture_cg.cp_rom_noecc``: the number of
    flipped bits of the stored boot ROM word that the leaf reads next. The leaf
    sets it before the load and writes 0 after it. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    if not 0 <= bits <= 2:
        raise ValueError(f"rom_flip_bits {bits} is not 0 to 2")
    return _set_bound("rom_flip_bits", bits, "FCOV-ROM-FLIP-BITS", log)


def set_rom_noecc_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.rom_noecc_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_mem_aperture_cg.cp_rom_noecc``. The sampler holds
    each labelled ROM load outcome inside the window of the boot ROM leaf as
    pending and samples the pending outcomes only when this value rises. The
    leaf writes 1 after CHK-ROM-NOECC of the graded instance passes and 0 after
    it. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("rom_noecc_pass", int(bool(passed)), "FCOV-ROM-NOECC-PASS", log)


def set_rom_ap_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.rom_ap_pass`` (1 after the checks of a leg pass, else 0).

    The pass label of the other points of the boot ROM leaf (``cp_mem_x_class``
    and ``cp_macro_if`` ROM cells, ``cp_access_size``,
    ``cp_otf_reset_x_path[rom_read]``, ``cp_rom_write_master`` and
    ``cp_rom_write_response``). The sampler counts each legal outcome inside the
    window of that leaf as pending and samples the counts only when this value
    rises; the next window open drops them. The leaf writes 1 after the checks
    of a graded leg pass and 0 after it. Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the
    variable is a testbench error.
    """
    return _set_bound("rom_ap_pass", int(bool(passed)), "FCOV-ROM-AP-PASS", log)


def set_sram_access_pass(point: int, cell: int = 0, log=None) -> bool:
    """Write ``u_sep_fcov.sram_access_pass`` (``point * 256 + cell``, or 0 for point 0).

    The pass label of the owner-graded points of ``sep_sram_access_cg``. Point
    1 ``cp_sram_wstrb`` (owner ``sep_sram_axi_shape_matrix_test``, cell = WSTRB
    0x00 to 0x0F), 2 ``cp_xmaster_pair`` (owner
    ``sep_sram_inbound_burst_attr_test``, cell = writer * 4 + reader with 0
    System Interface, 1 CPU LSU, 2 DMA, writer != reader), 3
    ``cp_pattern_class`` and 4 ``cp_addr_line_class`` (owner
    ``sep_sram_datapath_breadth_test``; pattern 0 0xAA, 1 0x55, 2 walking one, 3
    walking zero, 4 fixed, 5 seed random; address line 0 base word, k for offset
    2^k with k 3 to 17, 18 top word). The leaf writes the value after the check
    that grades that cell passed, holds it two clocks and writes 0. A rise from
    0 samples the cell when the last window opened in the run belongs to the
    owner of the point; a point 1 cell also needs an inbound W beat with that
    WSTRB in the window since the last point 1 release. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    cells = {
        0: (0,),
        1: range(16),
        2: (1, 2, 4, 6, 8, 9),
        3: range(6),
        4: (0, *range(3, 19)),
    }
    if point not in cells or cell not in cells[point]:
        raise ValueError(f"sram_access_pass point {point} cell {cell} is not a bin")
    return _set_bound("sram_access_pass", point * 256 + cell, "FCOV-SRAM-ACCESS-PASS", log)


def set_test_en_pin_pass(cells: int, log=None) -> bool:
    """Write ``u_sep_fcov.te_pin_pass`` (a 2-bit cell mask, or 0 for none).

    The pass label of ``sep_static_tieoff_cg.cp_test_en_consumer``. Bit
    ``test_en_i`` set means that every graded clock-gater pin equaled
    ``test_en_i`` after the edge to that value. The sampler samples a cell on
    the rise of its bit inside the window of ``sep_test_en_pin_reach_test``.
    The leaf writes 0 when it opens and before it closes its window, and the
    passed cells only after ``CHK-TEST-EN-PINS`` and
    ``CHK-TEST-EN-CORE-SCAN-MODE`` pass. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if not 0 <= cells <= 0x3:
        raise ValueError(f"te_pin_pass {cells:#x} is not a 2-bit mask")
    return _set_bound("te_pin_pass", cells, "FCOV-TEST-EN-PIN-PASS", log)


def set_dbg_axprot_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.dbg_axprot_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_master_axprot_cg`` channels 5 and 6. The sampler
    holds each AxPROT value of a debug system-bus handshake inside the window
    of the debug master leaf, and samples them only when this value rises. The
    leaf writes 0 at the start of a leg and 1 after its AxPROT check of
    PR-DBG-SB passes. Same rules as ``graded_owner``: a no-op that returns False
    on Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("dbg_axprot_pass", int(bool(passed)), "FCOV-DBG-AXPROT-PASS", log)


def set_rstvec_persist_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.rstvec_persist_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_debug_trace_cg.cp_rstvec_persist``. The sampler
    holds the reset class of the latest CPU reset release whose first retired
    PC is the programmed vector as pending, and samples it only when this value
    rises. The reset entry leaf writes 0 at the start of a persistence leg and
    1 after that leg's persistence check passes. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    return _set_bound("rstvec_persist_pass", int(bool(passed)), "FCOV-RSTVEC-PERSIST-PASS", log)


def set_efimg_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.efimg_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_lc_feat_ctrl_profile_cg.cp_presense_feat`` and
    ``sep_boot_milestone_cg.cp_sense_surface[status1_port1]``. The sampler holds
    each legal outcome inside the window of the eFuse image leaf and samples it
    only when this value rises. The leaf writes 0 before a graded step and 1
    after its check passes. Same rules as ``graded_owner``: a no-op that returns
    False on Verilator. On VCS a sampler without the variable is a testbench
    error.
    """
    return _set_bound("efimg_pass", int(bool(passed)), "FCOV-EFIMG-PASS", log)


def set_tch_overlap_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.tch_overlap_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_token_channel_cg`` ``cp_token_hmac_overlap`` and
    ``cp_go_while_busy``. The sampler holds each event of those points inside
    the window of the token-channel leaf as pending, and samples it only when
    this value rises. The leaf writes 0 at the start of a leg and 1 after the
    check of that leg passes. Same rules as ``graded_owner``: a no-op that
    returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    return _set_bound("tch_overlap_pass", int(bool(passed)), "FCOV-TCH-OVERLAP-PASS", log)


def set_stm_shadow_wr_pass(cell: int | None, log=None) -> bool:
    """Write ``u_sep_fcov.stm_shadow_wr_pass`` (``cell`` + 1 after the check passes, else 0).

    The pass label of ``sep_efuse_secure_tm_cg.x_shadow_wr_block``. ``cell`` is
    ``target * 4 + source * 2 + strap`` (target 0 ``LOCKS``, 1 ``LOCKS_SPARE``, 2
    ``SIP_DIS``, 3 ``SYS_DIS``; source 0 frontdoor, 1 JTAG). The sampler holds the
    readback outcome of each protection-shadow write per cell inside the window
    of the secure test mode leaf, and samples a held cell only when this value
    changes to its code. The leaf writes the code after the check of that cell
    passes and 0 after. Same rules as ``graded_owner``: a no-op that returns
    False on Verilator. On VCS a sampler without the variable is a testbench
    error.
    """
    if cell is not None and not 0 <= cell < 16:
        raise ValueError(f"x_shadow_wr_block cell {cell} is outside 0..15")
    value = 0 if cell is None else cell + 1
    return _set_bound("stm_shadow_wr_pass", value, "FCOV-STM-SHADOW-WR-PASS", log)


def set_ef_hold_tag(tag: int, log=None) -> bool:
    """Write ``u_sep_fcov.ef_hold_tag`` (the tag of the graded step, or 0 for none).

    The held samples of the interface status, lock slot, token channel, secure
    test mode and shim response leaves (``sep_efuse_if_status_cg``,
    ``sep_efuse_lock_policy_cg``, ``sep_token_channel_cg``,
    ``sep_efuse_secure_tm_cg``, ``sep_efuse_jtag_policy_cg``,
    ``sep_efuse_field_value_cg``, ``sep_efuse_map_geometry_cg``,
    ``sep_sec_dis_robustness_cg``), and of the token fault leaf
    (``sep_token_fault_cg`` and the error value of ``sep_token_channel_cg``
    ``cp_code``), and of the locked-field leaf (the legal values of
    ``sep_efuse_lock_policy_cg.cp_locked_field_irq`` and
    ``sep_pic_source_map_cg.cp_src_exclusive_other`` bin ``s34``; an access
    of that leaf with tag 0 samples nothing). Inside the window of one of
    those leaves the sampler holds each event with the tag written here, and
    drops an event while the tag is 0. The leaf writes a new tag before each graded step and
    0 after it. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("ef_hold_tag", tag, "FCOV-EF-HOLD-TAG", log)


def set_ef_hold_pass(tag: int, log=None) -> bool:
    """Write ``u_sep_fcov.ef_hold_pass`` (a passed step tag, or 0).

    The pass label of the held samples of ``set_ef_hold_tag``. When this value
    changes to a tag inside the window of the leaf, the sampler samples every
    event held with that tag and drops it from the hold. The leaf writes the tag
    after every check of that step passed, and 0 at least one ``clk_i`` cycle
    later. A window close of the locked-field leaf drops its held samples.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator.
    On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("ef_hold_pass", tag, "FCOV-EF-HOLD-PASS", log)


def set_lock_exempt_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.lock_exempt_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_efuse_lock_policy_cg.x_exempt_write`` bins
    ``bit0_prog_prod`` and ``bit3_prog_prod_end``. The sampler holds a PROD or
    PROD_END ``LC_STATE`` read after the resense that follows a landed
    ``LC_STATE`` program, and samples it only when this value rises. The lock
    slot leaf writes 0 before the program and 1 after ``CHK-LOCK-EXEMPT-PROG``
    passes. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("lock_exempt_pass", int(bool(passed)), "FCOV-LOCK-EXEMPT-PASS", log)


def set_dma_smc_cpu_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.dma_smc_cpu_pass`` (1 after the checks pass, else 0).

    The pass label of ``sep_dma_endpoint_cg.cp_dma_smc_beat`` bins
    ``cpu_sep_id_prot001_r`` and ``cpu_sep_id_prot001_w``. The sampler holds a
    CPU LSU beat on PR-SMC with the LSU source ID in AxUSER and AxPROT 0b001,
    inside the window of the owner, as pending, and samples it only when this
    value rises; a window close does not drop it, reset does. The leaf writes 0
    before the firmware starts and 1 after every check of the run passed,
    ``CHK-DMA-SMC-CPU`` among them, which grades that AxUSER and that AxPROT.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator. On
    VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("dma_smc_cpu_pass", int(bool(passed)), "FCOV-DMA-SMC-CPU-PASS", log)


def set_km_otp_chg_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.km_otp_chg_pass`` (1 after CHK-OTP-RETIRE passes).

    ``sep_km_otp_change_irq_test`` writes 1 only after the OTP-change sticky
    bit has cleared and CMD_STAT has completed, then 0. The rise samples
    ``informational_otp_change``. A no-op that returns False on Verilator.
    """
    return _set_bound("km_otp_chg_pass", int(bool(passed)), "FCOV-KM-OTP-CHG-PASS", log)


def set_km_cmdset_pass(cmd: int | None, log=None) -> bool:
    """Write ``u_sep_fcov.km_cmdset_pass`` (the bit of ``cmd`` after its check passes, else 0).

    The pass label of the refusals that ``sep_km_command_set_rand_test`` grades
    for ``sep_km_command_cg.cp_cmd_x_outcome``. ``cmd`` is the command ID:
    CMD_KEY_GENERATE, CMD_KEY_REVOKE, CMD_KEY_TRANSFER, CMD_KEY_LOAD,
    CMD_OTP_READ_LOCK_COLD or CMD_ENGINE_SHRED. Inside the window of that leaf
    the sampler holds whether the last frame of each command that reached its
    handler ended with the graded code, and samples the cell only when the bit
    rises. The leaf writes the command after the check of its refusal and the
    ``CHK-ALIVE`` behind it pass, and None at least one ``clk_i`` edge later.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator. On
    VCS a sampler without the variable is a testbench error.
    """
    value = 0 if cmd is None else 1 << (0x22, 0x23, 0x24, 0x26, 0x28, 0x25).index(cmd)
    return _set_bound("km_cmdset_pass", value, "FCOV-KM-CMDSET-PASS", log)


def set_km_strm_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.km_strm_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_km_drbg_fault_cg.cp_df_offset_race`` and of the
    ``first_active_cycle_tready_low`` bin of ``cp_df_stream_violation``. The
    sampler holds a first-active-cycle withdrawal whose read ended with SLVERR,
    data 0, STREAM_ERR 1, IRQ_STATUS.drbg_err 1 and a COUNT_BAD increment as
    pending, and samples it only when this value rises. The DRBG sampler leaf writes 0 at the
    start of each stream-error case and 1 after ``CHK-SMP-STRM`` passes on that
    case. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("km_strm_pass", int(bool(passed)), "FCOV-KM-STRM-PASS", log)


def set_km_pwd_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.km_pwd_pass`` (1 after the check passes, else 0).

    The pass label of the ``withdraw_discards_prefetch`` bin of
    ``sep_km_drbg_sampler_cg.cp_smp_prefetch_active_read``. The sampler holds a
    withdrawal of a partial prefetch word whose next OKAY DATA read returned the
    first full beat after it as pending, and samples it only when this value
    rises. The DRBG sampler leaf writes 0 before its withdrawal leg and 1 after
    ``CHK-SMP-PRE-WITHDRAW`` passes (the next prefetched word is the second live
    beat, with no byte of the partial beat). Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the variable
    is a testbench error.
    """
    return _set_bound("km_pwd_pass", int(bool(passed)), "FCOV-KM-PWD-PASS", log)


def set_km_sbox_in(value: int | None, log=None) -> bool:
    """Write ``u_sep_fcov.km_sbox_in`` (the S-box inputs of one store, or 0 for none).

    ``value`` is ``word_index << 32 | (W ^ Rkey)`` of one KM SRAM scrambled store:
    the 13-bit plaintext word index and the 32-bit data-path S-box input. The
    setter writes it with bit 45 set as the valid bit, and 0 for None. The
    sampler samples ``sep_km_sram_sbox_in_cg`` on each rise of bit 45 inside the
    window of the scrambler leaf. The leaf writes one store after its checks of
    the store run pass, holds it for at least one clk_i edge, and writes 0 for
    at least one edge before the next. Same rules as ``graded_owner``: a no-op
    that returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    if value is not None and not 0 <= value < 1 << 45:
        raise ValueError(f"km_sbox_in value {value:#x} is outside 45 bits")
    v = 0 if value is None else (1 << 45) | value
    return _set_bound("km_sbox_in", v, "FCOV-KM-SBOX-IN", log)


def set_km_efw_tm_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.km_efw_tm_pass`` (1 after the check passes, else 0).

    The pass label of the ``km_strap_set`` and ``host_strap_set`` cells of
    ``sep_km_otp_readout_cg.cp_efw_program``. The sampler holds each program
    in secure test mode as pending when the program interface is idle again,
    and samples it only when this value rises inside the owner window. The
    crossbar leaf writes 0 before its secure test programs and 1 after
    ``CHK-EFW-TM`` passes (equal KM and host results, no fuse change and a zero
    read word). Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("km_efw_tm_pass", int(bool(passed)), "FCOV-KM-EFW-TM-PASS", log)


# Bits of ``km_efw_prog_pass``: the ``km_unlocked_spare`` and ``km_write_locked``
# cells of ``sep_km_otp_readout_cg.cp_efw_program``.
KM_EFW_PROG_PASS_SPARE = 1 << 0
KM_EFW_PROG_PASS_DENY = 1 << 1


def set_km_efw_prog_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.km_efw_prog_pass`` (the passed program checks, or 0).

    The pass label of the ``km_unlocked_spare`` (bit 0,
    ``KM_EFW_PROG_PASS_SPARE``) and ``km_write_locked`` (bit 1,
    ``KM_EFW_PROG_PASS_DENY``) cells of
    ``sep_km_otp_readout_cg.cp_efw_program``. The sampler holds a KM program as
    pending when the program interface is idle again with the result of its
    class, and samples it only when this value rises inside the owner window
    with the bit of that cell set. The crossbar leaf writes bit 0 after
    ``CHK-EFW-PROG`` passes and bit 1 after ``CHK-EFW-DENY`` passes, each alone
    and then 0. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if bits >> 2:
        raise ValueError(f"km_efw_prog_pass bits {bits:#x} are not 0 to 3")
    return _set_bound("km_efw_prog_pass", bits, "FCOV-KM-EFW-PROG-PASS", log)


def set_km_xbar_pass(cells: int, windows: int, log=None, outcomes: int = 0) -> bool:
    """Write ``u_sep_fcov.km_xbar_pass`` (the graded decode cells, or 0).

    The pass label of ``sep_km_integrity_fault_cg`` (``cp_if_window``,
    ``cp_if_offset_class``, ``cp_if_decode_outcome``, ``cp_if_efuse_remap``,
    ``cp_if_vrom_outcome``) and of ``sep_km_otp_readout_cg.cp_efw_read_class``.
    Bit ``8 * row + class`` of ``cells`` is a graded offset cell of
    ``cp_if_offset_class``; bit ``w`` of ``windows`` is a graded window ``w``
    (0 to 23) of ``cp_if_window``. ``outcomes`` holds one bit per graded value:
    bit ``v`` (0 to 5) a ``cp_if_decode_outcome`` value, bit ``6 + v`` a
    ``cp_if_vrom_outcome`` value (and the ``vrom`` bin of ``cp_if_window``),
    bit ``8 + v`` a ``cp_if_efuse_remap`` value, bit ``10 + v`` (``v`` 0 to 11)
    a ``cp_efw_read_class`` value. The sampler holds each cell or value that a
    KM access completed with as seen, and samples the seen ones whose bit is
    set only when this value rises inside the owner window. The crossbar leaf
    writes 0 before its decode walk and the masks after ``CHK-XBAR``,
    ``CHK-XBAR-RSV``, ``CHK-XBAR-EFUSE``, ``CHK-XBAR-SIZE``, ``CHK-EFW-RD``
    and ``CHK-REMAP-BUS`` pass. Same rules as ``graded_owner``: a no-op that
    returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    if cells < 0 or cells >> 128 or windows < 0 or windows >> 24 or outcomes < 0 or outcomes >> 22:
        raise ValueError(
            f"km_xbar_pass masks out of range: cells={cells:#x} windows={windows:#x} "
            f"outcomes={outcomes:#x}"
        )
    if _gate_handle() is None:
        return False
    fcov = cocotb.top.u_sep_fcov
    if not hasattr(fcov, "km_xbar_pass"):
        raise AttributeError("u_sep_fcov has no km_xbar_pass variable (cov/sv/sep_fcov.sv)")
    fcov.km_xbar_pass.value = (outcomes << 152) | (windows << 128) | cells
    if log is not None:
        log.info(
            "FCOV-KM-XBAR-PASS cells=0x%032x windows=0x%06x outcomes=0x%06x",
            cells,
            windows,
            outcomes,
        )
    return True


def set_stitch_state_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.stitch_state_pass`` (1 after a state check passes, else 0).

    The pass label of the LC_STATE stitch leaf bins ``cp_stm_event_x_strap``
    ``sense_done_strap0`` / ``sense_done_strap1`` and ``cp_transition``
    ``test_dev_to_prod_prog``. The sampler holds each of those events inside
    the window of that leaf as pending, and samples it only when this value
    rises. The leaf writes 0 at the start of each state check and 1 after every
    check of that state passed. Same rules as ``graded_owner``: a no-op that
    returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    return _set_bound("stitch_state_pass", int(bool(passed)), "FCOV-STITCH-STATE-PASS", log)


# Bits of ``tr_pass``: the points of the transient RMA leaf.
TR_PASS_TRANSIENT = 1 << 0
TR_PASS_SIMUL = 1 << 1
TR_PASS_RESET = 1 << 2
TR_PASS_PROG_LC = 1 << 3


def set_transient_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.tr_pass`` (the passed checks of the transient RMA leaf, or 0).

    The pass label of ``sep_lc_illegal_transition_cg`` ``x_transient`` (bit 0,
    ``TR_PASS_TRANSIENT``), ``cp_simultaneous_match`` (bit 1, ``TR_PASS_SIMUL``)
    and ``cp_reset_restore`` (bit 2, ``TR_PASS_RESET``), and of
    ``sep_efuse_lock_policy_cg.x_lc_prog_gate`` (bit 3, ``TR_PASS_PROG_LC``).
    The sampler holds each legal outcome of those points inside the window of
    the transient RMA leaf as pending, and samples it only when its bit rises.
    The leaf writes a bit after the check that grades that point passes
    (CHK-TRANSIENT, CHK-TRANSIENT-SIMUL, CHK-TRANSIENT-RESET, CHK-PROG-LC) and
    0 after. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if bits >> 4 or bits < 0:
        raise ValueError(f"tr_pass bits {bits:#x} are not 0 to 15")
    return _set_bound("tr_pass", bits, "FCOV-TR-PASS", log)


def set_demote_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.dem_pass`` (1 after the checks of a cell pass, else 0).

    The pass label of ``sep_dtp_gating_ladder_cg`` ``x_path_case`` and
    ``x_prod_demote_case3``. The sampler holds the legal cells of each
    ``FEAT_CTRL`` read inside the window of the demote leaf as pending, and
    samples them only when this value rises. The leaf writes 1 after every
    check of a cell on the ``FEAT_CTRL`` value it read passed, and 0 after.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator.
    On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("dem_pass", int(bool(passed)), "FCOV-DEM-PASS", log)


# Bits of ``ovr_pass``: the points of the SEC_DIS override leaf.
OVR_PASS_ALONE_OPEN = 1 << 0
OVR_PASS_STM0 = 1 << 1


def set_override_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.ovr_pass`` (the passed checks of the SEC_DIS override leaf, or 0).

    The pass label of ``sep_sec_dis_boot_cg.cp_alone[override_open]`` (bit 0,
    ``OVR_PASS_ALONE_OPEN``) and ``sep_sec_dis_robustness_cg``
    ``x_secdis_stm_feat[secure_tm_0]`` (bit 1, ``OVR_PASS_STM0``). The sampler
    holds each event of those cells inside the window of the override leaf as
    pending, and samples it only when its bit rises. The leaf writes bit 0
    after CHK-OVR-AFTER passes and bit 1 after CHK-OVERRIDE-TM0 passes, and 0
    after. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if bits >> 2 or bits < 0:
        raise ValueError(f"ovr_pass bits {bits:#x} are not 0 to 3")
    return _set_bound("ovr_pass", bits, "FCOV-OVR-PASS", log)


def close_graded_window(log=None) -> bool:
    """Write 0 (no window open). Returns True when written."""
    gate = _gate_handle()
    if gate is None:
        return False
    gate.value = 0
    if log is not None:
        log.info("FCOV-GATE closed")
    return True


def set_esrc_e2e_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.esrc_e2e_pass`` (1 after every check passed, else 0).

    The pass label of the end-to-end entropy leaf, both entries:
    ``sep_esrc_conditioning_cg`` ``cp_biw_scored``, ``cp_seed_handshake``,
    ``cp_genbits_fips[fips_1]``, ``cp_esrc_sink`` and ``cp_fifo_closed_seed``,
    and ``sep_esrc_fault_alert_cg.cp_fifo_flags[underflow_set]``. The sampler
    holds each event of those points inside the window of that leaf as
    pending, and samples it only when this value rises. The leaf writes 0
    before its window opens and 1 after every check of the run, the strict
    scoreboard report included, passed. Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the
    variable is a testbench error.
    """
    return _set_bound("esrc_e2e_pass", int(bool(passed)), "FCOV-ESRC-E2E-PASS", log)


def set_trng_drain_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.trng_drain_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_reset_scope_retention_cg.cp_trng_drain`` and of
    ``cp_iso_order_per_domain[trng_fall]``. The sampler holds each drain
    answer (OKAY, SLVERR) of a TRNG CSR read outstanding when the three TRNG
    paths report isolated, and the TRNG fall with those three paths isolated,
    inside the window of the TRNG reset recovery leaf, and samples them only
    when this value rises. The leaf writes 0 before its window opens and after
    it closes, and 1 after CHK-TRNG-DRAIN passes, which it reaches only after
    CHK-TRNG-ISOLATE-ALL and CHK-TRNG-CLEAR-SYNC passed. Same rules as ``graded_owner``: a no-op
    that returns False on Verilator. On VCS a sampler without the variable is
    a testbench error.
    """
    return _set_bound("trng_drain_pass", int(bool(passed)), "FCOV-TRNG-DRAIN-PASS", log)


def set_drbg_fatal_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.drbg_fatal_pass`` (1 after the checks of a step pass, else 0).

    The pass label of the forced-error leaf: ``sep_drbg_err_inject_cg``,
    ``sep_edn_mode_cg.cp_auto_fifo_words`` and the CSRNG and EDN ``ERR_CODE``
    cells of ``sep_crypto_reset_cg.cp_reset_evidence``. The sampler holds each
    sample of those cells inside the window of the leaf as pending, and samples
    it only when this value rises. The leaf writes 1 after every check of a
    source-bit cell or a command FIFO trial passed, and 0 after. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    return _set_bound("drbg_fatal_pass", int(bool(passed)), "FCOV-DRBG-FATAL-PASS", log)


def set_drbg_seq_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.drbg_seq_pass`` (1 after the checks of an instance pass, else 0).

    The pass label of the DRBG command-sequence leaf: every sample that its
    window takes in ``sep_csrng_cmd_cg``, ``sep_edn_mode_cg``,
    ``sep_crypto_alert_cg.cp_csrng_recov_seq`` and the ``x_line_gate`` and
    ``cp_hw_raise`` cells of ``sep_crypto_intr_cg``. The sampler holds each
    such sample as pending and samples it only when this value rises; the
    pending list clears when the window of the leaf opens. The leaf writes 1
    after every check since its last write of 1 passed, and 0 after. Same
    rules as ``graded_owner``: a no-op that returns False on Verilator. On VCS
    a sampler without the variable is a testbench error.
    """
    return _set_bound("drbg_seq_pass", int(bool(passed)), "FCOV-DRBG-SEQ-PASS", log)


def set_drbg_seq_drop(drop: bool, log=None) -> bool:
    """Write ``u_sep_fcov.drbg_seq_pass`` = 2 (drop) or 0.

    The DRBG command-sequence leaf writes 2 and then 0 when a check or control
    since its last write of ``drbg_seq_pass`` failed. The rise to 2 drops every
    pending sample of that label, so a later pass cannot release a sample of a
    failed instance. Same rules as ``graded_owner``: a no-op that returns False
    on Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("drbg_seq_pass", 2 if drop else 0, "FCOV-DRBG-SEQ-DROP", log)


# Bits of ``u_sep_fcov.esrc_tune_pass``.
ESRC_TUNE_PASS_TUNING = 1 << 0  # the tuning legs passed
ESRC_TUNE_PASS_SCLK = 1 << 1  # CHK-SCLK-DIV of the in-window instance passed (cp_div_ratio)


def set_esrc_tune_pass(passed: bool, log=None, bits: int = ESRC_TUNE_PASS_TUNING) -> bool:
    """Write ``u_sep_fcov.esrc_tune_pass`` (``bits`` after the checks pass, else 0).

    The pass label of ``sep_esrc_noise_gen_cg`` ``cp_detune_mode`` and
    ``cp_detune_lane``, of ``sep_esrc_fault_alert_cg.cp_autotune`` and of the
    AUTOTUNE_FAIL cells of ``sep_crypto_intr_cg`` ``x_esrc_status_enable`` and
    ``cp_esrc_raise_path``. The
    sampler holds each hit of those bins inside the window of the autotune
    detune leaf as pending, and samples them only when this value rises; the
    opening of that window drops older pending hits. The leaf writes 0 before
    its tuning legs and pulses bit 0 after every check and control of those legs
    passed. Bit 1 (``ESRC_TUNE_PASS_SCLK``) is the label of
    ``sep_esrc_noise_gen_cg.cp_div_ratio``: the leaf writes it after the
    in-window CHK-SCLK-DIV instance of a divide value passes, and the sampler
    samples the lane-period hits of that window only on its rise. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    if bits not in (ESRC_TUNE_PASS_TUNING, ESRC_TUNE_PASS_SCLK):
        raise ValueError(f"esrc_tune_pass bits {bits:#x} are not one label bit")
    return _set_bound("esrc_tune_pass", bits if passed else 0, "FCOV-ESRC-TUNE-PASS", log)


def set_km_ss_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.km_ss_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_km_sideload_delivery_cg.cp_sd_single_share``. The
    sampler holds the cell of a single-share AES delivery after a KM wipe as
    pending from the KEY_VALID rise, and samples it only when this value rises.
    The key-bank leaf writes 0 before each single-share instance and 1 after
    ``CHK-SINGLE-SHARE`` passes on that instance (the sideload ciphertext equals
    the AES-256 golden of the written key). Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the
    variable is a testbench error.
    """
    return _set_bound("km_ss_pass", int(bool(passed)), "FCOV-KM-SS-PASS", log)


# Bits of ``u_sep_fcov.km_sk_pass``, the shared-key pass label of the key-bank leaf.
KM_SK_PASS_CONSUME = 1 << 0
KM_SK_PASS_WORDS = 1 << 1
KM_SK_PASS_IRQ = 1 << 2


def set_km_sk_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.km_sk_pass`` (the passed shared-key checks, or 0).

    The pass label of ``sep_km_abr_shared_key_cg``. The sampler holds the
    ``cp_sk_write_dir`` cells from the ``MLKEM_SHARED_KEY.KEY_CTRL`` writes and
    samples them on the rise of ``KM_SK_PASS_CONSUME``, which the key-bank leaf
    writes after ``CHK-BANK-SK-CONSUME`` passes. It holds
    ``cp_sk_delivery_state[firmware_consumes]`` and samples it on the rise of
    ``KM_SK_PASS_WORDS``, written after ``CHK-BANK-SK-SW`` passes. It holds the
    ``cp_sk_interrupt`` line cells and samples them on the rise of
    ``KM_SK_PASS_IRQ``, written after ``CHK-BANK-SK-IRQ`` passes; any other
    change of the label drops them. The leaf writes 0 before the consume step
    and before the interrupt step. Same rules as ``graded_owner``: a no-op
    that returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    return _set_bound("km_sk_pass", bits & 0b111, "FCOV-KM-SK-PASS", log)


# Bits of ``u_sep_fcov.xhs_pass``, the pass label of the external stream handshake
# leaf. Index 0 is the crypto stream (1), index 1 the pool stream (2); the depth
# bits are indexed by the internal stream 0, 1, 2.
XHS_PASS_FULL = (1 << 0, 1 << 1)
XHS_PASS_PARTIAL = (1 << 2, 1 << 3)
XHS_PASS_STALL = (1 << 4, 1 << 5)
XHS_PASS_POOL_POP = 0b111 << 6
XHS_PASS_FIFO_DEPTH = (1 << 9, 1 << 10, 1 << 11)
XHS_PASS_WIDTH = 12


def set_xhs_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.xhs_pass`` (the passed checks of the external stream leaf, or 0).

    The pass label of ``sep_entropy_delivery_cg`` ``x_ext_beat`` (``XHS_PASS_FULL``,
    ``XHS_PASS_PARTIAL``), ``cp_ext_stall`` (``XHS_PASS_STALL``), ``cp_pool_pop``
    (``XHS_PASS_POOL_POP``: pop at level 2 to 31, pop at 32, feed at 31) and
    ``cp_adapter_fifo_depth`` (``XHS_PASS_FIFO_DEPTH``). Inside the window of the
    external stream handshake leaf the sampler holds each event of those cells as
    pending, and samples it only when its bit rises; a closed window drops it, and a
    broken hold drops a held depth cell. The leaf writes the bits after the check
    that grades the cell passes, and 0 after. Same rules as ``graded_owner``: a no-op
    that returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    if bits < 0 or bits >> XHS_PASS_WIDTH:
        raise ValueError(f"xhs_pass bits {bits:#x} are not {XHS_PASS_WIDTH} bits")
    return _set_bound("xhs_pass", bits, "FCOV-XHS-PASS", log)


def set_iprst_edn_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.iprst_edn_pass`` (1 after the check passes, else 0).

    The pass label of the legal cells of
    ``sep_crypto_reset_cg.cp_sw_rst_edn_cancel``. The sampler holds each clean
    cancel inside the window of the per-IP reset leaf as pending from the
    reset release, and samples them only when this value rises. The leaf writes
    0 at its start and 1 after CHK-EDN-DISCARD passes, then 0. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    return _set_bound("iprst_edn_pass", int(bool(passed)), "FCOV-IPRST-EDN-PASS", log)


# Bits of ``u_sep_fcov.esrc_pa_pass``: one per check of the persistent-alert
# leaf that releases held cells (the CzPa* localparams of cov/sv/sep_fcov.sv).
ESRC_PA_RESET = 1 << 0  # CHK-PF-RESET
ESRC_PA_TRIP_COUNT = 1 << 1  # CHK-PF-TRIP-COUNT
ESRC_PA_NOTRIP = 1 << 2  # CHK-PF-NOTRIP
ESRC_PA_CONSEC = 1 << 3  # CHK-PF-CONSEC
ESRC_PA_DISABLE = 1 << 4  # CHK-PF-DISABLE
ESRC_PA_HALT = 1 << 5  # CHK-PF-HALT
ESRC_PA_RECOVER_E = 1 << 6  # CHK-PF-RECOVER, exit by MODULE_ENABLE
ESRC_PA_RECOVER_R = 1 << 7  # CHK-PF-RECOVER, exit by TRNG reset
# CHK-SM-ERR legs set and reset_clears (cp_sm_err, PERSISTENT_FAILURE), and
# CHK-SM-ERR-W1C (cp_sm_err w1c_clears and w0_keeps only).
ESRC_PA_SM_ERR = 1 << 8


def set_esrc_pa_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.esrc_pa_pass`` (the passed check bits ``ESRC_PA_*``, or 0).

    The pass label of the cells that ``sep_esrc_persistent_alert_rand_test``
    owns in ``sep_esrc_fault_alert_cg`` (``cp_alert_threshold``, ``cp_any_fail``,
    ``cp_alert_hang``, ``cp_sm_err``), ``sep_esrc_startup_health_cg`` (``cp_window_class``,
    ``x_enable_boot``) and ``sep_crypto_intr_cg`` (the PERSISTENT_FAILURE cells
    of ``x_esrc_status_enable`` and ``cp_esrc_raise_path``). The sampler holds
    each event of those cells inside the window of the leaf as pending, clears
    the pending cells when a window opens, and samples a cell only when a bit of
    a check that grades it rises. The leaf writes the bit after that check
    passes, holds it two clocks and writes 0. Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the variable
    is a testbench error.
    """
    if bits >> 9 or bits < 0:
        raise ValueError(f"esrc_pa_pass bits {bits:#x} are not 0 to 0x1ff")
    return _set_bound("esrc_pa_pass", bits, "FCOV-ESRC-PA-PASS", log)


# Bits of ``u_sep_fcov.esrc_cnt_pass``: one per check of the conditioning leaf
# (the CzCnt* localparams of cov/sv/sep_fcov.sv).
ESRC_CNT_PASS_PERIOD = 1 << 0  # CHK-COND-PERIOD-RATIO (cp_sample_clk_div)
ESRC_CNT_PASS_FIRST_STROBE = 1 << 1  # CHK-COND-FIRST-STROBE (cp_first_strobe)
ESRC_CNT_PASS_FIRST_PUSH = 1 << 2  # CHK-COND-FIRST-PUSH (cp_ds_first_push)
# CHK-COND-CTRL-CELL (x_path_fifo_off), one bit per
# (BYPASS_ENTROPY_COMPRESSOR, SHA256_WHITENING_ENABLE) cell with FIFO_CTRL.ENABLE = 0.
ESRC_CNT_PASS_CTRL_CELL = {(1, 1): 1 << 3, (1, 0): 1 << 4, (0, 1): 1 << 5, (0, 0): 1 << 6}
ESRC_CNT_PASS_DECOR_MASK = 1 << 7  # CHK-COND-DECOR-MASK (x_decor_mask_class)
ESRC_CNT_PASS_LANES_OFF = 1 << 8  # CHK-COND-LANES-OFF (cp_lane_pop no_lane)
ESRC_CNT_PASS_DS_INTERVAL = 1 << 10  # CHK-COND-DS-INTERVAL (cp_ds_interval)
ESRC_CNT_PASS_BITS = 11


def set_esrc_cnt_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.esrc_cnt_pass`` (the passed check bits ``ESRC_CNT_PASS_*``, or 0).

    The pass label of ``cp_sample_clk_div``, ``cp_first_strobe``,
    ``cp_ds_first_push``, ``x_path_fifo_off``, ``x_decor_mask_class``, the
    ``no_lane`` bin of ``cp_lane_pop`` and ``cp_ds_interval`` of
    ``sep_esrc_conditioning_cg``,
    which ``sep_esrc_conditioning_matrix_rand_test`` owns. The sampler reads
    the class of the stored value that the check graded (``SAMPLE_CLK_DIV``,
    ``DOWNSAMPLE_RATE``, the ``CTRL`` path with ``FIFO_CTRL.ENABLE``, the
    ``ENTROPY_BYTE_MASK`` population, ``RING_OSC_ENABLE``) only when a bit
    rises. The leaf writes the bit after the check passes, while the graded
    value is still stored, holds it two clocks and writes 0. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a
    sampler without the variable is a testbench error.
    """
    if bits < 0 or bits >> ESRC_CNT_PASS_BITS:
        raise ValueError(f"esrc_cnt_pass bits {bits:#x} are not 0 to 0x7ff")
    return _set_bound("esrc_cnt_pass", bits, "FCOV-ESRC-CNT-PASS", log)


def set_esrc_fifo_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.esrc_fifo_pass`` (the passed check bits, or 0).

    The pass label of ``x_fifo_op_level`` and ``x_churn_level`` of
    ``sep_esrc_conditioning_cg``, which ``sep_esrc_fifo_flow_rand_test`` owns
    (the CzFifo* localparams of cov/sv/sep_fcov.sv): bit 0 CHK-FIFO-FILL,
    bit 1 CHK-FIFO-POP, bit 2 CHK-FIFO-POP-LIVE (one graded window), bit 3
    CHK-FIFO-CHURN. The sampler holds each cell at its FIFO operation inside
    the window and samples it only when the bit of the check that grades it
    rises; every rise drops the other held cells. The leaf writes the bit
    after the check passes, holds it two clocks and writes 0. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a
    sampler without the variable is a testbench error.
    """
    if bits < 0 or bits >> 4:
        raise ValueError(f"esrc_fifo_pass bits {bits:#x} are not 0 to 0xf")
    return _set_bound("esrc_fifo_pass", bits, "FCOV-ESRC-FIFO-PASS", log)


def set_bfault_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.bfault_pass`` (1 after the checks of an instance pass, else 0).

    The pass label of the points that ``sep_cpu_bridge_fault_matrix_rand_test``
    owns in ``sep_fault_source_report_cg``, ``sep_fault_source_ack_cg`` and
    ``sep_dma_host_fault_cg``. The sampler holds each legal outcome inside the
    window of that leaf as pending and samples the held outcomes only when this
    value rises; a fall to 0, a window close and a reset drop them. The leaf
    writes 0 at the start of a graded instance and 1 after the checks of that
    instance pass. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("bfault_pass", int(bool(passed)), "FCOV-BFAULT-PASS", log)


# Bits of ``u_sep_fcov.km_cpu_pass``: one per check of the KM cpu-protect leaf
# that releases held cells (the Kcp* localparams of cov/sv/sep_fcov.sv).
KCP_TRAP = 0  # CHK-TRAP-WIPE and CHK-TRAP-CLR of a trap kind
KCP_EXEC_OK = 1  # CHK-EXEC-OK (C0, C2)
KCP_EXEC = 2  # CHK-EXEC (C1, C3, C5, C6)
KCP_LOCKOUT = 3  # CHK-LOCKOUT (C2)
KCP_EXEC_RST = 4  # CHK-EXEC-RST
KCP_LOCK_FETCH = 5  # CHK-LOCKOUT-FETCH and CHK-LOCKOUT-ORDER (C4)


def set_km_cpu_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.km_cpu_pass`` (the passed check bits ``1 << KCP_*``, or 0).

    The pass label of the cells that ``sep_km_cpu_protect_rand_test`` owns in
    ``cp_mem_iface_req``, the execute-protection points, ``cp_fr_err_out``
    (except ``port_equals_pic``), ``cp_km_trap_cause``, ``cp_vw_pre_contents``,
    ``cp_vw_effect`` and ``cp_if_rom_write``. The sampler holds each event of
    those cells inside the window of the leaf as pending, clears the pending
    cells on every clock with the window closed, and samples a cell only when a
    bit of a check that grades it rises. The leaf writes the bit after that
    check passes, holds it two clocks and writes 0. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    if bits >> 6 or bits < 0:
        raise ValueError(f"km_cpu_pass bits {bits:#x} are not 0 to 0x3f")
    return _set_bound("km_cpu_pass", bits, "FCOV-KM-CPU-PASS", log)


def set_lite_split_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.lite_split_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_fabric_inbound_aperture_cg.cp_lite_split``. The
    sampler holds the cell of the last System Interface completion inside the
    window of ``sep_fabric_inbound_filter_rule_matrix_test`` and samples it
    only when this value rises. The leaf writes 0 before each burst, and 1
    after the check of that burst passes, holds it two clocks and writes 0.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator.
    On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("lite_split_pass", int(bool(passed)), "FCOV-LITE-SPLIT-PASS", log)


def set_row_pass(value: int, log=None) -> bool:
    """Write ``u_sep_fcov.row_pass`` (1 release, 2 drop, 3 release with cache,
    4 release of the TRNG reply samples, 0 idle).

    The pass label of ``sep_fabric_row_response_matrix_test`` (owner 231):
    ``sep_aperture_reserved_access_cg`` (``cp_row_cell``, ``cp_row_init_dir``,
    ``cp_aperture_offset_dir``, ``cp_non_aliasing``),
    ``sep_crypto_bus_access_cg.cp_otbn_cache_reg``, the legal
    ``cp_burst_region`` bins and ``cp_si_pool``. Also the label of
    ``sep_unmapped_access_policy_test`` (owner 755: ``cp_row_cell``,
    ``cp_array_tail``) and ``sep_fabric_deadspace_decode_test`` (owner 234:
    ``cp_row_cell``, the legal ``sep_fabric_trng_reply_cg`` samples). The
    sampler holds each sample of those points inside the window of its owner as
    pending and samples it only when this value rises to 1, 3 or 4; a rise to 2
    drops every pending sample. ``cp_otbn_cache_reg`` samples only on a rise to
    3; the TRNG reply samples only on a rise to 4, which samples no other held
    sample; any other rise drops the held samples it does not release. The leaf
    writes 2 and then 0 at the start of each graded instance and 2 when a check
    fails, and writes 1 (3 for an instance of the OTBN cache leg after
    CHK-ROW-CACHE, 4 for a repeated TRNG access after its check) and then 0
    after every check of the instance passed. Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the
    variable is a testbench error.
    """
    if value not in (0, 1, 2, 3, 4):
        raise ValueError(f"row_pass {value} is not 0, 1, 2, 3 or 4")
    return _set_bound("row_pass", value, "FCOV-ROW-PASS", log)


def set_rebase_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.rebase_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_fabric_inbound_aperture_cg.cp_filter_order``. The
    sampler holds each code of the window of ``sep_fabric_inbound_rebase_test``
    and samples the held codes only when this value rises inside that window.
    The leaf writes 1 after CHK-REBASE-FILTER-FIRST passes, holds it two clocks
    and writes 0. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("rebase_pass", int(bool(passed)), "FCOV-REBASE-PASS", log)


def set_writeback_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.writeback_pass`` (1 after the check passes, else 0).

    The pass label of ``sep_filter_range_granule_cg.cp_writeback``. The sampler
    holds each read-back code of the window of
    ``sep_fabric_inbound_filter_window_walk_test`` and samples the held codes
    only when this value rises inside that window. The leaf writes 1 after
    CHK-WALK-WRITEBACK of the graded pass passes over all four halves, holds it
    two clocks and writes 0. Same rules as ``graded_owner``: a no-op that
    returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    return _set_bound("writeback_pass", int(bool(passed)), "FCOV-WRITEBACK-PASS", log)


def set_pbem_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.pbem_pass`` (1 after the checks pass, else 0).

    The pass label of ``sep_fault_source_report_cg.cp_partial_narrow``. The
    sampler holds each partial-write and narrow-read outcome of the window of
    ``sep_periph_bus_err_misaligned_test`` and samples the held outcomes only
    when this value rises inside that window. The leaf writes 1 after
    CHK-MISALIGN-RD and CHK-MISALIGN-LATCH of a block probe pass, holds it two
    clocks and writes 0. Same rules as ``graded_owner``: a no-op that returns
    False on Verilator. On VCS a sampler without the variable is a testbench
    error.
    """
    return _set_bound("pbem_pass", int(bool(passed)), "FCOV-PBEM-PASS", log)


# Sources whose cp_src_exclusive_other bin waits for the exo_pass label.
EXO_PASS_SOURCES = (35, 36, 41, 42, 43)


def exo_pass_bit(src: int) -> int:
    """Bit of ``exo_pass`` that releases the held ``cp_src_exclusive_other`` bin of ``src``."""
    if src not in EXO_PASS_SOURCES:
        raise ValueError(f"source {src} has no exo_pass bit (sources {EXO_PASS_SOURCES})")
    return 1 << (src - 32)


def set_exo_pass(mask: int, log=None) -> bool:
    """Write ``u_sep_fcov.exo_pass`` (one bit per passed source check, or 0).

    The pass label of ``sep_pic_source_map_cg.cp_src_exclusive_other`` bins
    s35, s36 and s41 to s43. The sampler holds each exclusive rise of those
    sources in the window of their owner and samples a held rise only when bit
    ``source - 32`` (``exo_pass_bit``) rises; the release does not depend on
    the window. The owner writes the bit after CHK-SRC<source>-RISE passes,
    keeps the bits of the checks that passed before it, holds the value at
    least one clock and writes 0 at the end. Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the
    variable is a testbench error.
    """
    allowed = 0
    for src in EXO_PASS_SOURCES:
        allowed |= exo_pass_bit(src)
    if mask & ~allowed:
        raise ValueError(f"exo_pass 0x{mask:x} sets a bit outside 0x{allowed:x}")
    return _set_bound("exo_pass", mask, "FCOV-EXO-PASS", log)


# Bits of ``u_sep_fcov.abr_pic_pass``: one per bin of
# ``sep_abr_completion_cg.cp_abr_pic``, each written after the check of its edge.
ABR_PIC_ERROR_RISE = 0  # error_rise_on_trig, CHK-PIC-ERROR-RISE
ABR_PIC_ERROR_W1C = 1  # error_fall_on_w1c, CHK-PIC-ERROR-W1C
ABR_PIC_NOTIF_RISE = 2  # notif_rise_on_done, CHK-PIC-NOTIF-RISE
ABR_PIC_NOTIF_W1C = 3  # notif_fall_on_w1c, CHK-PIC-NOTIF-W1C
ABR_PIC_PASS_BITS = 4


def set_abr_pic_pass(mask: int, log=None) -> bool:
    """Write ``u_sep_fcov.abr_pic_pass`` (one bit per passed edge check, or 0).

    The pass label of ``sep_abr_completion_cg.cp_abr_pic``. The sampler holds
    the first armed edge of each bin inside the window of
    ``sep_abr_mldsa_keygen_kat_test`` and samples it only when the bit of that
    bin (``ABR_PIC_*``) rises inside that window; the next write that arms the
    bin, a window close and a reset drop it. The owner writes the bit after the
    check of that edge passes, keeps the bits of the checks that passed before
    it, holds the value at least one clock and writes 0 at the end. Same rules
    as ``graded_owner``: a no-op that returns False on Verilator. On VCS a
    sampler without the variable is a testbench error.
    """
    if mask < 0 or mask >> ABR_PIC_PASS_BITS:
        raise ValueError(f"abr_pic_pass 0x{mask:x} is out of range")
    return _set_bound("abr_pic_pass", mask, "FCOV-ABR-PIC-PASS", log)


# Cells of ``u_sep_fcov.dbg_sba_pass``: bit k releases held cell k of
# ``sep_debug_master_target_matrix_test`` (owner 528). Bits 0 to 12 are the bins
# of ``sep_debug_trace_cg.cp_sba_target``, 13 and 14 ``cp_dbg_sb_id``, 15 to 18
# ``cp_dbg_nc``, 19 to 22 ``cp_dbg_remap``, 23 ``cp_dbg_rstb_dm``, 24 to 27
# ``cp_dmi_aperture`` and 28, 29 the legal bins of ``cp_dmi_uncore``.
DBG_SBA_CELLS = (
    "sram",
    "sram_alias",
    "wdt",
    "hmac",
    "cpu_ctrl_sw_debug",
    "scratch_cold",
    "dma",
    "reset_ctrl_rw",
    "spi_csid_rw",
    "pool_status_r64",
    "pool_w_slverr",
    "ext_ok",
    "ext_err",
    "id_hi_zero_r",
    "id_hi_zero_w",
    "rom_r",
    "rom_w",
    "iccm_r",
    "iccm_w",
    "ap_r",
    "ap_w",
    "stee_r",
    "stee_w",
    "dmactive_cleared",
    "enable0_core",
    "enable0_upper",
    "enable1_core",
    "enable1_upper",
    "disabled_lower_never",
    "disabled_upper_never",
)


def dbg_sba_bits(*cells: str) -> int:
    """The ``dbg_sba_pass`` bits of the named cells (``DBG_SBA_CELLS``)."""
    bits = 0
    for cell in cells:
        if cell not in DBG_SBA_CELLS:
            raise ValueError(f"{cell!r} is not a dbg_sba_pass cell ({', '.join(DBG_SBA_CELLS)})")
        bits |= 1 << DBG_SBA_CELLS.index(cell)
    return bits


def set_dbg_sba_pass(mask: int, log=None) -> bool:
    """Write ``u_sep_fcov.dbg_sba_pass`` (one bit per cell a passed check grades, or 0).

    The pass label of the cells that ``sep_debug_master_target_matrix_test``
    owns in ``sep_debug_trace_cg`` (``cp_sba_target``, ``cp_dbg_sb_id``,
    ``cp_dbg_nc``, ``cp_dbg_remap``, ``cp_dbg_rstb_dm``, ``cp_dmi_aperture``)
    and ``sep_documented_absence_cg.cp_dmi_uncore`` (its legal bins). The
    sampler holds each cell an event hits inside the window of the leaf, and
    samples a held cell only when its bit (``dbg_sba_bits``) rises; a window
    close and a reset drop every held cell, and the illegal bins of
    ``cp_dmi_uncore`` sample at once. The leaf writes the bits of the cells its
    checks grade after every check of the instance passed, holds them two
    clocks, writes 0 and then closes the window. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    if mask < 0 or mask >> len(DBG_SBA_CELLS):
        raise ValueError(f"dbg_sba_pass 0x{mask:x} is out of range")
    return _set_bound("dbg_sba_pass", mask, "FCOV-DBG-SBA-PASS", log)


def set_dma_ep_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.dma_ep_pass`` (1 after every check of the run passed, else 0).

    The pass label of the cells of ``sep_fabric_dma_endpoint_matrix_test``
    other than the CPU cells of ``cp_dma_smc_beat``: every bin of
    ``cp_dma_pair`` and ``cp_dma_addr_form``, ``cp_dma_smc_beat``
    ``user0_len0_r`` and ``user0_len0_w``, ``cp_ext_init_dir_dma``,
    ``cp_out_attr[dma_smu_user_sep]``, the DMA samples of ``cp_instance_dir``,
    ``cp_local_alias_twin[dma_ext_top_alias]``, ``sil_dma_not_connected`` and
    ``cp_filter_csr_write``. The sampler holds each event of those cells inside
    the window of the owner and samples each held cell once when this value
    rises; a window close does not drop a held cell, reset does. The leaf
    writes 0 before the firmware starts and 1 after every check of the run
    passed, holds it for at least one clk_i edge and writes 0. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    return _set_bound("dma_ep_pass", int(bool(passed)), "FCOV-DMA-EP-PASS", log)


# Bits of ``u_sep_fcov.pic_fw_pass`` (the Pfp* localparams of
# cov/sv/sep_fcov.sv): one per graded leg kind of the PIC firmware leaves.
# sep_pic_priority_gate_rand_test (owner 320) writes bits 0 to 7.
PFP_ROUND = 0  # a priority round: CHK-GATED, CHK-STAY-PENDING, CHK-NEVER, CHK-WINNER, CHK-FLIP
PFP_RESET = 1  # the reset window: CHK-NONE-BEFORE-PROGRAM
PFP_THRESHOLD = 2  # CHK-THRESHOLD
PFP_NEST = 3  # CHK-NEST
PFP_TIMER = 4  # an internal-timer leg: CHK-INT-TIMER-HOLD or CHK-INT-TIMER-TRAP
PFP_IDLE = 5  # the idle and control legs: CHK-MIP-IDLE, CHK-CONTROL, CHK-NO-TIMER-TRAP
PFP_SOFT = 6  # the soft-pin leg: CHK-SOFT-PIN
PFP_DROP_320 = 7  # drop every held owner-320 sample
PFP_320_MASK = 0xFF
# sep_nmi_vector_bark_rand_test (owner 324) writes bit 16 after CHK-NMI-IN-EXT
# passes: it releases the held ``sep_nmi_concurrency_cg.cp_nmi_in_ext_handler``
# sample (``PfpNmiInExt``).
PIC_FW_PASS_NMI_IN_EXT = 16
# sep_pic_reg_rand_test (owner 318) writes bit 17 after every CHK line of a
# graded firmware leg passed: it releases the held access and value cells of
# ``sep_pic_reg_map_cg`` (``PfpPicReg``).
PIC_FW_PASS_PIC_REG = 17
# sep_nmi_vector_bark_rand_test (owner 324) writes bit 18 after every firmware
# check of a graded bark leg passed: it releases the held bark cells of
# ``sep_nmi_concurrency_cg``, ``sep_pic_no_delivery_cg`` and
# ``sep_nmi_vector_cfg_cg`` (``PfpNmiBark``).
PIC_FW_PASS_NMI_BARK = 18
# sep_nmi_vector_bark_rand_test (owner 324) writes bit 19 once, after every
# check of the run passed (the host checks CHK-NMI-TAKEN and CHK-BARK-VEC
# included): it releases the held ``sep_nmi_vector_cfg_cg.cp_nmi_target``
# cells (``PfpNmiTarget``).
PIC_FW_PASS_NMI_TARGET = 19
# sep_pic_reg_rand_test (owner 318) writes bit 20 at the start of each graded
# leg and on a FAIL line: it drops the held owner-318 cells (``PfpDrop318``).
PIC_FW_PASS_DROP_318 = 20
# sep_nmi_vector_bark_rand_test (owner 324) writes bit 21 at the start of each
# graded leg and on a FAIL line: it drops the held bark cells and the held
# ``cp_nmi_in_ext_handler`` sample (``PfpDrop324``). The held
# ``cp_nmi_target`` cells do not drop on it.
PIC_FW_PASS_DROP_324 = 21
PFP_MASK = (
    PFP_320_MASK
    | (1 << PIC_FW_PASS_NMI_IN_EXT)
    | (1 << PIC_FW_PASS_PIC_REG)
    | (1 << PIC_FW_PASS_NMI_BARK)
    | (1 << PIC_FW_PASS_NMI_TARGET)
    | (1 << PIC_FW_PASS_DROP_318)
    | (1 << PIC_FW_PASS_DROP_324)
)


def set_pic_fw_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.pic_fw_pass`` (the passed leg bits, or 0).

    The pass label of the PIC firmware leaves. Bits 0 to 7 (``PFP_*``) are
    the cells that ``sep_pic_priority_gate_rand_test`` owns in
    ``sep_pic_enable_priority_cg``, ``sep_pic_delivery_cg`` and
    ``sep_cpu_nonpic_irq_cg``: the sampler holds each legal sample of those
    points inside the window of the leaf as pending at its DUT event and
    samples a held cell only when a bit of a leg whose checks grade it rises
    (``pfp_mask`` in the sampler); the illegal bins sample at once. A rise of
    ``PFP_DROP_320``, a reset and the window of another owner drop those held
    cells. Bits 16 and 18 (``sep_nmi_vector_bark_rand_test``) and bit 17
    (``sep_pic_reg_rand_test``) release the held cells of those owners; a
    rise of the drop bit of the owner (20 for ``sep_pic_reg_rand_test``, 21
    for ``sep_nmi_vector_bark_rand_test``, written at the start of each
    graded leg and on a FAIL line), a reset and the next window open of the
    owner drop them. Bit 19
    (``sep_nmi_vector_bark_rand_test``, once per run after every check
    passed) releases the held ``cp_nmi_target`` cells, which survive the cold
    reset between its two boots; the window of another owner drops them. Each leaf writes the
    bit of a leg after every check of that leg passed, holds the value two
    clocks and writes 0. Same rules as ``graded_owner``: a no-op that
    returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    if bits < 0 or bits & ~PFP_MASK:
        raise ValueError(f"pic_fw_pass bits {bits:#x} are not inside {PFP_MASK:#x}")
    return _set_bound("pic_fw_pass", bits, "FCOV-PIC-FW-PASS", log)


def set_twin_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.twin_pass`` (1 after every check of the run passed, else 0).

    The pass label of the ``sep_cpu_lsu_alias_window_twin_test`` cells of
    ``sep_remap_alias_cg`` (``cp_local_alias_twin``, ``cp_local_alias_moved``).
    The sampler holds each cell of an LSU request inside the window of that leaf
    as pending and samples the held cells only when this value rises; a window
    close and a reset drop them. The leaf writes 0 when it opens the window, and
    1 after every check of the run passed, holds it two clocks and writes 0.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator. On
    VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("twin_pass", int(bool(passed)), "FCOV-TWIN-PASS", log)


# Bits of ``u_sep_fcov.isa_pmp_pass`` (the IsaPass* localparams of
# cov/sv/sep_fcov.sv). Bit i (0 to 15) releases ``cp_pmp_entry`` entry[i].
ISA_PMP_PASS_ENTRIES = 16
ISA_PMP_PASS_MRAC = 16  # cp_mrac_no_perm, CHK-MRAC
ISA_PMP_PASS_LS_BIT0 = 17  # cp_lockstep_inert ctrl_bit0_status0, CHK-LOCKSTEP-INERT
ISA_PMP_PASS_LS_BIT1 = 18  # cp_lockstep_inert ctrl_bit1_status0, CHK-LOCKSTEP-INERT
ISA_PMP_PASS_ICLS = 19  # cp_instr_class, CHK-ISA
ISA_PMP_PASS_TRAP = 20  # cp_traced_event taken_trap, CHK-ISA and CHK-MRAC
ISA_PMP_PASS_BITS = 21


def set_isa_pmp_pass(mask: int, log=None) -> bool:
    """Write ``u_sep_fcov.isa_pmp_pass`` (one bit per released cell group, or 0).

    The pass label of the ``sep_cpu_isa_pmp_csr_test`` cells of
    ``cp_pmp_entry``, ``cp_mrac_no_perm``, ``cp_lockstep_inert``,
    ``cp_instr_class`` and ``cp_traced_event`` (taken_trap). The sampler holds
    each of those cells at its event inside the window of that leaf, and
    samples a held cell only when its bit (``ISA_PMP_PASS_*``, or bit i for
    entry i) rises with that window closed; a reset and the next window open
    drop the held cells. The leaf grades its firmware console after the run
    and adds each bit as soon as the checks that grade its cell pass, holding
    each write two clocks; it writes 0 after the last check or on a FAIL. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if mask < 0 or mask >> ISA_PMP_PASS_BITS:
        raise ValueError(f"isa_pmp_pass 0x{mask:x} is out of range")
    return _set_bound("isa_pmp_pass", mask, "FCOV-ISA-PMP-PASS", log)


def set_ifu_remap_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.ifu_remap_pass`` (1 after every check of the run passed, else 0).

    The pass label of the ``sep_cpu_ifu_lsu_alias_remap_matrix_test`` cells
    ``cp_cpu_single_beat[ifu_ar]`` and ``cp_master_ch[ifu_ar_101]``. The sampler
    holds each IFU read handshake of such a cell inside the window of that leaf
    and samples the held cells only when this value rises, also after the
    window closed; a reset drops them, and an illegal ``cp_master_ch`` value
    samples at once. The leaf writes 0 when it opens the window, and 1 after
    CHK-IFU-AXPROT and CHK-IFU-SINGLE-BEAT passed, holds it two clocks and
    writes 0. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("ifu_remap_pass", int(bool(passed)), "FCOV-IFU-REMAP-PASS", log)


def set_tcm_trap_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.tcm_trap_pass`` (1 after every check of the run passed, else 0).

    The pass label of every legal ``sep_tcm_ecc_cpu_trap_test`` outcome on
    ``sep_cpu_ecc_irq_cg`` and ``cp_traced_event``. The sampler counts each such
    outcome inside the window of that leaf as pending and samples the pending
    counts only when this value rises, also after the window closed; a reset
    drops them, and an illegal outcome samples at once. The leaf writes 0 before
    the boot, and 1 after every check of the run passed, holds it two clocks and
    writes 0. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("tcm_trap_pass", int(bool(passed)), "FCOV-TCM-TRAP-PASS", log)


# Values of ``u_sep_fcov.spi_csr_irq_pass`` (the ScpRelease / ScpDrop bits and
# the ScpFam + f family bits of cov/sv/sep_fcov.sv).
SPI_CSR_IRQ_PASS_RELEASE = 1  # bit 0: release the held owner-410 cells
SPI_CSR_IRQ_PASS_DROP = 2  # bit 1: drop the held owner-410 cells
_SPI_CSR_IRQ_FAM_LSB = 2
SPI_CSR_IRQ_FAM_SEC = 1 << (_SPI_CSR_IRQ_FAM_LSB + 0)  # cp_event_src_x_en_x_cond
SPI_CSR_IRQ_FAM_IES = 1 << (_SPI_CSR_IRQ_FAM_LSB + 1)  # cp_intr_en_x_state
SPI_CSR_IRQ_FAM_CF = 1 << (_SPI_CSR_IRQ_FAM_LSB + 2)  # cp_clear_form
SPI_CSR_IRQ_FAM_SW = 1 << (_SPI_CSR_IRQ_FAM_LSB + 3)  # cp_swrst_midseg
SPI_CSR_IRQ_FAM_MK = 1 << (_SPI_CSR_IRQ_FAM_LSB + 4)  # cp_masked_kind
SPI_CSR_IRQ_FAM_RC = 1 << (_SPI_CSR_IRQ_FAM_LSB + 5)  # cp_error_raised_cleared
SPI_CSR_IRQ_FAM_IL = 1 << (_SPI_CSR_IRQ_FAM_LSB + 6)  # cp_intr_error_latch
SPI_CSR_IRQ_FAM_UF = 1 << (_SPI_CSR_IRQ_FAM_LSB + 7)  # cp_underflow_cell
SPI_CSR_IRQ_FAM_OF = 1 << (_SPI_CSR_IRQ_FAM_LSB + 8)  # cp_overflow_cell
SPI_CSR_IRQ_FAM_ZS = 1 << (_SPI_CSR_IRQ_FAM_LSB + 9)  # cp_zero_strobe_cell
SPI_CSR_IRQ_FAM_CV = 1 << (_SPI_CSR_IRQ_FAM_LSB + 10)  # cp_csid_out_of_range
SPI_CSR_IRQ_FAM_TE = 1 << (_SPI_CSR_IRQ_FAM_LSB + 11)  # cp_txdata_empty_half
SPI_CSR_IRQ_FAM_EA = 1 << (_SPI_CSR_IRQ_FAM_LSB + 12)  # cp_event_aggregation
SPI_CSR_IRQ_FAM_IT = 1 << (_SPI_CSR_IRQ_FAM_LSB + 13)  # cp_intr_test
SPI_CSR_IRQ_FAM_CBZ = 1 << (_SPI_CSR_IRQ_FAM_LSB + 14)  # cp_cmdbusy_cell
# cp_spien0_cmd_write and cp_spien_hold_run.
SPI_CSR_IRQ_FAM_SZ = 1 << (_SPI_CSR_IRQ_FAM_LSB + 15)
# cp_sw_rst_domain and cp_sw_rst_hold.
SPI_CSR_IRQ_FAM_DOM = 1 << (_SPI_CSR_IRQ_FAM_LSB + 16)
# cp_ready_x_active and the CMDQD cell of cp_depth_counter.
SPI_CSR_IRQ_FAM_QF = 1 << (_SPI_CSR_IRQ_FAM_LSB + 17)
# The CMDQD cell of cp_depth_counter.
SPI_CSR_IRQ_FAM_QD = 1 << (_SPI_CSR_IRQ_FAM_LSB + 18)
_SPI_CSR_IRQ_FAM_ALL = ((1 << 19) - 1) << _SPI_CSR_IRQ_FAM_LSB


def set_spi_csr_irq_pass(value: int, log=None) -> bool:
    """Write ``u_sep_fcov.spi_csr_irq_pass``.

    Legal values: 0, SPI_CSR_IRQ_PASS_DROP, or SPI_CSR_IRQ_PASS_RELEASE ORed
    with one or more SPI_CSR_IRQ_FAM_* bits. The pass label of
    ``sep_spi_ot_host_csr_irq_rand_test`` (owner 410). The sampler holds every
    owner-410 cell of the SPI sampling blocks taken inside the window of that
    leaf as pending. A rise of bit 0 samples the pending cells of the families
    whose bits the same write sets and drops the others; a rise of bit 1 or a
    reset drops them; a window close keeps them. The leaf writes the release
    value after the last check of an instance has passed, with the families
    that the checks of that instance grade, holds it two clocks and writes 0,
    and writes SPI_CSR_IRQ_PASS_DROP on a FAIL or CTRL-MISSING line. Same rules
    as ``graded_owner``: a no-op that returns False on Verilator. On VCS a
    sampler without the variable is a testbench error.
    """
    fam = value & _SPI_CSR_IRQ_FAM_ALL
    rest = value & ~_SPI_CSR_IRQ_FAM_ALL
    legal = (value in (0, SPI_CSR_IRQ_PASS_DROP)) or (rest == SPI_CSR_IRQ_PASS_RELEASE and fam != 0)
    if not legal:
        raise ValueError(
            f"spi_csr_irq_pass value 0x{value:x} is not 0, the drop bit, or the "
            f"release bit with at least one family bit"
        )
    return _set_bound("spi_csr_irq_pass", value, "FCOV-SPI-CSR-IRQ-PASS", log)


def set_spi_csr_irq_graded_read(on: bool) -> bool:
    """Write ``u_sep_fcov.spi_csr_irq_rd`` (1 for one graded read, else 0).

    The graded-read mark of ``sep_spi_ot_host_csr_irq_rand_test`` (owner
    410). The leaf writes 1 immediately before a read whose value a check of
    the instance compares, and 0 after that read. The sampler holds a cell that
    a read keys (a source level at a STATUS read, an SPI_EVENT edge or an
    INTR_ENABLE x INTR_STATE cell at an INTR_STATE read, the masked kind, the
    UNDERFLOW, CSID and empty-half cells at an ERROR_STATUS read, the SW_RST
    hold at a CONTROL read) only at a read with the mark. A marked STATUS read
    also holds its READY, ACTIVE and CMDQD class, which a later marked STATUS
    read replaces, for the SPI_CSR_IRQ_FAM_QF and SPI_CSR_IRQ_FAM_QD
    families. The write is not
    logged, because the leaf writes it around many reads. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a
    sampler without the variable is a testbench error.
    """
    return _set_bound("spi_csr_irq_rd", int(bool(on)), "FCOV-SPI-CSR-IRQ-RD")


def set_spi_tx_wm_pass(wm: int, log=None) -> bool:
    """Write ``u_sep_fcov.spi_tx_wm_pass`` (the graded TX_WATERMARK, or 0).

    The pass label of ``sep_spi_host_rand_cg.cp_tx_wm`` (owner
    ``sep_spi_ot_host_csr_irq_rand_test``). The sampler holds the
    TX_WATERMARK of a CONTROL write inside the window of that owner; any other
    CONTROL write and a reset drop it. The leaf writes the watermark that
    CHK-WATERMARK graded after that check passed, holds it two clocks and
    writes 0. The rise samples the held value only when it equals ``wm``. Same
    rules as ``graded_owner``: a no-op that returns False on Verilator. On VCS
    a sampler without the variable is a testbench error.
    """
    if wm < 0 or wm >> 8:
        raise ValueError(f"spi_tx_wm_pass {wm} is not an 8-bit TX_WATERMARK")
    return _set_bound("spi_tx_wm_pass", wm, "FCOV-SPI-TX-WM-PASS", log)


# Bits of ``u_sep_fcov.spi_fifo_qd_rd``: the STATUS counters a check compares.
SPI_FIFO_QD_CMDQD = 0x1
SPI_FIFO_QD_TXQD = 0x2
SPI_FIFO_QD_RXQD = 0x4


def set_spi_fifo_qd_graded_read(counters: int) -> bool:
    """Write ``u_sep_fcov.spi_fifo_qd_rd`` (SPI_FIFO_QD_* bits, or 0).

    The graded-read mark of ``sep_spi_fifo_stall_watermark_rand_test``. The
    leaf writes the bits of the counters that a check of the leaf compares
    immediately before such a STATUS read and 0 after it. A marked read with
    ACTIVE = 1 inside the window of that owner holds the ACTIVE = 1 cell of
    ``cp_depth_counter`` of each marked counter until the next
    ``bump_spi_fifo_qd_pass``. The write is not logged, because the leaf
    writes it around many reads. Same rules as ``graded_owner``: a no-op that
    returns False on Verilator. On VCS a sampler without the variable is a
    testbench error.
    """
    if counters < 0 or counters >> 3:
        raise ValueError(f"spi_fifo_qd_rd 0x{counters:x} is not a set of SPI_FIFO_QD_* bits")
    return _set_bound("spi_fifo_qd_rd", counters, "FCOV-SPI-FIFO-QD-RD")


def bump_spi_fifo_qd_pass() -> bool:
    """Add 1 to ``u_sep_fcov.spi_fifo_qd_pass``.

    The pass strobe of ``sep_spi_fifo_stall_watermark_rand_test``: each change
    samples the ``cp_depth_counter`` cells that the marked STATUS reads hold
    (``set_spi_fifo_qd_graded_read``). Call only after every check of those
    reads passed. Not logged, because the leaf calls it once per graded read.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator.
    On VCS a sampler without the variable is a testbench error.
    """
    if _gate_handle() is None:
        return False
    fcov = cocotb.top.u_sep_fcov
    if not hasattr(fcov, "spi_fifo_qd_pass"):
        raise AttributeError("u_sep_fcov has no spi_fifo_qd_pass variable (cov/sv/sep_fcov.sv)")
    fcov.spi_fifo_qd_pass.value = (int(fcov.spi_fifo_qd_pass.value) + 1) & 0xFFFF_FFFF
    return True


# Bits of ``u_sep_fcov.hs_mask_pass``.
HS_MASK_PASS_MASK = 0x1  # cp_hs_mask, CHK-HS-MASKED / CHK-HS-STOP / CHK-HS-CLR
HS_MASK_PASS_INTR_CLEAR = 0x2  # cp_intr_clear, CHK-HS-CLR
# The other owned cells of the leaf, held at their DUT event in the run's window.
HS_MASK_PASS_RUN = 0x4


def set_hs_mask_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.hs_mask_pass`` (the passed cells, or 0).

    The pass label of the ``sep_spi_dma_handshake_rand_test`` cells
    ``cp_hs_mask`` (bit 0), ``cp_intr_clear`` (bit 1) and its other cells
    (bit 2: ``cp_use_case_matrix``, ``cp_peripheral_stream``,
    ``cp_src_x_dst_endpoint``, the handshake bins of ``cp_go_lifecycle`` and
    ``cp_chunk_done_class``). The sampler holds each cell at its DUT event inside
    the window of that leaf, and samples a held cell only when its bit rises
    inside that window; a window close or a reset drops it. The leaf writes 0 at each
    handshake GO, and the bits after every check of the run passed, holds them
    two clocks and writes 0. Same rules as ``graded_owner``: a no-op that returns
    False on Verilator. On VCS a sampler without the variable is a testbench
    error.
    """
    if bits < 0 or bits >> 3:
        raise ValueError(f"hs_mask_pass 0x{bits:x} is out of range")
    return _set_bound("hs_mask_pass", bits, "FCOV-HS-MASK-PASS", log)


def set_slot_lock_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.slot_lock_pass`` (1 after every check of one refused write passed).

    The pass label of ``sep_filter_match_cg.cp_locked_range_write`` (owner
    ``sep_fabric_slot_csr_strobe_rand_test``). The sampler holds the cell of a
    refused ``START_ADDR``, ``END_ADDR`` or unused-word write inside the window of
    that leaf and samples it only when this value rises; a window close and a reset drop
    it. The leaf writes 0 when it opens the window for one refused write, and 1
    after the SLVERR response, the read-back of the written lanes and the whole
    read of every register of the entry passed, holds it two clocks and writes
    0. Same rules as ``graded_owner``: a no-op that returns False on Verilator.
    On VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("slot_lock_pass", int(bool(passed)), "FCOV-SLOT-LOCK-PASS", log)


def set_dma_matrix_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.dma_matrix_pass`` (1 after every check of the run passed, else 0).

    The pass label of every cell of owner ``sep_dma_transfer_matrix_rand_test``
    (``sep_dma_transfer_cg``, ``sep_dma_xfer_rand_cg``, ``sep_dma_endpoint_cg``,
    ``sep_dma_completion_cg``, ``sep_dma_range_config_cg``, ``sep_dma_hash_cg``,
    and ``cp_len``, ``cp_hash_opcode``, ``cp_cfg_regwen``). The sampler holds
    each such cell inside the window of that leaf and samples the held cells
    only when this value rises; a reset drops them, a window close does not.
    The leaf writes 0 before its first window, and 1 after every check of the
    run passed, holds it two clocks and writes 0. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    return _set_bound("dma_matrix_pass", int(bool(passed)), "FCOV-DMA-MATRIX-PASS", log)


def set_dma_zero_pass(passed: bool, log=None) -> bool:
    """Write ``u_sep_fcov.dma_zero_pass`` (1 after every check of one fill passed, else 0).

    The pass label of the ``sep_dma_zero_fill_rand_test`` cells of
    ``sep_dma_zero_cg``: ``cp_dst_mode``, ``cp_width``, ``x_mode_width``,
    ``cp_outcome``, ``cp_last_beat``, ``cp_last_beat_width``,
    ``x_last_beat_width`` and ``cp_src_validated``. An initial GO inside the
    window of that leaf starts a fill and drops the cells held since the last
    release; the sampler holds the GO cell and the end cells of that zero fill
    and samples them once when this value rises, also after the window closed.
    A reset drops them; a GO outside the window does not. The leaf writes 1
    after every check of that fill passed, holds it two clocks and writes 0.
    Same rules as ``graded_owner``: a no-op that returns False on Verilator. On
    VCS a sampler without the variable is a testbench error.
    """
    return _set_bound("dma_zero_pass", int(bool(passed)), "FCOV-DMA-ZERO-PASS", log)


# Bits of ``u_sep_fcov.timer_contract_pass`` (owner sep_timer_clock_contract_test).
TIMER_CONTRACT_PASS_RELEASE = 1 << 0  # rise samples every held cell of the owner
TIMER_CONTRACT_PASS_DROP = 1 << 1  # rise drops every held cell (the leaf failed)
TIMER_CONTRACT_PASS_ORDER_RUN = 1 << 2  # high while a graded CHK-WDT-ORDER run is in progress
TIMER_CONTRACT_PASS_MASK = (
    TIMER_CONTRACT_PASS_RELEASE | TIMER_CONTRACT_PASS_DROP | TIMER_CONTRACT_PASS_ORDER_RUN
)


def set_timer_contract_pass(bits: int, log=None) -> bool:
    """Write ``u_sep_fcov.timer_contract_pass`` (a mask of ``TIMER_CONTRACT_*``, or 0).

    The whole-leaf pass label of ``sep_timer_clock_contract_test``. The sampler
    holds every legal cell of that owner at its event and samples the held
    cells only when ``TIMER_CONTRACT_PASS_RELEASE`` rises; the holds survive the
    resets and window closes of the leaf. A rise of ``TIMER_CONTRACT_PASS_DROP`` and
    the window of another owner drop them. ``TIMER_CONTRACT_PASS_ORDER_RUN`` is high
    only while a graded watchdog run is in progress; the bark-line cells of
    ``cp_thold_order`` fill only then. The leaf writes the release bit once,
    after every check of the leaf passed, holds it two clocks and writes 0, and
    writes the drop bit when it fails. Illegal bins sample at once. Same rules
    as ``graded_owner``: a no-op that returns False on Verilator. On VCS a
    sampler without the variable is a testbench error.
    """
    if bits < 0 or bits & ~TIMER_CONTRACT_PASS_MASK:
        raise ValueError(
            f"timer_contract_pass bits {bits:#x} are not inside {TIMER_CONTRACT_PASS_MASK:#x}"
        )
    return _set_bound("timer_contract_pass", bits, "FCOV-TIMER-CONTRACT-PASS", log)


# Bits of ``u_sep_fcov.dma_basic_pass``: bit c releases cell c of
# ``sep_dma_config_fault_cg.cp_error_class_exclusive`` (the order of ``ec_cls``
# in cov/sv/sep_fcov.sv).
DMA_BASIC_PASS_SIZE = 0  # size_width3, CHK-ERR-SIZE
DMA_BASIC_PASS_SRC = 1  # src_addr_misaligned, CHK-ERR-ADDR
DMA_BASIC_PASS_DST = 2  # dst_addr_misaligned, CHK-ERR-ADDR
DMA_BASIC_PASS_RANGE_VALID = 3  # range_valid, CHK-RANGE-REGWEN
DMA_BASIC_PASS_BASE_LIMIT = 4  # base_limit, CHK-RANGE-REGWEN
DMA_BASIC_PASS_ASID = 5  # asid, CHK-ERR-ASID
DMA_BASIC_PASS_BITS = 6


def set_dma_basic_pass(mask: int, log=None) -> bool:
    """Write ``u_sep_fcov.dma_basic_pass`` (one bit per released cell, or 0).

    The pass label of the ``sep_dma_basic_test`` cells of
    ``cp_error_class_exclusive``. The sampler holds a cell at the ERROR_CODE
    read of its error leg inside the window of that leaf, and samples a held
    cell only when its bit (``DMA_BASIC_PASS_*``) rises inside that window; a
    reset and a clock without that window drop the held cells. The leaf writes
    0 when it opens the window and, after it has parsed the firmware console,
    the bits of the checks whose PASS line it found; it holds them two clocks,
    writes 0 and then closes the window. Same rules as ``graded_owner``: a
    no-op that returns False on Verilator. On VCS a sampler without the
    variable is a testbench error.
    """
    if mask < 0 or mask >> DMA_BASIC_PASS_BITS:
        raise ValueError(f"dma_basic_pass 0x{mask:x} is out of range")
    return _set_bound("dma_basic_pass", mask, "FCOV-DMA-BASIC-PASS", log)


# Bits of ``u_sep_fcov.dma_zero_tcm_pass``: bit k releases the held
# ``sep_dma_zero_cg.cp_tcm_outcome`` cell of value k (cov/sv/sep_fcov.sv).
DMA_ZERO_TCM_PASS_CELLS = (
    "dccm_done",
    "iccm_done",
    "iccm_w2_bus_error",
    "iccm_size_4n2_bus_error",
    "dccm_size_4n2_bus_error",
    "dccm_w2_bus_error",
)
DMA_ZERO_TCM_PASS_ALL = (1 << len(DMA_ZERO_TCM_PASS_CELLS)) - 1


def set_dma_zero_tcm_pass(mask: int, log=None) -> bool:
    """Write ``u_sep_fcov.dma_zero_tcm_pass`` (one bit per released cell, or 0).

    The pass label of the ``sep_dma_zero_test`` cells of
    ``sep_dma_zero_cg.cp_tcm_outcome``. The sampler holds each cell at the DONE
    or ERROR rise of a TCM zero fill inside the window of that leaf, and samples
    a held cell only when its bit (``DMA_ZERO_TCM_PASS_CELLS`` index) rises, also
    after the window closed; a reset and the next window open drop the held
    cells. The leaf writes 0 before the boot, and the bits after the firmware
    completed with PASS and every console check passed, holds them two clocks
    and writes 0. Same rules as ``graded_owner``: a no-op that returns False on
    Verilator. On VCS a sampler without the variable is a testbench error.
    """
    if mask < 0 or mask & ~DMA_ZERO_TCM_PASS_ALL:
        raise ValueError(
            f"dma_zero_tcm_pass 0x{mask:x} sets a bit outside 0x{DMA_ZERO_TCM_PASS_ALL:x}"
        )
    return _set_bound("dma_zero_tcm_pass", mask, "FCOV-DMA-ZERO-TCM-PASS", log)


# ``sep_open_value_leg_cg.cp_leg`` bin of code index + 1 (cov/sv/sep_fcov.sv,
# ``ov_leg_owner`` names the owner of each code).
OPEN_VALUE_LEGS = (
    "dma_align_mismatch",
    "dma_clr_outside_range",
    "dma_clr_bus0",
    "dma_alert_pair_force",
    "smc_aperture_change_quiet",
    "smu_moved_irregular",
    "row_attr_drawn_read",
    "row_attr_pool_cell",
    "row_narrow_unbacked",
    "row_attr_drawn_write",
    "row_attr_spi_dma_cell",
    "slot_csr_prot_drawn",
    "syscsr_prot_drawn",
    "sram_in_excl_write",
    "gw_level_to_edge",
    "gwclr_same_cycle",
    "nmi_during_handler",
    "priord_flip_pending",
    "sram_wstrb_sparse",
    "sram_wstrb_zero",
    "sram_macro_bit_flip",
    "spi_cmdinval_spien1",
    "wdt_pause_in_sleep_set",
    "csrng_bus_cmp_replay",
    "csrng_vctr_wrap",
    "esrc_ht_bypass_zero",
    "km_xfer_short_key",
    "km_bank_subword_byte",
    "km_bank_subword_half",
    "km_mbox_flush_race",
)


def set_open_value_leg_pass(leg: str | None, log=None) -> bool:
    """Write ``u_sep_fcov.open_value_leg_pass`` (the code of ``leg``, or 0 for None).

    The pass label of ``sep_open_value_leg_cg``. The leaf writes the code of a
    leg (its ``OPEN_VALUE_LEGS`` index + 1) after the CTRL reach line of that
    leg passed, holds it two clocks and writes 0. A rise from 0 samples the bin
    only when the last graded window opened in the run belongs to the owner of
    that leg. A leg whose CTRL line fails writes nothing. Same rules as
    ``graded_owner``: a no-op that returns False on Verilator. On VCS a sampler
    without the variable is a testbench error.
    """
    if leg is not None and leg not in OPEN_VALUE_LEGS:
        raise ValueError(f"{leg} is not in OPEN_VALUE_LEGS")
    value = 0 if leg is None else OPEN_VALUE_LEGS.index(leg) + 1
    return _set_bound("open_value_leg_pass", value, "FCOV-OPEN-VALUE-LEG-PASS", log)
