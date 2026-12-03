"""
Audio capture — dual-source (system loopback + microphone), mixed to one stream.

Why dual: in a live call you need BOTH sides of the conversation —
  • the other party's voice arrives via the system output (WASAPI loopback /
    BlackHole), captured as the loopback source, and
  • your own voice arrives via the microphone.
Both are summed into a single 16 kHz mono PCM stream and handed to Deepgram,
so questions from either speaker get transcribed.

The loopback source paces the output (it always produces frames at device
rate, even during silence), and the most-recent microphone block is mixed in
on each loopback block. That avoids clock-drift between the two devices: we
never accumulate, we just sample the latest mic frame.

Windows: WASAPI loopback. macOS: BlackHole 2ch. Microphone: system default.

--- Per-source Automatic Gain Control (AGC) ---

The microphone is typically 6-17x quieter than the loopback (observed RMS
~0.008 vs ~0.02 vs a standalone probe of ~0.14).  A single shared gain can't
fix both simultaneously, and a hard boost risks clipping on loud moments.

Strategy: smoothed per-source AGC → sum → soft-knee limiter → int16 clip.

  1. Silence gate: if a block's RMS is below _AGC_NOISE_FLOOR (0.002) we apply
     no gain (just _MIX_GAIN).  This prevents amplifying background hiss when
     nobody is speaking.

  2. Per-source ideal gain: target_rms / block_rms, capped at _AGC_GAIN_MAX
     (12×).  With target=0.15 and a mic at 0.008 that's 18.75, capped to 12.
     For a loopback at 0.02 that's 7.5×; for a healthy 0.10 signal just 1.5×.

  3. Smoothed gain (exponential moving average) with asymmetric time constants:
       - attack  (gain rising, signal got quieter): α = _AGC_ATTACK  = 0.30
       - release (gain falling, signal got louder): α = _AGC_RELEASE = 0.05
     Attack is fast so we boost quiet speech promptly; release is slow so a
     sudden loud burst doesn't make the gain snap back and cause pumping.  The
     smoothed gain is stored per-source in the _AgcState dataclass on the
     AudioCapture instance.

  4. After summing both boosted signals, a soft-knee limiter compresses peaks
     above _LIMIT_THRESHOLD (0.90) using a tanh curve so the output never
     exceeds ±1.0 before the final np.clip → int16 cast.  This preserves
     headroom while avoiding hard digital distortion that confuses Deepgram.
"""

import asyncio
import logging
import platform
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np
import soundcard as sc

log = logging.getLogger("cf-sidecar.audio")

# Deepgram Flux expects 16kHz mono 16-bit PCM
SAMPLE_RATE = 16_000
BLOCKSIZE = 4096  # ~256ms of audio per callback at 16kHz

# Legacy sentinel — kept so older config / main.py imports don't break. The
# capture model is now always dual-source, so this no longer changes behaviour.
MIC_SENTINEL = "__cf_microphone__"

# Legacy flat gain — kept for single-source fallback path (no secondary source).
# When both sources are present, per-source AGC replaces this.
_MIX_GAIN = 0.85

# --- AGC tuning constants ---

# Target RMS for each source after gain.  0.15 sits comfortably in the middle
# of Deepgram's preferred input range (0.10–0.30) with headroom to spare.
_AGC_TARGET: float = 0.15

# Maximum gain any single source may receive.  Caps the boost on very quiet
# channels (e.g. mic at RMS 0.008 → ideal 18.75× → capped here to 6×).
# Kept moderate: at high caps (12×+) the first loud frames after a quiet
# stretch drive the limiter into brickwall territory before release catches
# up, which reads as clipping to Deepgram. 6× still lifts a 0.008 mic to
# ~0.05, well within STT range, with far more headroom.
_AGC_GAIN_MAX: float = 6.0

# Minimum per-block RMS before we bother boosting.  Below this threshold the
# block is considered silence / background noise and gets only _MIX_GAIN.
# 0.002 in float32 ≈ 66 LSB in 16-bit, well above digital zero but below
# faint breathing or HVAC rumble.
_AGC_NOISE_FLOOR: float = 0.002

