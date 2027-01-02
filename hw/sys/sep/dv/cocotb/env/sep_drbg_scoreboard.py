# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2024-2026 Tenstorrent USA, Inc.
"""Cocotb scoreboard for the SEP entropy datapath CHK1..CHK5 golden-vs-probe comparison.

The scoreboard drives deterministic per-lane noise into esrc_noise_ext_i and feeds the
same sequence into the decorrelator golden (sep_entropy_golden), so it is aligned by
construction; the golden decorrelator shifts a lane only on cycles esrc_ro_enable_o
enables it. Every later stage takes its golden input from the DUT output of the stage
before it, never from a model of an earlier stage:
  CHK2_sha       each DUT conditioned word (entropy_stream_data_o on
        entropy_stream_vld_o) against the SHA-256 (FIPS 180-4) of each 16 DUT
        whitener input words (esrc_whiten_data_o on esrc_whiten_push_o), the
        digest words H0..H7 in order (hw/ip/entropy_source/doc/architecture.adoc,
        SHA-256 Whitening). Compressor bypassed: the bypass packing of the
        CHK1-verified DUT decor samples.
  CHK2_compress  each FIFO_RDATA word against the DUT conditioned word of the
        same index: the stream carries each word as it is written into the FIFO
        (architecture.adoc, Output FIFO). With chk2_backdoor the actual is the
        stream tap itself, so the check is not run and an INFO line says so.
  CHK2 BIW-obs   (grade_biw_obs, callers that pop BIW_OBS_RDATA) the SHA-256 of
        16 DUT BIW words against the FIFO_RDATA words of that block.
  CHK3  the seed packed from the DUT conditioned words (entropy_stream_data_o on
        entropy_stream_vld_o, the words that seed the DRBG).
  CHK4  CTR_DRBG run from the DUT seed taken at the CSRNG seed handshake.
  CHK5  the DUT genbits words.

Each stage compares its Nth DUT item to the golden's Nth item, after a short CHK1 warmup
for the decorrelator SR-fill / enable-edge transient.

CHK1 records a pair on every cycle the DUT decor output changes and on every cycle the
golden sample divider fires, so a decor output that stops updating (or updates off
the sample cadence) is compared against the sample the golden takes on that cycle.
CHK-CHK1-RO-ENABLE (``grade_ro_enable``, called by ``bring_up_entropy``,
``drbg_bring_up`` and ``sep_crypto_edn_round_robin_grant_test`` once with the generators off, ENABLE = 0, and
once after they are on, ENABLE = 0xFFF, and by ``sep_trng_reset_recovery_test`` with the
generators off): the
``RING_OSC_ENABLE.ENABLE`` readback is the value written, and the per-lane
ring-oscillator enable at the generators (``esrc_ro_enable_o``) equals it, with no X/Z. ENABLE "Enables each
generator noise ring oscillator" (``hw/ip/entropy_source/regs/entropy_source.rdl``:563,565);
"the lane ring oscillator, enabled by RING_OSC_ENABLE[i]"
(``hw/ip/entropy_source/doc/assets/entropy-source-rosc-complex.svg``:6).

strict=False logs mismatches and dumps the first N pairs; strict=True makes report() raise.
"""

from __future__ import annotations

from collections import Counter, deque

import cocotb
from cocotb.triggers import NextTimeStep, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from models.entropy_conditioning_model import EntropySha256Model
from models.entropy_noise_model import EntropyNoiseModel
from sep_entropy_golden import SepEntropyGolden
from sep_spec_tables import CRYPTO_EDN_SINKS


def _safe_int(sig):
    """Read a cocotb signal as int; return None on X/Z."""
    try:
        return int(sig.value)
    except Exception:
        return None


def _fmt_word(val, hexw: int) -> str:
    """Hex word for the report log; X/Z stays visible instead of throwing."""
    return "X/Z" if val is None else f"{val:0{hexw}x}"


class _StreamResult:
    __slots__ = ("name", "width", "matches", "mismatches", "dut_items", "pairs", "first_mismatch")

    def __init__(self, name, width):
        self.name = name
        self.width = width
        self.matches = 0
        self.mismatches = 0
        self.dut_items = 0
        self.pairs = []  # first N (idx, expected, actual, ok)
        self.first_mismatch = None  # (idx, expected, actual)