# Exponential moving-average smoothing coefficients (applied each block ≈ 256ms).
# Attack (gain going up): larger α → faster response to quiet passages.
# Release (gain going down): smaller α → slower response to loud bursts (avoids
# pumping and the distortion that follows a sudden gain reduction).
_AGC_ATTACK: float = 0.30
_AGC_RELEASE: float = 0.05
# Emergency release: when the incoming signal is so hot that the ideal gain is
# less than half the current gain (speech resumed loudly after a quiet stretch),
# recover fast instead of letting the limiter brickwall for ~12s.
_AGC_FAST_RELEASE: float = 0.60

# Soft-knee limiter threshold (float32 range 0..1).  Samples above this are
# gently compressed by a tanh curve before the final int16 clip.  0.90 gives
# ~1 dB of headroom and catches any transients that slip past the AGC.
_LIMIT_THRESHOLD: float = 0.90


@dataclass
class _AgcState:
    """Mutable smoothed-gain state for one audio source.  Not thread-safe by
    design — each source has its own instance updated by a single thread."""
    gain: float = 1.0  # current smoothed gain (starts neutral)


class AudioCapture:
    """
    Dual-source capture. `device_name` optionally overrides the loopback
    device (substring match); empty = auto-detect the default speaker's
    loopback. The microphone is always the system default input. If the mic
    can't be opened we degrade gracefully to loopback-only; if loopback can't
    be opened we degrade to mic-only.
    """

    def __init__(
        self,
        device_name: Optional[str],
        on_audio: Callable[[bytes], None],
        on_level: Optional[Callable[[float], None]] = None,
        capture_mic: bool = True,
    ):
        self.device_name = device_name
        self.on_audio = on_audio
        self.on_level = on_level or (lambda _x: None)
        self.capture_mic = capture_mic

        self._loop: Optional[asyncio.AbstractEventLoop] = None

        # Reported to the UI after start()
        self.selected_device_name: str = "default"
        self.selected_device_index: Optional[int] = None
        self.loopback_active: bool = False
        self.mic_active: bool = False
        self.frame_count: int = 0
        # Session-lifetime peak pre-AGC RMS per source. Read by main.py's
        # loopback-silence watchdog to tell "call audio is flowing" from
        # "the channel opened but no sound ever came through it" — the latter
        # silently transcribes only one side of the call.
        self.loopback_peak_rms: float = 0.0
        self.primary_peak_rms: float = 0.0

        self._stop_event = threading.Event()
        self._primary_thread: Optional[threading.Thread] = None
        self._mic_thread: Optional[threading.Thread] = None

        # Latest secondary (loopback) block (mono float32), written by the
        # secondary thread and read by the primary thread. A plain attribute
        # write/read is atomic enough (single producer, single consumer,
        # last-wins).
        self._latest_sec: Optional[np.ndarray] = None

        # Per-source AGC state.  One instance per source; each is mutated only
        # by the primary loop thread so no locking is needed.
        self._agc_primary = _AgcState()
        self._agc_secondary = _AgcState()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()

        loopback = self._resolve_loopback()
        mic = self._resolve_mic() if self.capture_mic else None

        if loopback is None and mic is None:
            raise RuntimeError("No usable audio device (no loopback, no mic).")

        # Choose the primary (pacing) source: prefer mic, else loopback.
        # (WASAPI loopback blocks on silence; mic always paces correctly).
        primary = mic if mic is not None else loopback
        self.mic_active = mic is not None
        self.loopback_active = loopback is not None and loopback is not primary

        self.selected_device_name = self._describe(loopback, mic, primary)
        self.selected_device_index = getattr(primary, "id", None)

        log.info(
            "Audio start: primary=%r loopback_active=%s mic_active=%s sr=%d",
            getattr(primary, "name", "?"),
            self.loopback_active,
            self.mic_active,
            SAMPLE_RATE,
        )

        self._stop_event.clear()

        # Secondary thread — only if we have a distinct secondary device.
        if self.loopback_active and loopback is not None:
            self._sec_thread = threading.Thread(
                target=self._secondary_loop, args=(loopback,), daemon=True
            )
            self._sec_thread.start()
        else:
            self._sec_thread = None

        # Primary thread paces the mixed output.
        self._primary_thread = threading.Thread(
            target=self._primary_loop, args=(primary,), daemon=True
        )
        self._primary_thread.start()
        log.info("Audio capture started (%s)", self.selected_device_name)

    async def stop(self) -> None:
        self._stop_event.set()
        for t in (self._primary_thread, getattr(self, "_sec_thread", None)):
            if t and t.is_alive():
                await asyncio.to_thread(t.join, 2.0)
        self._primary_thread = None
        self._sec_thread = None
        self._latest_sec = None
        log.info("Audio capture stopped")

    # ------------------------------------------------------------------
    # Capture loops
    # ------------------------------------------------------------------

    def _primary_loop(self, device) -> None:
        """Records the primary source and emits the mixed stream."""
        # Tracking vars for the periodic RMS log window (every 20 frames ≈ 5 s).
        # We store pre-AGC peaks so the log still shows the raw hardware level
        # (useful for diagnosing whether a source is capturing at all), plus a
        # post-AGC mixed RMS peak so we can confirm the boost is working.
        peak = peak_primary = peak_loop = 0.0  # pre-AGC source peaks
        peak_mixed_post = 0.0                   # post-AGC mix peak (new)
        peak_gain_primary = peak_gain_sec = 0.0 # smoothed gains applied
        last_log_t = time.monotonic()
        try:
            with device.recorder(samplerate=SAMPLE_RATE) as recorder:
                while not self._stop_event.is_set():
                    data = recorder.record(numframes=BLOCKSIZE)
                    if data.size == 0:
                        continue
                    primary_mono = _to_mono(data)

                    # Mix in the most-recent secondary block, if any.
                    sec_block = getattr(self, "_latest_sec", None)
                    has_sec = sec_block is not None and self.loopback_active

                    if has_sec:
                        n = min(len(primary_mono), len(sec_block))
                        p_raw = primary_mono[:n]
                        s_raw = sec_block[:n]

                        # Apply per-source AGC; each call updates the smoothed
                        # gain stored in the _AgcState and returns the boosted block.
                        p_gained, g_p = _agc_apply(p_raw, self._agc_primary)
                        s_gained, g_s = _agc_apply(s_raw, self._agc_secondary)

                        # Sum the boosted sources; headroom is managed by the
                        # soft-knee limiter below.
                        mixed = p_gained + s_gained
                    else:
                        # Single source — AGC applies as usual; there's just no
                        # second source to sum.
                        p_gained, g_p = _agc_apply(primary_mono, self._agc_primary)
                        mixed = p_gained
                        g_s = 0.0

                    # Soft-knee limiter: compress peaks above _LIMIT_THRESHOLD
                    # using a tanh curve, then hard-clip.  tanh maps (-∞, +∞)
                    # to (-1, 1) smoothly — peaks above the threshold get
                    # gently attenuated rather than brutally clipped.
                    mixed = _soft_limit(mixed)

                    pcm = np.clip(mixed * 32767, -32768, 32767).astype(np.int16)
                    raw = pcm.tobytes()

                    # float32 RMS is plenty for a VU level; the float64 cast
                    # allocated 32KB per block in the hot loop.
                    rms_post = float(np.sqrt(np.mean(mixed**2)))
                    level = min(1.0, max(0.0, rms_post))

                    self.frame_count += 1
                    peak = max(peak, rms_post)
                    rms_primary_pre = _rms(primary_mono)
                    peak_primary = max(peak_primary, rms_primary_pre)
                    self.primary_peak_rms = max(self.primary_peak_rms, rms_primary_pre)
                    if has_sec:
                        rms_loop_pre = _rms(sec_block)
                        peak_loop = max(peak_loop, rms_loop_pre)
                        self.loopback_peak_rms = max(self.loopback_peak_rms, rms_loop_pre)
                    peak_mixed_post = max(peak_mixed_post, rms_post)
                    peak_gain_primary = max(peak_gain_primary, g_p)
                    peak_gain_sec = max(peak_gain_sec, g_s)

                    if self.frame_count % 20 == 0:  # ~5s at 256ms/frame
                        now = time.monotonic()
                        fps = 20.0 / (now - last_log_t) if now > last_log_t else 0.0
                        last_log_t = now
                        # fps should sit near 3.9 (256ms frames). Much higher =
                        # the device is bursting stale buffers (timing desync).
                        # pre-AGC primary/loopback show whether hardware is capturing.
                        # post-mix is the boosted level Deepgram actually receives.
                        log.info(
                            "Capture: %d frames, %.1f fps | rms pre: primary=%.4f "
                            "loopback=%.4f | post-AGC mix=%.4f | gains: p=%.1fx s=%.1fx",
                            self.frame_count, fps,
                            peak_primary, peak_loop,
                            peak_mixed_post,
                            peak_gain_primary, peak_gain_sec,
                        )
                        peak = peak_primary = peak_loop = 0.0
                        peak_mixed_post = peak_gain_primary = peak_gain_sec = 0.0
                    if self._loop and not self._loop.is_closed():
                        self._loop.call_soon_threadsafe(self.on_audio, raw)
                        self._loop.call_soon_threadsafe(self.on_level, level)
        except Exception as e:  # noqa: BLE001
            log.exception("Primary audio loop failed: %s", e)

    def _secondary_loop(self, device) -> None:
        """Records the secondary source and stashes the latest block for mixing."""
        try:
            with device.recorder(samplerate=SAMPLE_RATE) as recorder:
                while not self._stop_event.is_set():
                    data = recorder.record(numframes=BLOCKSIZE)
                    if data.size == 0:
                        continue
                    self._latest_sec = _to_mono(data)
        except Exception as e:  # noqa: BLE001
            log.warning("Secondary loop failed (%s) — continuing primary-only", e)
            self.loopback_active = False

    # ------------------------------------------------------------------
    # Device resolution
    # ------------------------------------------------------------------

    def _resolve_loopback(self):
        """Loopback device by name override, else default speaker loopback."""
        mics = sc.all_microphones(include_loopback=True)

        # Ignore the legacy mic sentinel here — the mic is captured separately.
        if self.device_name and self.device_name != MIC_SENTINEL:
            for mic in mics:
                if (
                    self.device_name.lower() in getattr(mic, "name", "").lower()
                    and getattr(mic, "isloopback", False)
                ):
                    log.info("Loopback device (by name): %s", mic.name)
                    return mic

        try:
            speaker = sc.default_speaker()
            loopback = sc.get_microphone(speaker.id, include_loopback=True)
            if loopback:
                log.info("Loopback device (default speaker): %s", loopback.name)
                return loopback
        except Exception as e:  # noqa: BLE001
            log.warning("Default speaker loopback failed: %s", e)

        system = platform.system()
        keywords = (
            ("stereo mix", "loopback", "what u hear")
            if system == "Windows"
            else ("blackhole", "multi-output")
        )
        for keyword in keywords:
            for mic in mics:
                if keyword in getattr(mic, "name", "").lower():
                    log.info("Loopback device (keyword %r): %s", keyword, mic.name)
                    return mic

        log.warning("No loopback device found.")
        return None

    def _resolve_mic(self):
        """System default microphone (your own voice)."""
        try:
            mic = sc.default_microphone()
            log.info("Microphone device: %s", mic.name)
            return mic
        except Exception as e:  # noqa: BLE001
            log.warning("default_microphone() failed: %s", e)
            return None

    @staticmethod
    def _describe(loopback, mic, primary) -> str:
        parts = []
        if loopback is not None:
            parts.append(getattr(loopback, "name", "loopback"))
        if mic is not None and mic is not primary:
            parts.append(getattr(mic, "name", "mic"))
        if not parts and primary is not None:
            parts.append(getattr(primary, "name", "default"))
        return " + ".join(parts)


def _agc_apply(
    block: np.ndarray,
    state: "_AgcState",
) -> "tuple[np.ndarray, float]":
    """Apply per-source smoothed AGC to *block* (mono float32) and return
    (boosted_block, applied_gain).

    Algorithm:
      1. Compute block RMS.
      2. If RMS < _AGC_NOISE_FLOOR → silence gate: hold gain at _MIX_GAIN,
         don't attempt to boost (avoids amplifying background noise).
      3. Compute ideal_gain = _AGC_TARGET / rms, capped at _AGC_GAIN_MAX.
      4. Smooth toward ideal_gain with an asymmetric EMA:
           α = _AGC_ATTACK  when ideal_gain > state.gain  (gain rising)
           α = _AGC_RELEASE when ideal_gain < state.gain  (gain falling)
         This prevents pumping: we ramp up quickly but ramp down slowly.
      5. Multiply block by smoothed gain and return.

    The returned gain value is for logging only.
    """
    rms = _rms(block)

    if rms < _AGC_NOISE_FLOOR:
        # Silence / noise floor — don't boost; let gain drift slowly back
        # toward a neutral value (1.0) using the slow release constant so
        # the first speech frame after silence isn't under-amplified.
        target = 1.0
        alpha = _AGC_RELEASE
    else:
        ideal = min(_AGC_TARGET / rms, _AGC_GAIN_MAX)
        target = ideal
        # Attack if the computed gain is higher than current (signal got quieter).
        # Release if the computed gain is lower (signal got louder). If the
        # signal is MUCH louder (ideal < half the current gain), use the fast
        # release so the first loud frames don't sit in the limiter.
        if target > state.gain:
            alpha = _AGC_ATTACK
        elif target < state.gain * 0.5:
            alpha = _AGC_FAST_RELEASE
        else:
            alpha = _AGC_RELEASE

    # Exponential moving average step.
    state.gain = state.gain + alpha * (target - state.gain)

    return block * state.gain, state.gain