class SepDrbgScoreboard:
    """Chained CHK1..CHK5 comparator driven off a co-driven golden."""

    CAPTURE_N = 64  # (exp, act) pairs retained per stream for the log

    # per-stream: (golden expected-queue attr, probe width bits). Crypto-EDN
    # sinks have no chain queue here (None): routing compares each post-adapter
    # beat to the AXIS1 word the adapter granted that cycle. CHK5_km keeps its
    # own golden queue for the controlled-firmware case.
    _STREAMS = {
        "CHK1_decor": ("expected_decor_bytes", 96),
        "CHK2_sha": ("expected_compress_words", 32),
        "CHK2_compress": ("expected_compress_words", 32),
        "CHK3_seed": ("expected_seed", 384),
        "CHK4_genbits": ("expected_genbits", 128),
        "CHK5_km": ("expected_km_words", 32),
        "CHK5_aes": (None, 32),
        "CHK5_kmac": (None, 32),
        "CHK5_otbn_rnd": (None, 32),
        "CHK5_otbn_urnd": (None, 32),
        "CHK5_pool": (None, 32),
    }

    # score-map name -> CHK5 stream key.
    _SINK_KEYS = {
        "km": "CHK5_km",
        "aes": "CHK5_aes",
        "kmac": "CHK5_kmac",
        "otbn_rnd": "CHK5_otbn_rnd",
        "otbn_urnd": "CHK5_otbn_urnd",
        "pool": "CHK5_pool",
    }
    # Packed-probe index from the DV-owned sink table. Consuming tests bind
    # each name with a single-client beat delta before any concurrent fork.
    _CRYPTO_SINK_IDX = {f"CHK5_{name}": i for i, name in enumerate(CRYPTO_EDN_SINKS)}
    # The crypto EDN adapter holds a 4-entry staging FIFO and a 1-entry FIFO per
    # client (hw/sys/sep/doc/assets/sep-trng-distribution.svg, the TRNG
    # distribution figure in hw/sys/sep/doc/trng.adoc), so at most this many
    # accepted AXIS1 words wait for a client.
    _AXIS1_STAGING_DEPTH = 4
    _AXIS1_CLIENT_DEPTH = 1
    AXIS1_RESIDUAL_MAX = _AXIS1_STAGING_DEPTH + _AXIS1_CLIENT_DEPTH * len(CRYPTO_EDN_SINKS)

    @staticmethod
    def _norm_mode(v, *, what):
        """Normalize a score mode: True->golden, False->disabled, or pass through
        one of golden/observe/disabled."""
        if v is True:
            return "golden"
        if v is False:
            return "disabled"
        if v in ("golden", "observe", "disabled", "membership"):
            return v
        raise ValueError(f"unsupported {what} mode: {v!r}")

    def __init__(
        self,
        dut,
        logger,
        *,
        strict=False,
        noise_mode="unbiased",
        noise_seed_base=0x1234_5678,
        golden_kwargs=None,
        warmup=4,
        chk2_backdoor=False,
        score_km=True,
        score_sinks=None,
    ):
        self.dut = dut
        self.log = logger
        self.strict = strict
        # CHK5 is per-sink. Each entropy sink scores in one of:
        #   golden     -- bit-exact. Crypto sinks compare each post-adapter beat
        #                 to the AXIS1 word granted that cycle (one or more live
        #                 clients). KM compares against its controlled-firmware
        #                 queue.
        #   membership -- every delivered word is a CHK4 genbits word; order is
        #                 not scored (firmware-driven KM pull).
        #   observe    -- require real beats, no value compare (rom_main).
        #   disabled   -- the sink is not scored (idle in this test).
        #
        # The KM sink is configured via the score_km kwarg
        # (True->golden, False->disabled, or an explicit mode string). The crypto
        # sinks (aes/kmac/otbn_rnd/otbn_urnd) and the entropy-pool sink (pool,
        # EDN endpoint [2]) are configured via score_sinks; omitted sinks default
        # disabled. A score_sinks "km" entry, if given, overrides score_km.
        self.sink_mode = {name: "disabled" for name in self._SINK_KEYS}
        self.sink_mode["km"] = self._norm_mode(score_km, what="score_km")
        for name, mode in dict(score_sinks or {}).items():
            if name not in self._SINK_KEYS:
                raise ValueError(
                    f"unknown entropy sink: {name!r} (known: {sorted(self._SINK_KEYS)})"
                )
            mode = self._norm_mode(mode, what=f"score_sinks[{name}]")
            self.sink_mode[name] = mode
        # Crypto-sink "golden" = bit-exact ROUTING: each post-adapter beat equals
        # the AXIS1 word the adapter granted that cycle. One monitor owns axis1_q
        # so N live golden sinks cannot steal words from each other. A same-cycle
        # dual grant is a fail (prim_arbiter_ppc is one-hot). Single-sink golden
        # is the N=1 case of the same rule.
        # No TT text states which 32-bit slice of a genbits block the KM stream
        # carries first (vendored edn/README.md: "move the first 32 bits from the
        # returned genbits bus"), so a golden KM sink is graded by membership and
        # report() logs the observed order (INFO-KM-BEAT-ORDER).
        if self.sink_mode["km"] == "golden":
            self.sink_mode["km"] = "membership"
        # Aliases read by callers and report().
        self.km_score_mode = self.sink_mode["km"]
        self.score_km = self.km_score_mode == "golden"
        # CHK2_compress source: the AXI frontdoor FIFO_RDATA drain (fed via
        # check_fifo_frontdoor). chk2_backdoor=True marks a caller that reads the
        # entropy_stream_data_o tap instead, the net CHK2_sha already grades, so
        # CHK2_compress is not run.
        self.chk2_backdoor = chk2_backdoor
        # Minimum matches per enabled stream; a strict run fails a checkpoint below it,
        # because a stream that never fired is a hole, not a pass. See set_min_matches().
        self._min_matches = {
            "CHK1_decor": 8,
            "CHK2_sha": 4,
            "CHK2_compress": 4,
            "CHK3_seed": 1,
            "CHK4_genbits": 1,
            "CHK5_km": 1,
            "CHK5_aes": 1,
            "CHK5_kmac": 1,
            "CHK5_otbn_rnd": 1,
            "CHK5_otbn_urnd": 1,
            "CHK5_pool": 1,
        }
        # Per-stream warmup: only CHK1 needs it (the decorrelator SR seed lands
        # mid-stream). CHK2..CHK5 take their input from the TRNG reset on, so they
        # match from item 0.
        self._warmup = {k: 0 for k in self._STREAMS}
        self._warmup["CHK1_decor"] = warmup

        # One noise source feeds both the DUT drive and the golden chain.
        self.noise_gen = EntropyNoiseModel()
        self.noise_gen.configure(noise_mode, seed_base=noise_seed_base)
        self._gk = dict(golden_kwargs or {})
        # Scoreboard-only knob: consumed here, never forwarded to SepEntropyGolden.
        _legal = self._gk.pop("legal_gen_lengths", None)
        self.legal_gen_lengths = None if _legal is None else {int(v) for v in _legal}
        # Golden instances:
        #   golden   -- the feedback SR, fed noise + seeded from live ff_stage (CHK1).
        #   chain    -- seed packer and CTR_DRBG, fed each DUT conditioned word
        #               (CHK3) and run from each DUT seed at the CSRNG handshake (CHK4).
        #   compress -- compressor bypassed only: the bypass packing of each
        #               CHK1-verified decor sample (CHK2_sha).
        #   _sha_in  -- whitening: SHA-256 of each 16 DUT whitener input words;
        #               _sha_exp holds the digest words (CHK2_sha).
        self.golden = SepEntropyGolden(**self._gk)
        self.chain = SepEntropyGolden(**self._gk)
        self.compress = SepEntropyGolden(**self._gk)
        self._sha_in = EntropySha256Model(self.SHA_BLOCK_WORDS)
        self._sha_exp = deque()
        self._sha_in_words = 0
        self._chk2_sha_pending = deque()
        self._compressor_bypass = bool(self._gk.get("compressor_bypass"))
        if not self._compressor_bypass and not self._gk.get("sha_whitening", True):
            raise ValueError(
                "sha_whitening=False needs compressor_bypass=True: CHK2_sha grades the "
                "conditioned words against the SHA-256 of the whitener input"
            )
        self._chain_live = False
        self._cond_words = 0
        self._dut_seeds = 0

        # CHK4 protocol-check state (genbits FIPS flag + Generate segmentation).
        # glen is the length the SEQUENCE commands; it is not a global invariant,
        # because the other EDN endpoints raise their own requests with their own
        # lengths. Callers that know the full set pin it via
        # golden_kwargs["legal_gen_lengths"]; otherwise the set is the sequence's
        # own glen (see report()).
        self.glen = int(self._gk.get("glen", 32))
        # Default the legal set to the sequence's own commanded glen, so the
        # segmentation check in report() is always an exact membership test.
        if self.legal_gen_lengths is None:
            self.legal_gen_lengths = {self.glen}
        self._fips_violations = 0
        # Post-adapter EDN FIPS (tb_top pool_edn_fips_o / crypto_edn_fips_o).
        # Distinct from CHK4 genbits_fips_o: these prove the axis-edn adapter
        # forwarded tuser onto the native EDN beat the sink actually took.
        self._pool_fips_ok = 0
        self._pool_fips_bad = 0
        self._crypto_fips_ok = 0
        self._crypto_fips_bad = 0
        self._genbits_in_gen = 0
        self._gen_lengths = Counter()  # observed blocks-per-Generate histogram

        # CHK5 per-sink ROUTING (golden crypto sink) + genbits-chain membership state.
        # axis1_q: live ordered crypto-leg AXIS1 words (popped once per granted
        # post-adapter beat). _axis1_words/_km_words: every tapped word, for
        # the report-time membership tally against the verified-genbits multiset.
        # _genbits_words: Counter of the 32-bit slices of every CHK4-verified genbits
        # block (the golden pool both sinks must draw from).
        self._axis1_needed = any(
            self.sink_mode[n] == "golden" for n in ("aes", "kmac", "otbn_rnd", "otbn_urnd")
        )
        # Pool is the sole client of mux-leg [2], so golden routing is AXIS2==pool
        # native beats in order (the AXIS1/AES analog).
        self._axis2_needed = self.sink_mode["pool"] == "golden"
        self.axis1_q = deque()
        self._axis1_words = []
        self._axis1_task = None
        self.axis2_q = deque()
        self._axis2_words = []
        self._km_words = []
        self._pool_words = []
        # Per-crypto-sink beat stash: every post-adapter EDN word + sim-time, used
        # by sink_beats() / sink_beat_times() and by membership tally in report().
        self._sink_words = {n: [] for n in ("aes", "kmac", "otbn_rnd", "otbn_urnd")}
        self._genbits_words = Counter()
        # Every CHK4-verified 128-bit genbits block, for INFO-KM-BEAT-ORDER.
        self._genbits_blocks = set()
        self._axis1_member_hits = 0
        self._axis1_member_misses = 0
        self._axis2_member_hits = 0
        self._axis2_member_misses = 0
        # Granted/accepted beat whose packed data probe is X/Z. That is a
        # malformed routed beat, not "didn't happen" -- report() fails on it.
        self._xz_routed_beats = 0
        # Scored beat (CHK2/CHK3/CHK4) whose data is X/Z, per checker. Same rule:
        # an unresolvable value on a valid beat is a failure, not a skipped beat.
        self._xz_scored_beats: dict[str, int] = {}
        # Adapter-protocol violation on the crypto-EDN leg: a same-cycle dual
        # grant, or an ack with an empty AXIS1 queue. The offending client may be
        # one this test does not score, so the per-sink results cannot carry it --
        # report() fails on this counter instead.
        self._routing_protocol_fails = 0
        # Contention evidence: the sim-time (ns) of every post-adapter crypto-EDN beat
        # per sink, index-aligned with _sink_words. Two sinks whose beat time-spans
        # OVERLAP were being granted EDN words during an overlapping window -- i.e. the
        # round-robin arbiter (u_axis_edn_crypto_s3c_scan) served two live clients
        # (real contention), not one sink drained fully before the other. Exposed via
        # sink_beat_times(). Same-cycle request overlap does not occur with this
        # stimulus (brief req pulses separated by long AXI config), so contention is
        # measured on beat windows.
        self._sink_beat_times = {n: [] for n in ("aes", "kmac", "otbn_rnd", "otbn_urnd")}

        self.results = {k: _StreamResult(k, w) for k, (_, w) in self._STREAMS.items()}
        self._skip = dict(self._warmup)
        # Whitener framing from the TRNG reset (see _frame_biw), and every
        # CHK2_compress item as (index, expected, actual) for grade_biw_obs().
        self._biw_accepts = []
        self._biw_stream_words = 0
        self._biw_frame_errors = 0
        self._biw_frame_xz = 0
        self._chk2_items = []
        self._biw_obs_fail = False
        self.biw_result = None
        # Per-stream count of graded items (see set_graded_items()); none by default.
        self._graded_items = {}
        # Items past that count: (index, expected, actual), logged, never graded.
        self.observed = {k: [] for k in self._STREAMS}
        self._tasks = []
        self._noise_run = False
        self._noise_task = None
        self._noise_before_write = False
        # Live runtime flag (not a one-shot fork decision). CHK5 sink / AXIS1
        # monitors are forked from start() but skip every cycle until
        # enable_chk5() — typically after the ESRC seed, before EDN enable —
        # so wait_seed_ready is not paying for packed-probe reads.
        self.chk5_enable = False

    # ------------------------------------------------------------------ drive
    async def stop(self) -> None:
        """End every task ``start`` forked (noise driver and monitors).

        Cancelling a task that waits on ``NextTimeStep`` leaves the simulator
        callback registered on Verilator, and the simulator later calls the
        freed callback data. From a clock edge to its write of
        ``esrc_noise_ext_i`` in the next time step, the noise driver can wait on
        ``NextTimeStep``, so ``stop`` clears the run flag and awaits the loop,
        which returns after that write; ``stop`` then returns in a writable
        phase. Between that write and the next clock edge the noise driver waits
        on ``RisingEdge`` and is cancelled at once, like the monitors, so
        ``stop`` returns while ``clk_i`` is halted. A second call does nothing.

        A leaf calls this before a TRNG reset that ends the bring-up the tasks
        observe; a later ``start`` forks a fresh set. Results stay readable.
        """
        self._noise_run = False
        noise, self._noise_task = self._noise_task, None
        if noise is not None:
            if self._noise_before_write:
                await noise
            else:
                (getattr(noise, "cancel", None) or noise.kill)()
        for task in self._tasks:
            stop = getattr(task, "cancel", None) or task.kill
            stop()
        self._tasks = []

    def start(self):
        """Fork the noise driver + per-stream monitors (after reset released)."""
        d = self.dut
        self._noise_run = True
        self._noise_before_write = True
        self._noise_task = cocotb.start_soon(self._drive_noise())  # CHK1 runs inline here
        # CHK2_compress = AXI frontdoor FIFO_RDATA drain (check_fifo_frontdoor).
        # With chk2_backdoor it is not run (see report()).
        self._tasks = [
            # CHK3: capture the seed on the REAL CSRNG seed handshake
            # (seed_valid && es_ack), not merely seed_valid -- the value the CSRNG
            # actually accepted.
            # MODELLING DEPENDENCY: the instantiate/reseed BOUNDARY of the CHK4
            # golden is the same handshake, taken from the DUT (seed_accepted). A
            # DUT that accepts a seed but does not apply it, or applies one it did
            # not accept, still mismatches on the next genbits block; what CHK4
            # cannot see is the handshake itself landing at the wrong time.
            cocotb.start_soon(
                self._mon_handshake_rise(
                    "CHK3_seed",
                    d.drbg_seed_valid_o,
                    d.drbg_es_ack_o,
                    d.drbg_es_bits_o,
                    mask=(1 << 384) - 1,
                    on_rise=self._seed_accepted,
                )
            ),
            # CHK4: golden genbits compare + protocol (FIPS flag, gen_last/glen).
            cocotb.start_soon(self._mon_genbits()),
            # CHK3 input: the DUT conditioned words into the seed packer golden.
            cocotb.start_soon(self._mon_conditioned_words()),
            # CHK5: EDN->sink beats, per sink. CHK5_km is the Key Manager AXIS
            # endpoint (entropy_muxed_req[0]). The SEP EDN also drives
            # entropy_muxed_req[1] -> drbg_axis_edn_adapter -> native crypto EDN
            # clients crypto_edn[0]=AES, [1]=KMAC, [2]=OTBN-RND, [3]=OTBN-URND -- the
            # per-sink endpoints the multi-sink CHK5 covers, monitored off the packed
            # crypto_edn_*_o probe vectors (edn_req[i] && edn_ack[i] beat). Each sink
            # is forked only when its score mode is not 'disabled'; a sink that is
            # idle in a given test is simply left disabled (KM-only smoke runs only
            # CHK5_km, the OTBN KAT adds otbn_rnd/otbn_urnd, etc.).
        ]
        # AXIS1 golden tap (crypto-leg pre-adapter word stream): needed for any
        # golden crypto sink's per-sink routing compare + the genbits-chain membership.
        self._axis1_task = None
        if self._axis1_needed:
            self._axis1_task = cocotb.start_soon(self._mon_axis1_tap())
            self._tasks.append(self._axis1_task)
        if self._axis2_needed:
            self._tasks.append(cocotb.start_soon(self._mon_axis2_tap()))
        # KM sink: AXIS endpoint, tvalid&&tready handshake.
        if self.km_score_mode == "observe":
            # CHK5_km alive mode: positive proof that KM consumed real post-mux
            # EDN words, without pretending rom_main's pull order is bit-exact
            # golden-predictable.
            self._tasks.append(
                cocotb.start_soon(
                    self._mon_handshake_observed(
                        "CHK5_km",
                        d.km_entropy_tvalid_o,
                        d.km_entropy_tready_o,
                        d.km_entropy_tdata_o,
                        mask=0xFFFFFFFF,
                    )
                )
            )
        elif self.km_score_mode == "membership":
            # CHK5_km membership: rom_main's pull ORDER is firmware-driven (not
            # golden-predictable), but every word the KM consumes must still be a
            # genuine CHK4 genbits-golden word. Stash the words; the report() tally
            # checks membership in the verified-genbits multiset (stronger than observe).
            self._tasks.append(cocotb.start_soon(self._mon_km_membership()))
        # Crypto sinks: native EDN req/ack beat off the packed probe vectors.
        # Golden sinks share one routing monitor so N live clients pop AXIS1
        # in grant order instead of racing on axis1_q.
        golden_sinks = []
        for key, idx in self._CRYPTO_SINK_IDX.items():
            name = key.split("_", 1)[1]  # CHK5_otbn_rnd -> otbn_rnd
            if self.sink_mode[name] == "observe":
                self._tasks.append(cocotb.start_soon(self._mon_edn_sink(key, idx, observe=True)))
            elif self.sink_mode[name] == "golden":
                golden_sinks.append((idx, key, name))
            elif self.sink_mode[name] == "membership":
                # Per-sink membership: stash each post-adapter beat; report()
                # checks every word is a genbits-golden word. Use when the
                # pull order is not grant-predictable (firmware-driven).
                self._tasks.append(cocotb.start_soon(self._mon_edn_sink_membership(idx, name)))
        if golden_sinks:
            self._tasks.append(cocotb.start_soon(self._mon_edn_sinks_routed(golden_sinks)))
        # Pool sink (EDN endpoint [2]): one native client behind u_axis_edn_pool_s3c_scan.
        if self.sink_mode["pool"] == "observe":
            self._tasks.append(
                cocotb.start_soon(
                    self._mon_handshake_observed(
                        "CHK5_pool",
                        d.pool_edn_req_o,
                        d.pool_edn_ack_o,
                        d.pool_edn_bus_o,
                        mask=0xFFFFFFFF,
                        fips_check=self._note_pool_fips,
                    )
                )
            )
        elif self.sink_mode["pool"] == "golden":
            self._tasks.append(cocotb.start_soon(self._mon_pool_edn_golden()))
        elif self.sink_mode["pool"] == "membership":
            self._tasks.append(cocotb.start_soon(self._mon_pool_edn_membership()))

    def enable_chk5(self) -> None:
        """Arm CHK5 monitors. Call after the seed, before EDN enable."""
        self.chk5_enable = True
        self.log.info("CHK5 armed (sink monitors live from this cycle)")

    async def _drive_noise(self):
        """Drive deterministic noise into the DUT and feed the golden chain the
        EXACT noise the decorrelator shifts, seeding the golden from the live RTL
        shift-register state so the two feedback SRs run in exact lockstep.

        The decorrelator is a FEEDBACK shift register (ff[0]=noise^ff[28]). The
        difference between two such SRs fed identical noise is a pure 29-bit
        rotation (the noise cancels), so it never decays: a wrong initial phase
        leaves a rotating difference that matches the sampled byte ff[28:21] only
        while it sits outside bits[28:21] and mismatches when it rotates in --
        an intermittent CHK1 mismatch if the golden is synced on decor alone.
        The full TRNG reset resets ff_stage through the entropy-source rst_ni.
        Detect the bring-up pulse from the explicit gated-reset probe. Ignore
        the initial asserted level at cold reset: first observe release, then
        the software-controlled TRNG reset assertion.

        So: drive noise from the start, wait for the TRNG reset, then seed from
        the pre-edge 12x29 ff_stage snapshot on the first valid decor sample
        whose bytes prove that snapshot's phase. From there the CHK1 golden
        free-runs on the read-back esrc_noise_o. The same TRNG reset restarts the
        seed and DRBG goldens, which take only DUT outputs."""
        d = self.dut
        d.esrc_noise_ext_i.value = 0
        state = "wait_release"
        prev_decor = None
        prev_probe = None
        while True:
            dut_decor = _safe_int(d.esrc_decor_bytes_o)
            # From the TRNG release on, an X/Z strobe would drop a sample unseen.
            if state in ("wait_fill", "locked"):
                decor_valid = self._hs(d.esrc_decor_valid_o, "esrc_decor_valid_o")
                whiten_push = _safe_int(d.esrc_whiten_push_o)
            else:
                decor_valid = _safe_int(d.esrc_decor_valid_o) or 0
                whiten_push = _safe_int(d.esrc_whiten_push_o) or 0
            gsr = self.golden.decor_sr_word()
            changed = dut_decor is not None and prev_decor is not None and dut_decor != prev_decor

            trng_rst_n = _safe_int(d.trng_gated_rst_n_probe_o)
            if state == "wait_release":
                if trng_rst_n == 1:
                    state = "wait_reset"
            elif state == "wait_reset":
                # The coordinated TRNG reset resets the complete entropy_source:
                # decorrelator SR, SHA, FIFO, and CSRs.
                # Restart the later-stage goldens with it.
                if trng_rst_n == 0:
                    state = "wait_deassert"
                    self.chain = SepEntropyGolden(**self._gk)
                    self.compress = SepEntropyGolden(**self._gk)
                    self._sha_in = EntropySha256Model(self.SHA_BLOCK_WORDS)
                    self._sha_exp = deque()
                    self._reset_results()
            elif state == "wait_deassert":
                if trng_rst_n == 1:
                    state = "wait_fill"
            elif state == "wait_fill":
                # entropy_byte_sample_o captures the pre-edge ff_stage. The
                # previous cycle's probe is that exact state; require its byte
                # projection to match before locking the free-running golden.
                if decor_valid and prev_probe is not None and dut_decor is not None:
                    self._seed_golden(prev_probe)
                    if self.golden.decor_sr_word() == dut_decor:
                        state = "locked"
                        self.log.info(
                            "CHK1 golden seeded from live ff_stage @ decor=%024x", dut_decor
                        )
            elif state == "locked" and changed:
                # SRs are in lockstep -> gsr (golden ff[28:21]) equals the DUT's
                # registered decor sample on every decor-change cycle.
                self._record_pair("CHK1_decor", gsr, dut_decor & ((1 << 96) - 1))

            # From the TRNG reset: with the compressor bypassed the CHK2 golden
            # takes the CHK1-verified sample on each esrc_stream_valid_gated_o
            # strobe and selects every (N+1)th of them; otherwise the whitener
            # framing is recorded for grade_biw_obs(). X/Z on the framing strobes
            # fails only a caller that grades BIW words.
            self._chain_live = state in ("wait_fill", "locked")
            if self._compressor_bypass and self._chain_live:
                feed = self._hs(d.esrc_stream_valid_gated_o, "esrc_stream_valid_gated_o")
                if feed and dut_decor is not None:
                    self.compress.feed_decor_sample(dut_decor)
            elif self._chain_live:
                self._frame_biw(_safe_int(d.esrc_stream_valid_gated_o), whiten_push)

            prev_decor = dut_decor
            prev_probe = _safe_int(d.esrc_decor_sr_o)
            shifted = _safe_int(d.esrc_noise_o) or 0
            en = _safe_int(d.esrc_ro_enable_o) or 0
            self.golden.feed_noise(shifted, enable_mask=en)
            # The golden divider samples the pre-shift SR (gsr), which is the value
            # the DUT presents on this cycle when its divider fires too. A cycle
            # where the golden samples and the DUT output did not change is
            # compared here (a change cycle was compared above).
            if state == "locked" and not changed and self.golden.sample_fired():
                self._record_pair(
                    "CHK1_decor",
                    gsr,
                    None if dut_decor is None else dut_decor & ((1 << 96) - 1),
                )
            await NextTimeStep()
            d.esrc_noise_ext_i.value = self.noise_gen.step_all()
            self._noise_before_write = False
            if not self._noise_run:
                return
            await RisingEdge(d.clk_i)
            self._noise_before_write = True
            await ReadOnly()

    def _seed_golden(self, sr_packed):
        """Re-create the CHK1 SR golden and seed it from the live RTL ff_stage
        snapshot. The seed lands on a DUT sample cycle, so a divider of one
        sample period (SAMPLE_CLK_DIV + 1) phase-aligns the model divider with
        the RTL downsampler."""
        self.golden = SepEntropyGolden(**self._gk)
        period = self._gk.get("sample_clk_div", 7) + 1
        self.golden.seed_decor_sr(sr_packed, clk_divider=period)

    def _reset_results(self):
        """Clear per-stream stats (called at the TRNG reset that begins the run)."""
        self.results = {k: _StreamResult(k, w) for k, (_, w) in self._STREAMS.items()}
        self._skip = dict(self._warmup)
        self.observed = {k: [] for k in self._STREAMS}
        self._biw_accepts = []
        self._biw_stream_words = 0
        self._biw_frame_errors = 0
        self._biw_frame_xz = 0
        self._chk2_items = []
        self._biw_obs_fail = False
        self.biw_result = None
        self._sha_in_words = 0
        self._chk2_sha_pending = deque()
        self._cond_words = 0
        self._dut_seeds = 0
        # Drop any pre-reset genbits/sink words so the CHK5 membership pool only
        # holds the real post-reset run (pre-reset genbits are X/garbage).
        self.axis1_q.clear()
        self._axis1_words.clear()
        self.axis2_q.clear()
        self._axis2_words.clear()
        self._km_words.clear()
        self._pool_words.clear()
        for words in self._sink_words.values():
            words.clear()
        for times in self._sink_beat_times.values():
            times.clear()
        self._genbits_words.clear()
        self._genbits_blocks.clear()
        self._axis1_member_hits = 0
        self._axis1_member_misses = 0
        self._axis2_member_hits = 0
        self._axis2_member_misses = 0
        self._xz_routed_beats = 0
        self._xz_scored_beats = {}
        self._routing_protocol_fails = 0
        # Pre-reset genbits are X/garbage, so any Generate they opened is not a
        # real unterminated command -- drop the segmentation state with them.
        self._genbits_in_gen = 0
        self._gen_lengths.clear()
        self._fips_violations = 0
        self._pool_fips_ok = 0
        self._pool_fips_bad = 0
        self._crypto_fips_ok = 0
        self._crypto_fips_bad = 0

    # --------------------------------------------------------------- recording
    def _expected_q(self, key):
        # CHK2_sha: the bypass packing (compressor bypassed) or the SHA-256 of the
        # DUT whitener input. CHK2_compress: the DUT conditioned words.
        # CHK3/CHK4: the chain.
        if key == "CHK2_sha":
            return (
                self.compress.expected_compress_words if self._compressor_bypass else self._sha_exp
            )
        return getattr(self.chain, self._STREAMS[key][0])

    def _seed_accepted(self, seed) -> None:
        """CHK4 input: run the DRBG golden from the seed the DUT presented at the
        CSRNG seed handshake (None when that seed was X/Z, already a failure)."""
        if seed is not None:
            self._dut_seeds += 1
        self.chain.seed_accepted(seed)

    async def _mon_conditioned_words(self):
        """From the TRNG reset on, in order: each DUT whitener input word
        (``esrc_whiten_data_o`` on ``esrc_whiten_push_o``) into the SHA-256 golden,
        and each DUT conditioned word (``entropy_stream_data_o`` on
        ``entropy_stream_vld_o``) into CHK2_sha and the seed packer golden (CHK3)."""
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            await ReadOnly()
            self._drain_chk2_sha()
            if not self._chain_live:
                continue
            if not self._compressor_bypass and self._hs(d.esrc_whiten_push_o, "esrc_whiten_push_o"):
                w = _safe_int(d.esrc_whiten_data_o)
                if w is None:
                    self._note_xz_scored("CHK2_sha")
                    w = 0
                self._sha_in_words += 1
                if self._sha_in.push_word(w):
                    self._sha_exp.extend(self._sha_in.get_digest_words())
            if not self._hs(d.esrc_compress_vld_o, "esrc_compress_vld_o"):
                continue
            v = _safe_int(d.esrc_compress_data_o)
            if v is None:
                self._note_xz_scored("CHK2_sha")
                self._note_xz_scored("CHK3_seed")
                continue
            self._chk2_sha_pending.append(v)
            self.chain.feed_conditioned_word(v)
            self._cond_words += 1

    def _drain_chk2_sha(self, *, final: bool = False) -> None:
        """Grade each pending conditioned word once its golden exists. A bypass
        word is pushed in the cycle its decor sample is taken, so the golden of
        that cycle may arrive one monitor step later; ``final`` grades what is
        left, a word with no golden as a mismatch."""
        q = self._expected_q("CHK2_sha")
        while self._chk2_sha_pending and (q or final):
            self._record("CHK2_sha", self._chk2_sha_pending.popleft())

    def _record_pair(self, key, expected, actual):
        """Record a directly-supplied (expected, actual) pair (used by inline CHK1,
        which holds both the golden value and the probe at the compare cycle)."""
        r = self.results[key]
        r.dut_items += 1
        if self._skip[key] > 0:
            self._skip[key] -= 1
            return
        # An absent side is never a match: an X/Z bus with a same-cycle dual grant
        # records (None, None), and a bare ``expected == actual`` would score that
        # as a compare with nothing compared -- satisfying a beat floor with no
        # evidence. A pair is a match only when both sides are present.
        ok = expected is not None and actual is not None and expected == actual
        if ok:
            r.matches += 1
        else:
            r.mismatches += 1
            if r.first_mismatch is None:
                r.first_mismatch = (r.dut_items - 1, expected, actual)
        if len(r.pairs) < self.CAPTURE_N:
            r.pairs.append((r.dut_items - 1, expected, actual, ok))

    def _record(self, key, actual):
        r = self.results[key]
        q = self._expected_q(key)
        r.dut_items += 1
        limit = self._graded_items.get(key)
        if limit is not None and r.dut_items > limit:
            exp = q.popleft() if q else None
            self.observed[key].append((r.dut_items - 1, exp, actual))
            return
        if not q:
            if key == "CHK2_compress":
                self._chk2_items.append((r.dut_items - 1, None, actual))
            if r.first_mismatch is None:
                r.first_mismatch = (r.dut_items - 1, None, actual)
            r.mismatches += 1
            return
        exp = q.popleft()
        if key == "CHK2_compress" and self._skip[key] == 0:
            self._chk2_items.append((r.dut_items - 1, exp, actual))
        if self._skip[key] > 0:  # warmup: drain but don't score
            self._skip[key] -= 1
            return
        ok = exp == actual
        if ok:
            r.matches += 1
        else:
            r.mismatches += 1
            if r.first_mismatch is None:
                r.first_mismatch = (r.dut_items - 1, exp, actual)
        if len(r.pairs) < self.CAPTURE_N:
            r.pairs.append((r.dut_items - 1, exp, actual, ok))

    def _record_observed(self, key, actual):
        """Record positive stream evidence without a bit-exact expected value."""
        r = self.results[key]
        r.dut_items += 1
        r.matches += 1
        if len(r.pairs) < self.CAPTURE_N:
            r.pairs.append((r.dut_items - 1, None, actual, True))

    def _note_xz_routed(self, where: str) -> None:
        """A completed handshake whose packed data is X/Z. Fail in report()."""
        self._xz_routed_beats += 1
        self.log.error(
            "CHK5 ROUTING FAIL: %s completed a beat with X/Z packed data "
            "(unobservable, not 'didn't happen')",
            where,
        )

    def _note_xz_handshake(self, where: str) -> None:
        """A VALID, READY, REQ or ACK bit read X/Z while scored. Fail in report()."""
        self._xz_routed_beats += 1
        self.log.error("CHK5 ROUTING FAIL: %s read X/Z (a beat may be lost unseen)", where)

    def _hs(self, sig, where: str) -> int:
        """A handshake bit; X/Z counts as 0 and is recorded as a failure."""
        v = _safe_int(sig)
        if v is None:
            self._note_xz_handshake(where)
            return 0
        return v

    def _note_xz_scored(self, key: str) -> None:
        """A valid beat on a scored stream whose data is X/Z. Fail in report()."""
        self._xz_scored_beats[key] = self._xz_scored_beats.get(key, 0) + 1
        self.log.error("%s FAIL: a valid beat carried X/Z data (unscorable)", key)

    # --------------------------------------------------------------- monitors
    async def _mon_level(self, key, vld, sig, *, mask):
        """One item per cycle the valid is high."""
        while True:
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
            if self._hs(vld, f"{key} valid"):
                v = _safe_int(sig)
                if v is None:
                    self._note_xz_scored(key)
                else:
                    self._record(key, v & mask)

    async def _mon_handshake(self, key, vld, rdy, sig, *, mask):
        """One item per tvalid && tready beat."""
        while True:
            await RisingEdge(self.dut.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            if self._hs(vld, f"{key} valid") & self._hs(rdy, f"{key} ready"):
                v = _safe_int(sig)
                if v is None:
                    self._note_xz_routed(key)
                    continue
                self._record(key, v & mask)

    async def _mon_handshake_observed(self, key, vld, rdy, sig, *, mask, fips_check=None):
        """One observed item per tvalid && tready beat, with no golden compare."""
        while True:
            await RisingEdge(self.dut.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            if self._hs(vld, f"{key} valid") & self._hs(rdy, f"{key} ready"):
                if fips_check is not None:
                    fips_check()
                v = _safe_int(sig)
                if v is None:
                    self._note_xz_routed(key)
                    continue
                if key == "CHK5_km":
                    self._km_words.append(v & 0xFFFFFFFF)
                self._record_observed(key, v & mask)

    def _note_pool_fips(self) -> None:
        """Sample pool_edn_fips_o on a completed pool EDN beat."""
        if (_safe_int(self.dut.pool_edn_fips_o) or 0) == 1:
            self._pool_fips_ok += 1
        else:
            self._pool_fips_bad += 1

    def _note_crypto_fips(self, idx: int) -> None:
        """Sample crypto_edn_fips_o[idx] on a completed crypto-EDN beat."""
        vec = _safe_int(self.dut.crypto_edn_fips_o) or 0
        if ((vec >> idx) & 1) == 1:
            self._crypto_fips_ok += 1
        else:
            self._crypto_fips_bad += 1

    async def _mon_edn_sink(self, key, idx, *, observe):
        """One item per native-EDN beat to crypto sink `idx` -- the cycle the client
        asserts edn_req and the adapter pulses edn_ack. Data = that sink's edn_bus
        word. Reads the packed crypto_edn_*_o probe vectors (bit/word `idx`)."""
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            req = (self._hs(d.crypto_edn_req_o, "crypto_edn_req_o") >> idx) & 1
            ack = (self._hs(d.crypto_edn_ack_o, "crypto_edn_ack_o") >> idx) & 1
            if req and ack:
                self._note_crypto_fips(idx)
                bus = _safe_int(d.crypto_edn_bus_o)
                if bus is None:
                    self._note_xz_routed(key)
                    continue
                v = (bus >> (32 * idx)) & 0xFFFFFFFF
                if observe:
                    self._record_observed(key, v)
                else:
                    self._record(key, v)

    async def _mon_axis1_tap(self):
        """Capture every accepted AXIS1 beat (crypto-leg pre-adapter word stream,
        entropy_muxed_req[1]). This is the authoritative ordered sequence the adapter
        hands to the crypto endpoints; with a single active crypto sink the sink's
        post-adapter beats equal it 1:1. Also stashed for the genbits-chain membership
        tally in report()."""
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            if self._hs(d.axis1_tvalid_o, "axis1_tvalid_o") & self._hs(
                d.axis1_tready_o, "axis1_tready_o"
            ):
                w = _safe_int(d.axis1_tdata_o)
                if w is None:
                    self._note_xz_routed("AXIS1")
                    continue
                w &= 0xFFFFFFFF
                self.axis1_q.append(w)
                self._axis1_words.append(w)

    async def _mon_axis2_tap(self):
        """Capture every accepted AXIS2 beat (entropy-pool pre-adapter word stream,
        entropy_muxed_req[2]). Sole client of u_axis_edn_pool_s3c_scan, so pool native beats
        equal this stream 1:1. Also stashed for the genbits-chain membership tally."""
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            if self._hs(d.axis2_tvalid_o, "axis2_tvalid_o") & self._hs(
                d.axis2_tready_o, "axis2_tready_o"
            ):
                w = _safe_int(d.axis2_tdata_o)
                if w is None:
                    self._note_xz_routed("AXIS2")
                    continue
                w &= 0xFFFFFFFF
                self.axis2_q.append(w)
                self._axis2_words.append(w)

    async def _mon_pool_edn_golden(self):
        """Bit-exact pool ROUTING: each post-adapter pool beat equals the next AXIS2
        word (in-order; the adapter has one client)."""
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            req = self._hs(d.pool_edn_req_o, "pool_edn_req_o")
            ack = self._hs(d.pool_edn_ack_o, "pool_edn_ack_o")
            if req and ack:
                self._note_pool_fips()
                bus = _safe_int(d.pool_edn_bus_o)
                if bus is None:
                    self._note_xz_routed("CHK5_pool")
                    exp = self.axis2_q.popleft() if self.axis2_q else None
                    self._record_pair("CHK5_pool", exp, None)
                    continue
                v = bus & 0xFFFFFFFF
                exp = self.axis2_q.popleft() if self.axis2_q else None
                self._record_pair("CHK5_pool", exp, v)

    async def _mon_pool_edn_membership(self):
        """Stash every pool native-EDN beat; report() checks genbits-golden membership."""
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            req = self._hs(d.pool_edn_req_o, "pool_edn_req_o")
            ack = self._hs(d.pool_edn_ack_o, "pool_edn_ack_o")
            if req and ack:
                self._note_pool_fips()
                bus = _safe_int(d.pool_edn_bus_o)
                if bus is None:
                    self._note_xz_routed("CHK5_pool membership")
                    continue
                self._pool_words.append(bus & 0xFFFFFFFF)

    def _stash_sink_beat(self, name, word):
        """Record one post-adapter beat for sink_beats() / sink_beat_times()."""
        self._sink_words[name].append(word)
        self._sink_beat_times[name].append(get_sim_time("ns"))

    async def _mon_edn_sinks_routed(self, sinks):
        """Bit-exact CHK5 ROUTING for one or more crypto sinks.

        Every adapter grant consumes the next AXIS1 word, including grants to
        clients this test does not score (OTBN wipe, parked-but-still-live
        endpoints). Scoring only the named golden sinks and leaving those
        other acks unpopped assigns the wrong AXIS1 word to AES/KMAC.

        A same-cycle dual grant is a routing fail: prim_arbiter_ppc grants
        one client per beat. An ack with an empty AXIS1 queue is a mismatch
        (the sink took a word the tap never saw).
        """
        golden_by_idx = {idx: (key, name) for idx, key, name in sinks}
        idx_name = {idx: key.split("_", 1)[1] for key, idx in self._CRYPTO_SINK_IDX.items()}
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            reqs = self._hs(d.crypto_edn_req_o, "crypto_edn_req_o")
            acks = self._hs(d.crypto_edn_ack_o, "crypto_edn_ack_o")
            granted = [idx for idx in range(4) if ((reqs >> idx) & 1) and ((acks >> idx) & 1)]
            if not granted:
                continue
            bus = _safe_int(d.crypto_edn_bus_o)
            if bus is None:
                names = [idx_name[idx] for idx in granted]
                self._note_xz_routed(f"crypto-EDN grant {names}")
                if len(granted) == 1:
                    exp = self.axis1_q.popleft() if self.axis1_q else None
                    idx = granted[0]
                    self._note_crypto_fips(idx)
                    if idx in golden_by_idx:
                        key, _name = golden_by_idx[idx]
                        self._record_pair(key, exp, None)
                else:
                    for idx in granted:
                        self._note_crypto_fips(idx)
                        if idx in golden_by_idx:
                            key, _name = golden_by_idx[idx]
                            self._record_pair(key, None, None)
                continue
            if len(granted) > 1:
                names = [idx_name[idx] for idx in granted]
                self._routing_protocol_fails += 1
                self.log.error(
                    "CHK5 ROUTING FAIL: same-cycle dual crypto-EDN grant %s "
                    "(adapter must grant one client per AXIS1 beat)",
                    names,
                )
                for idx in granted:
                    self._note_crypto_fips(idx)
                    v = (bus >> (32 * idx)) & 0xFFFFFFFF
                    if idx in golden_by_idx:
                        key, name = golden_by_idx[idx]
                        self._stash_sink_beat(name, v)
                        self._record_pair(key, None, v)
                continue
            idx = granted[0]
            self._note_crypto_fips(idx)
            v = (bus >> (32 * idx)) & 0xFFFFFFFF
            exp = self.axis1_q.popleft() if self.axis1_q else None
            if idx in golden_by_idx:
                key, name = golden_by_idx[idx]
                self._stash_sink_beat(name, v)
                self._record_pair(key, exp, v)
            elif exp is None:
                self._routing_protocol_fails += 1
                self.log.error(
                    "CHK5 ROUTING FAIL: %s acked with empty AXIS1 "
                    "(unscored client consumed a word the tap never saw)",
                    idx_name[idx],
                )

    def _obs_km_beat_order(self) -> None:
        """Log which slice order the KM stream used, per aligned 4-beat group."""
        lsw = msw = other = 0
        words = self._km_words
        for i in range(0, len(words) - len(words) % 4, 4):
            g = words[i : i + 4]
            as_lsw = sum(w << (32 * s) for s, w in enumerate(g))
            as_msw = sum(w << (32 * s) for s, w in enumerate(reversed(g)))
            if as_lsw in self._genbits_blocks:
                lsw += 1
            elif as_msw in self._genbits_blocks:
                msw += 1
            else:
                other += 1
        self.log.info(
            "INFO-KM-BEAT-ORDER lsw_first_groups=%d msw_first_groups=%d unaligned_groups=%d "
            "tail_words=%d (no TT text states the KM beat order of a "
            'genbits block; edn/README.md says only "the first 32 bits")',
            lsw,
            msw,
            other,
            len(words) % 4,
        )

    async def _mon_km_membership(self):
        """Stash every KM AXIS beat word; report() checks genbits-golden membership."""
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            if self._hs(d.km_entropy_tvalid_o, "km_entropy_tvalid_o") & self._hs(
                d.km_entropy_tready_o, "km_entropy_tready_o"
            ):
                w = _safe_int(d.km_entropy_tdata_o)
                if w is None:
                    self._note_xz_routed("CHK5_km membership")
                    continue
                self._km_words.append(w & 0xFFFFFFFF)

    async def _mon_edn_sink_membership(self, idx, name):
        """Stash every native-EDN beat word delivered to crypto sink `idx` (the cycle
        the client asserts edn_req and the adapter pulses edn_ack). report() checks
        each stashed word is a genbits-golden word. Use when the pull order is
        not grant-scored (firmware-driven)."""
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            if not self.chk5_enable:
                continue
            await ReadOnly()
            req = (self._hs(d.crypto_edn_req_o, "crypto_edn_req_o") >> idx) & 1
            ack = (self._hs(d.crypto_edn_ack_o, "crypto_edn_ack_o") >> idx) & 1
            if req and ack:
                self._note_crypto_fips(idx)
                bus = _safe_int(d.crypto_edn_bus_o)
                if bus is None:
                    self._note_xz_routed(f"CHK5_{name} membership")
                    continue
                self._stash_sink_beat(name, (bus >> (32 * idx)) & 0xFFFFFFFF)

    async def _mon_handshake_rise(self, key, a, b, sig, *, mask, on_rise=None):
        """One item per RISING edge of (a && b) -- a req/ack handshake completing.
        Used for CHK3: the seed is captured when seed_valid && es_ack (the CSRNG
        actually accepts the presented seed), not on every cycle both are high."""
        prev = 0
        while True:
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
            hs = self._hs(a, f"{key} valid") & self._hs(b, f"{key} ack")
            if hs and not prev:
                v = _safe_int(sig)
                if v is None:
                    self._note_xz_scored(key)
                else:
                    v &= mask
                    self._record(key, v)
                if on_rise is not None:
                    on_rise(v)
            prev = hs

    async def _mon_genbits(self):
        """CHK4: compare each genbits block to the golden AND check CSRNG protocol.

        The golden is pulled ONE BLOCK PER OBSERVED BEAT, and each Generate is
        closed on the RTL's own gen_last. Genbits are demand-driven: with all
        three DRBG EDN endpoints live (KM, crypto adapter, entropy pool) a single
        seed routinely serves several Generate commands, so the command
        boundaries -- and therefore where each trailing CTR_DRBG Update lands --
        are not predictable from the seed stream alone.

        MODELLING DEPENDENCY: the Update BOUNDARY is taken from
        the DUT (gen_last), so a DUT that segmented wrongly would be followed by
        the golden rather than caught by it. Every block VALUE is still predicted
        independently from the (key, V) chain, so a wrong block, a missing Update
        or an extra Update all still mismatch; what the value compare cannot see
        is gen_last itself landing on the wrong beat. report() checks each segment
        length against legal_gen_lengths (the sequence glen unless the caller pins
        the full set via golden_kwargs["legal_gen_lengths"]).

        Protocol: every emitted block must carry genbits_fips_o==1.
        """
        d = self.dut
        while True:
            await RisingEdge(d.clk_i)
            await ReadOnly()
            if not self._hs(d.drbg_genbits_vld_o, "drbg_genbits_vld_o"):
                continue
            v = _safe_int(d.drbg_genbits_data_o)
            if v is None:
                self._note_xz_scored("CHK4_genbits")
            else:
                # Predict this block before comparing it. Returns None only in the
                # pre-seed boot window, where _record() will flag the empty queue.
                self.chain.genbits_block()
                block = v & ((1 << 128) - 1)
                self._record("CHK4_genbits", block)
                # Pool the 4 32-bit slices of this CHK4-verified block: the golden
                # word multiset both sinks (KM + crypto AXIS1) must draw from.
                for s in range(4):
                    self._genbits_words[(block >> (32 * s)) & 0xFFFFFFFF] += 1
                self._genbits_blocks.add(block)
            if (_safe_int(d.drbg_genbits_fips_o) or 0) != 1:
                self._fips_violations += 1
            self._genbits_in_gen += 1
            if self._hs(d.drbg_gen_last_o, "drbg_gen_last_o"):
                # Trailing Update, then any reseed deferred across this command.
                self.chain.genbits_gen_last()
                self._gen_lengths[self._genbits_in_gen] += 1
                self._genbits_in_gen = 0

    # --------------------------------------------------------------- accessors
    def km_beats(self):
        """Live count of Key-Manager AXIS entropy beats tapped so far.

        The KM counterpart of sink_beats(), which covers only the crypto-EDN sinks.
        Callable mid-run to snapshot the KM leg before and after a window.
        """
        return len(self._km_words)

    def km_words(self):
        """The Key-Manager AXIS entropy words tapped so far, in beat order.

        Populated in every CHK5_km mode (golden, observe, membership), so a caller
        can compare a word the KM firmware later stored to KM SRAM against the
        word the DUT actually delivered on the AXIS endpoint. Returns a copy.
        """
        return list(self._km_words)

    def completed_generate_lengths(self):
        """Observed blocks-per-Generate histogram: {blocks_in_command: how_many_commands}.

        A command is counted only when the DUT asserts `gen_last`, and the key is the
        number of genbits beats COUNTED before that boundary -- not the commanded
        length. That is what lets a caller assert segmentation against its own stimulus
        instead of against the DUT's own `gen_last`, which would follow a wrongly
        segmenting DUT rather than catch it.

        Live: callable mid-run. Returns a copy, so a caller cannot perturb scoreboard
        state. Empty until the first command completes.
        """
        return Counter(self._gen_lengths)

    def open_generate_remaining(self):
        """Genbits beats seen so far in the Generate command still in flight (0 if none).

        Only useful for diagnostics: a run that ends with this non-zero and
        `completed_generate_lengths()` empty never saw `gen_last`, so its segmentation
        evidence does not exist rather than being weak.
        """
        return self._genbits_in_gen

    def sink_beats(self, name):
        """Public count of post-adapter crypto-EDN beats delivered to crypto sink
        `name` (aes/kmac/otbn_rnd/otbn_urnd) so far -- the membership-stash length.
        Live: callable mid-run to snapshot a sink's beat count before/after a window."""
        if name not in self._sink_words:
            raise ValueError(f"unknown crypto sink {name!r} (known: {sorted(self._sink_words)})")
        return len(self._sink_words[name])

    def sink_beat_times(self, name):
        """Sim-times (ns) of the post-adapter crypto-EDN beats delivered to crypto sink
        `name`, in delivery order (index-aligned with the membership word stash). Two
        sinks whose returned time-spans overlap were granted EDN words during an
        overlapping window -- positive arbiter-contention evidence (CHK-OVERLAP)."""
        if name not in self._sink_beat_times:
            raise ValueError(
                f"unknown crypto sink {name!r} (known: {sorted(self._sink_beat_times)})"
            )
        return list(self._sink_beat_times[name])

    # --------------------------------------------------------------- tuning
    def set_graded_items(self, **limits):
        """Grade only the first N items of a stream (e.g. set_graded_items(CHK3_seed=1)).

        A later item still counts in ``dut_items`` and is kept in ``observed`` with the
        golden it would have met, but is never a match or a mismatch. Use it where no
        specification states the golden of the later items."""
        self._graded_items.update(limits)

    def set_min_matches(self, **mins):
        """Raise/lower the per-stream minimum-evidence floor (e.g. a longer
        coverage test demands deeper streams: set_min_matches(CHK4_genbits=32))."""
        self._min_matches.update(mins)

    # ------------------------------------------------------------- frontdoor
    def check_fifo_frontdoor(self, words, *, log_batch=True):
        """Compare AXI-frontdoor-drained FIFO_RDATA words (in pop = push order) to
        the DUT conditioned word of the same index (CHK2_compress). Call for each batch from
        SepEsrcFifoDrainSeq. The FIFO retains every pushed word until read, and
        the DRBG taps the pre-FIFO stream, so draining does not disturb
        CHK3..CHK5."""
        for w in words:
            self._record("CHK2_compress", w & 0xFFFFFFFF)
        if log_batch:
            self.log.info("CHK2_compress frontdoor: drained %d FIFO_RDATA words", len(words))

    BIW_OBS_WORDS = 64
    SHA_BLOCK_WORDS = 16

    def _frame_biw(self, stream_valid: int, accept: int) -> None:
        """Record, for each post-boot BIW word (``entropy_stream_valid_gated``)
        from the TRNG reset, whether the SHA whitener took it.

        The whitener has no input FIFO: its ``sha_fifo_valid`` is the gated
        stream valid of the same cycle (``entropy_sha256_whitener.sv``, input
        phase), so an accept marks the stream word of that cycle. An accept with
        no stream word is a framing error."""
        if stream_valid is None or accept is None:
            self._biw_frame_xz += 1
            return
        if accept and not stream_valid:
            self._biw_frame_errors += 1
        if not stream_valid or self._biw_stream_words >= self.BIW_OBS_WORDS:
            return
        if accept:
            self._biw_accepts.append(self._biw_stream_words)
        self._biw_stream_words += 1

    def grade_biw_obs(self, words) -> None:
        """CHK2 BIW-obs: grade FIFO_RDATA words against SHA-256 digests of DUT BIW words.

        ``words`` are the first post-boot BIW words popped through
        ``BIW_OBS_RDATA``; word i is stream word i of the framing record. The
        accepted words form SHA blocks of 16 consecutive stream words
        (``hw/ip/entropy_source/doc/architecture.adoc``: 16 consecutive 32-bit
        words). For each complete block b inside the record, the expected value
        of FIFO_RDATA words 8b..8b+7 is the SHA-256 of its 16 DUT words. This
        check grades only those items and keeps its own result (``biw_result``);
        CHK2_sha and CHK2_compress grade every word. The FIFO words after the
        last block are counted in INFO-CHK2-PAST-BIW. A block whose words are not
        consecutive stream words grades its 8 items as mismatches. A mismatch, no
        graded block, a whitener accept with no stream word or an X/Z framing
        strobe fails the leaf."""
        words = [w & 0xFFFFFFFF for w in words]
        acc = self._biw_accepts
        n_blocks = len(acc) // self.SHA_BLOCK_WORDS
        expected = []
        for b in range(n_blocks):
            idx = acc[b * self.SHA_BLOCK_WORDS : (b + 1) * self.SHA_BLOCK_WORDS]
            consecutive = idx == list(range(idx[0], idx[0] + self.SHA_BLOCK_WORDS))
            if not consecutive or idx[-1] >= len(words):
                self.log.error(
                    "CHK2 BIW-obs block %d: stream words %s are not 16 consecutive "
                    "observed words (%d popped)",
                    b,
                    idx,
                    len(words),
                )
                expected.extend([None] * 8)
                continue
            sha = EntropySha256Model(self.SHA_BLOCK_WORDS)
            for i in idx:
                sha.push_word(words[i])
            expected.extend(sha.get_digest_words())
        r = _StreamResult("CHK2_biw_obs", 32)
        actual = {i: act for i, _exp, act in self._chk2_items}
        for i, exp in enumerate(expected):
            act = actual.get(i)
            r.dut_items += 1
            ok = exp is not None and act is not None and exp == act
            if ok:
                r.matches += 1
            else:
                r.mismatches += 1
                if r.first_mismatch is None:
                    r.first_mismatch = (i, exp, act)
            if len(r.pairs) < self.CAPTURE_N:
                r.pairs.append((i, exp, act, ok))
        self.biw_result = r
        if r.mismatches:
            self.log.error("CHK2 BIW-obs FAIL: mismatch=%d of %d", r.mismatches, r.dut_items)
            self._biw_obs_fail = True
        past = [act for i, act in sorted(actual.items()) if i >= len(expected)]
        self.log.info(
            "INFO-CHK2-PAST-BIW: %d FIFO_RDATA words after the last BIW-observed block "
            "(graded by CHK2_compress, not by CHK2 BIW-obs)",
            len(past),
        )
        if self._biw_frame_xz:
            self.log.error(
                "CHK2 BIW-obs framing: %d cycles with X/Z on esrc_stream_valid_gated_o "
                "or esrc_whiten_push_o",
                self._biw_frame_xz,
            )
            self._biw_obs_fail = True
        if self._biw_frame_errors:
            self.log.error(
                "CHK2 BIW-obs framing: %d whitener accepts with no stream word",
                self._biw_frame_errors,
            )
            self._biw_obs_fail = True
        if n_blocks == 0:
            self.log.error(
                "CHK2 BIW-obs golden: no complete SHA block among %d accepted words",
                len(acc),
            )
            self._biw_obs_fail = True
        self.log.info(
            "CHK2 BIW-obs golden: blocks=%d words=%d match=%d mismatch=%d "
            "(input: DUT BIW words from BIW_OBS_RDATA; stream words framed=%d accepted=%d)",
            n_blocks,
            len(expected),
            r.matches,
            r.mismatches,
            self._biw_stream_words,
            len(acc),
        )

    # ----------------------------------------------------------------- report
    async def grade_ro_enable(self, test, expect: int) -> None:
        """CHK-CHK1-RO-ENABLE: the ``RING_OSC_ENABLE.ENABLE`` readback is ``expect``, the
        value last written, and ``esrc_ro_enable_o`` equals it on the clock after the read
        completes. Raises on a FAIL."""
        from sep_reg_meta import ENTROPY_SOURCE, sym
        from seq_lib.sep_axi_access_seq import SepAxiAccessSeq

        from env.sep_axi_agent import SepAxiOp

        seq = SepAxiAccessSeq(
            "esrc_ring_osc_rd",
            op=SepAxiOp.READ,
            addr=sym("ENTROPY_SOURCE_RING_OSC_ENABLE_REG_ADDR"),
            length=4,
            size=2,
        )
        await test.start_seq(seq)
        mask = ENTROPY_SOURCE.fields("RING_OSC_ENABLE")["ENABLE"]["bm"]
        bp = ENTROPY_SOURCE.fields("RING_OSC_ENABLE")["ENABLE"]["bp"]
        field = (seq.rdata & mask) >> bp
        await RisingEdge(self.dut.clk_i)
        await ReadOnly()
        probe = _safe_int(self.dut.esrc_ro_enable_o)
        line = (
            f"seed={test.random_seed()} expect=0x{expect:03x} "
            f"esrc_ro_enable_o={'X/Z' if probe is None else f'0x{probe:03x}'} "
            f"ring_osc_enable=0x{field:03x} resp_ok={int(seq.resp_ok)}"
        )
        if field != expect or probe != field:
            raise AssertionError(f"CHK-CHK1-RO-ENABLE FAIL: {line}")
        self.log.info("CHK-CHK1-RO-ENABLE PASS: %s", line)

    def report(self, *, axis1_residual: bool = False):
        """Log per-stream results; in strict mode raise on any mismatch.

        ``axis1_residual`` adds CHK-AXIS1-RESIDUAL (accepted AXIS1 words no client
        took are at most ``AXIS1_RESIDUAL_MAX``; it fails when the AXIS1 tap is not
        running or saw no beat), INFO-SB-GOLDEN-LEFT and the X/Z count INFO lines.
        """
        self.log.info("==== sep_drbg_scoreboard CHK1..CHK5 report ====")
        any_fail = False

        # CHK5 membership: KM (membership mode) and crypto-leg AXIS1 words must come from
        # the verified genbits multiset, and removal from a working copy shows
        # over-consumption as a miss. The pool is DUT genbits, so it is golden only when
        # CHK4 passes.
        crypto_membership = [
            n for n in ("aes", "kmac", "otbn_rnd", "otbn_urnd") if self.sink_mode[n] == "membership"
        ]
        pool_membership = self.sink_mode["pool"] == "membership"
        if (
            self.km_score_mode == "membership"
            or self._axis1_needed
            or self._axis2_needed
            or crypto_membership
            or pool_membership
        ):
            pool = Counter(self._genbits_words)
            if self.km_score_mode == "membership":
                rkm = self.results["CHK5_km"]
                for w in self._km_words:
                    rkm.dut_items += 1
                    if pool[w] > 0:
                        pool[w] -= 1
                        rkm.matches += 1
                    else:
                        rkm.mismatches += 1
                        if rkm.first_mismatch is None:
                            rkm.first_mismatch = (rkm.dut_items - 1, None, w)
                self.log.info(
                    "CHK5_km membership: %d/%d KM AXIS words are genbits-golden "
                    "words (rom_main pull order is firmware-driven, not scored)",
                    rkm.matches,
                    rkm.dut_items,
                )
                self._obs_km_beat_order()
            # Per-sink crypto membership. Those words are slices of the crypto-leg
            # AXIS1 stream. When a golden crypto sink is also live the AXIS1 tally
            # below removes every AXIS1 beat from `pool`; scoring membership against
            # the same Counter would double-count (AES golden + KMAC membership
            # would miss the KMAC beats a second time). Membership-only (no AXIS1
            # tap) still removes from the shared pool so over-consumption vs KM /
            # pool still shows.
            member_pool = (
                (Counter(self._genbits_words) if self._axis1_needed else pool)
                if crypto_membership
                else pool
            )
            for name in crypto_membership:
                r = self.results[self._SINK_KEYS[name]]
                for w in self._sink_words[name]:
                    r.dut_items += 1
                    if member_pool[w] > 0:
                        member_pool[w] -= 1
                        r.matches += 1
                    else:
                        r.mismatches += 1
                        if r.first_mismatch is None:
                            r.first_mismatch = (r.dut_items - 1, None, w)
                self.log.info(
                    "CHK5_%s membership: %d/%d crypto-EDN words are genbits-"
                    "golden words (concurrent-arbiter routing order not scored)",
                    name,
                    r.matches,
                    r.dut_items,
                )
            if self._axis1_needed:
                for w in self._axis1_words:
                    if pool[w] > 0:
                        pool[w] -= 1
                        self._axis1_member_hits += 1
                    else:
                        self._axis1_member_misses += 1
                self.log.info(
                    "CHK5_axis1 membership: %d/%d crypto-leg AXIS1 words are genbits-golden words",
                    self._axis1_member_hits,
                    self._axis1_member_hits + self._axis1_member_misses,
                )
                if self._axis1_member_misses or self._axis1_member_hits == 0:
                    self.log.error(
                        "CHK5_axis1 membership FAIL: %d crypto-leg words NOT in "
                        "the genbits golden (or none seen) -- routing/chain broken",
                        self._axis1_member_misses,
                    )
                    any_fail = True
            if pool_membership:
                r = self.results["CHK5_pool"]
                for w in self._pool_words:
                    r.dut_items += 1
                    if pool[w] > 0:
                        pool[w] -= 1
                        r.matches += 1
                    else:
                        r.mismatches += 1
                        if r.first_mismatch is None:
                            r.first_mismatch = (r.dut_items - 1, None, w)
                self.log.info(
                    "CHK5_pool membership: %d/%d pool EDN words are genbits-golden words",
                    r.matches,
                    r.dut_items,
                )
            if self._axis2_needed:
                for w in self._axis2_words:
                    if pool[w] > 0:
                        pool[w] -= 1
                        self._axis2_member_hits += 1
                    else:
                        self._axis2_member_misses += 1
                self.log.info(
                    "CHK5_axis2 membership: %d/%d pool-leg AXIS2 words are genbits-golden words",
                    self._axis2_member_hits,
                    self._axis2_member_hits + self._axis2_member_misses,
                )
                if self._axis2_member_misses or self._axis2_member_hits == 0:
                    self.log.error(
                        "CHK5_axis2 membership FAIL: %d pool-leg words NOT in "
                        "the genbits golden (or none seen) -- routing/chain broken",
                        self._axis2_member_misses,
                    )
                    any_fail = True

        if self._biw_obs_fail:
            self.log.error("CHK2 BIW-obs FAIL: see the CHK2 BIW-obs lines above")
            any_fail = True
        self._drain_chk2_sha(final=True)
        keys = ["CHK1_decor", "CHK2_sha", "CHK2_compress", "CHK3_seed", "CHK4_genbits"]
        if self._compressor_bypass:
            self.log.info("CHK2_sha input: CHK1-verified DUT decor samples, bypass packing")
        else:
            self.log.info(
                "CHK2_sha input: SHA-256 (FIPS 180-4) of %d DUT whitener input words "
                "(esrc_whiten_data_o on esrc_whiten_push_o), %d blocks",
                self._sha_in_words,
                self._sha_in.total_blocks,
            )
        if self.chk2_backdoor:
            self.log.info(
                "INFO-CHK2-FIFO-TRANSPORT: the caller reads entropy_stream_data_o, the "
                "net CHK2_sha grades; FIFO_RDATA transport is not run"
            )
            keys.remove("CHK2_compress")
        else:
            self.log.info(
                "CHK2_compress input: %d FIFO_RDATA words against the DUT conditioned "
                "word of the same index (entropy_stream_data_o)",
                self.results["CHK2_compress"].dut_items,
            )
        self.log.info(
            "CHK3_seed input: %d DUT conditioned words (entropy_stream_data_o on "
            "entropy_stream_vld_o) packed 12 to a seed",
            self._cond_words,
        )
        self.log.info(
            "CHK4_genbits input: CTR_DRBG run from %d DUT seeds taken at the CSRNG seed "
            "handshake (drbg_es_bits_o)",
            self._dut_seeds,
        )
        self.log.info(
            "CHK5 input: %d DUT genbits blocks (drbg_genbits_data_o)",
            len(self._genbits_blocks),
        )
        # Append every enabled CHK5 sink (km + the crypto sinks), in a stable order.
        for name, key in self._SINK_KEYS.items():
            mode = self.sink_mode[name]
            if mode in ("golden", "observe", "membership"):
                keys.append(key)
            elif name == "km":
                self.log.info(
                    "CHK5_km disabled; KM entropy consumption must be "
                    "covered functionally by the test"
                )
        for key in keys:
            r = self.results[key]
            sink_name = key.split("_", 1)[1] if key.startswith("CHK5_") else None
            sink_md = self.sink_mode[sink_name] if sink_name is not None else None
            if sink_md == "observe":
                self.log.info(
                    "%-14s observed_beats=%d (alive mode: no bit-exact compare)", r.name, r.matches
                )
            elif sink_md == "membership":
                self.log.info(
                    "%-14s membership match=%d/%d (each a genbits-golden word; "
                    "pull order firmware-driven, not order-scored)",
                    r.name,
                    r.matches,
                    r.dut_items,
                )
            else:
                # Crypto-golden sinks have no chain queue (_STREAMS name is None) and
                # score via _record_pair (axis1 routing); show no "golden left" for them.
                qname = self._STREAMS[key][0]
                left = len(self._expected_q(key)) if qname else 0
                self.log.info(
                    "%-14s dut_items=%d match=%d mismatch=%d (golden left=%d)",
                    r.name,
                    r.dut_items,
                    r.matches,
                    r.mismatches,
                    left,
                )
            hexw = max(1, r.width // 4)
            for idx, exp, act, ok in r.pairs[:12]:
                es = "----" if exp is None else _fmt_word(exp, hexw)
                if sink_md == "observe":
                    self.log.info("    [%-2d] OBS act=%s", idx, _fmt_word(act, hexw))
                else:
                    self.log.info(
                        "    [%-2d] %s exp=%s act=%s",
                        idx,
                        "OK " if ok else "XX!",
                        es,
                        _fmt_word(act, hexw),
                    )
            if r.first_mismatch is not None:
                idx, exp, act = r.first_mismatch
                es = "----" if exp is None else _fmt_word(exp, hexw)
                self.log.info(
                    "    first mismatch [%d] exp=%s act=%s", idx, es, _fmt_word(act, hexw)
                )
            if r.mismatches > 0:
                self.log.error(
                    "%s FAIL: mismatch=%d of dut_items=%d", r.name, r.mismatches, r.dut_items
                )
                any_fail = True
            # Minimum-evidence: a checkpoint that never scored (or scored too few)
            # is a silent hole -- fail it, don't pass vacuously.
            need = self._min_matches.get(key, 1)
            if r.matches < need:
                self.log.error(
                    "    %s INSUFFICIENT EVIDENCE: matches=%d < min=%d "
                    "(checkpoint never fired / under-exercised)",
                    r.name,
                    r.matches,
                    need,
                )
                any_fail = True
        if self._xz_routed_beats:
            self.log.error(
                "CHK5 ROUTING FAIL: %d X/Z read(s) of packed data or a handshake bit",
                self._xz_routed_beats,
            )
            any_fail = True
        for key, n in sorted(self._xz_scored_beats.items()):
            self.log.error("%s FAIL: %d valid beat(s) carried X/Z data", key, n)
            any_fail = True
        if self._routing_protocol_fails:
            self.log.error(
                "CHK5 ROUTING FAIL: %d crypto-EDN adapter-protocol violation(s) "
                "(dual grant, or ack with empty AXIS1)",
                self._routing_protocol_fails,
            )
            any_fail = True
        # Protocol checks (CHK3/CHK4 semantics, independent of value match).
        if self._fips_violations:
            self.log.error(
                "CHK4 FIPS violation: %d genbits with genbits_fips_o != 1", self._fips_violations
            )
            any_fail = True
        pool_fips_n = self._pool_fips_ok + self._pool_fips_bad
        if pool_fips_n:
            if self._pool_fips_bad:
                self.log.error(
                    "CHK5_pool FIPS FAIL: %d/%d beats with pool_edn_fips_o != 1",
                    self._pool_fips_bad,
                    pool_fips_n,
                )
                any_fail = True
            else:
                self.log.info(
                    "CHK5_pool FIPS PASS: %d beats with pool_edn_fips_o=1", self._pool_fips_ok
                )
        crypto_fips_n = self._crypto_fips_ok + self._crypto_fips_bad
        if crypto_fips_n:
            if self._crypto_fips_bad:
                self.log.error(
                    "CHK5 crypto FIPS FAIL: %d/%d beats with crypto_edn_fips_o != 1",
                    self._crypto_fips_bad,
                    crypto_fips_n,
                )
                any_fail = True
            else:
                self.log.info(
                    "CHK5 crypto FIPS PASS: %d beats with crypto_edn_fips_o=1", self._crypto_fips_ok
                )
        # Generate segmentation: csrng_cmd_stage marks the final genbits beat of each
        # Generate as glast (acmd_bus[16]) and csrng_core drives it to req_glast_i, so
        # each command ends with exactly one gen_last beat, where its trailing Update lands.
        self.log.info(
            "CHK4 Generate segmentation: %d completed commands, blocks/cmd %s, "
            "%d block(s) in the open command (seq-commanded glen=%d, legal=%s)",
            sum(self._gen_lengths.values()),
            dict(sorted(self._gen_lengths.items())) or "{}",
            self._genbits_in_gen,
            self.glen,
            sorted(self.legal_gen_lengths),
        )
        # A run in which no Generate command completes (gen_last is a level held
        # from acmd_sop, and an EDN-commanded glen above the run's block count never
        # terminates) gives the loop below nothing to check, so CHK4's Update
        # boundary is taken from the DUT unchecked. Log that rather than let a
        # silent zero read as coverage.
        if not self._gen_lengths and self.results["CHK4_genbits"].dut_items:
            self.log.info(
                "CHK4 segmentation NOT EXERCISED: no Generate command completed "
                "in this run (%d genbits observed), so gen_last was never seen "
                "asserted and the trailing-Update boundary is unverified.",
                self.results["CHK4_genbits"].dut_items,
            )
        # A completed command must carry one of the legal block counts (the
        # caller's declared lengths, else the sequence's own commanded glen),
        # and never zero, which would mean gen_last fired with no genbits at all.
        for seg_len, count in sorted(self._gen_lengths.items()):
            if seg_len < 1 or seg_len not in self.legal_gen_lengths:
                self.log.error(
                    "CHK4 illegal Generate segmentation: %d command(s) emitted "
                    "%d blocks; legal=%s. gen_last landed somewhere the "
                    "commanded glen cannot explain, so the trailing CTR_DRBG "
                    "Update ran at the wrong point.",
                    count,
                    seg_len,
                    sorted(self.legal_gen_lengths),
                )
                any_fail = True
        if axis1_residual:
            if not self._report_axis1_residual():
                any_fail = True
            self._report_golden_left()
            self.log.info("INFO-SB-XZ-ROUTED: beats=%d", self._xz_routed_beats)
            self.log.info(
                "INFO-SB-XZ-SCORED: beats=%d per_stream=%s",
                sum(self._xz_scored_beats.values()),
                dict(sorted(self._xz_scored_beats.items())),
            )
        self.log.info("==== end report (strict=%s, any_fail=%s) ====", self.strict, any_fail)
        if self.strict and any_fail:
            raise AssertionError(
                "sep_drbg_scoreboard: CHK1..CHK5 failure (mismatch / insufficient "
                "evidence / protocol violation)"
            )
        return not any_fail

    def _report_axis1_residual(self) -> bool:
        """CHK-AXIS1-RESIDUAL; returns True on PASS."""
        running = self._axis1_task is not None and not self._axis1_task.done()
        accepted = len(self._axis1_words)
        residual = len(self.axis1_q)
        self.log.info(
            "CTRL-AXIS1-RESIDUAL: tap_running=%d accepted=%d taken=%d residual=%d",
            int(running),
            accepted,
            accepted - residual,
            residual,
        )
        line = (
            f"tap_running={int(running)} accepted={accepted} residual={residual} "
            f"max={self.AXIS1_RESIDUAL_MAX}"
        )
        if running and accepted > 0 and residual <= self.AXIS1_RESIDUAL_MAX:
            self.log.info("CHK-AXIS1-RESIDUAL PASS: %s", line)
            return True
        self.log.error("CHK-AXIS1-RESIDUAL FAIL: %s", line)
        return False

    def _report_golden_left(self) -> None:
        """INFO-SB-GOLDEN-LEFT: golden items no DUT item matched, and the verified
        genbits words no tapped stream (KM, AXIS1, AXIS2, pool) carried."""
        left = {
            key: len(self._expected_q(key))
            for key, (qname, _) in self._STREAMS.items()
            if qname is not None
        }
        unseen = Counter(self._genbits_words)
        unseen.subtract(
            Counter(self._km_words + self._axis1_words + self._axis2_words + self._pool_words)
        )
        self.log.info(
            "INFO-SB-GOLDEN-LEFT: left=%s seed_packer_words=%d loss=%d",
            left,
            len(self.chain.unconsumed_seed_words()),
            sum(n for n in unseen.values() if n > 0),
        )