def _soft_limit(x: np.ndarray) -> np.ndarray:
    """Soft-knee limiter for a float32 array nominally in the range [-1, 1].

    Samples within [-_LIMIT_THRESHOLD, _LIMIT_THRESHOLD] pass through
    unchanged.  Samples beyond the threshold are compressed with a tanh curve
    that asymptotically approaches ±1.0, eliminating hard clipping artefacts
    (the flat "brick-wall" distortion that confuses Deepgram endpointing).

    The final np.clip in the caller is still there as a safety net, but after
    this limiter it should never actually clip anything.
    """
    thresh = _LIMIT_THRESHOLD
    # Boolean mask: which samples are outside the linear zone.
    over = np.abs(x) > thresh
    if not np.any(over):
        return x  # fast path — nothing to limit

    out = x.copy()
    # Scale the excess beyond thresh to a tanh input, apply tanh, then
    # scale back so the output stays in (-1, 1).
    # tanh(1) ≈ 0.762, so at threshold the function is continuous and has
    # a smooth derivative (no discontinuity at the knee).
    sign = np.sign(x[over])
    excess = (np.abs(x[over]) - thresh) / (1.0 - thresh)  # normalised 0→∞
    compressed = thresh + (1.0 - thresh) * np.tanh(excess)
    # np.tanh asymptotically reaches 1.0 for very large inputs; clip to ensure
    # we stay strictly below 1.0 so the downstream int16 cast never saturates.
    compressed = np.minimum(compressed, 0.9999)
    out[over] = sign * compressed
    return out  # already float32 — astype here would copy 16KB per block


def _to_mono(data: np.ndarray) -> np.ndarray:
    """Collapse an (N, channels) or (N,) float array to mono float32 (N,)."""
    if data.ndim > 1 and data.shape[1] > 1:
        return data.mean(axis=1).astype(np.float32)
    return data.flatten().astype(np.float32)


def _rms(samples: Optional[np.ndarray]) -> float:
    """Root-mean-square level of a mono float block; 0.0 for empty/None."""
    if samples is None or samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))


def list_devices() -> list[dict]:
    """Return available audio devices for the onboarding UI."""
    mics = sc.all_microphones(include_loopback=True)
    result = []
    for i, mic in enumerate(mics):
        result.append(
            {
                "index": getattr(mic, "id", str(i)),
                "name": getattr(mic, "name", "Unknown"),
                "channels": 2,
                "sample_rate": 48000,
                "loopback": bool(getattr(mic, "isloopback", False)),
            }
        )
    return result
