"""
Deepgram Nova-3 WebSocket streaming STT (v1 listen API).

NOTE: despite older comments, this is NOT Flux — question boundaries come from
speech_final/utterance_end events plus the local question gate below. Flux v2
migration (model-integrated end-of-turn + EagerEndOfTurn speculative answers)
is planned — see docs/ACTION_PLAN-live-path-v2.md Phase 4.

Streams raw PCM audio from AudioCapture and fires callbacks when:
  - A partial transcript is available
  - A full question/utterance is detected (utterance_end event)
"""

import asyncio
import logging
import time
from typing import Callable, Optional

from deepgram import (
    DeepgramClient,
    DeepgramClientOptions,
    LiveOptions,
    LiveTranscriptionEvents,
)

log = logging.getLogger("cf-sidecar.transcriber")

# Fast local question gate. Deepgram tells us when an utterance ended; this
# decides whether that utterance is worth sending through RAG + the LLM.
#
# Three opener classes with different confidence levels (2026-07-27 live test:
# "Give me a detailed explanation..." and 19-word "Can you..." asks were both
# silently dropped by the old single-list + 14-word-cap gate):
#   - WH words: almost always a question, long cap.
#   - Imperative request verbs ("give me", "explain..."): spoken requests
#     routinely run long, long cap.
#   - Modal/aux verbs: only confidently a question when aimed at someone
#     ("can YOU...") — a bare "is..." opener is usually a statement, short cap.
WH_STARTERS = {
    "what", "when", "where", "who", "whose", "why", "how", "which",
}

IMPERATIVE_STARTERS = {
    "give", "tell", "show", "explain", "describe", "list", "walk",
    "help", "share", "talk", "remind", "please",
}

AUX_STARTERS = {
    "can", "could", "will", "would", "should",
    "is", "are", "was", "were",
    "do", "does", "did",
    "have", "has", "had",
}

# Kept for backwards compatibility with existing imports/tests.
QUESTION_STARTERS = WH_STARTERS | AUX_STARTERS

# "can YOU", "could WE", "tell ME" — a person-directed word right after the
# opener is what separates a spoken request from a monologue that happens to
# start with an auxiliary verb.
_DIRECTED_WORDS = {"you", "we", "me", "us"}

# Default STT language. "multi" is Nova-3's multilingual code-switching mode,
# which covers English + Hindi (and 8 other languages) in a single stream —
# the common case for these calls. Tamil is NOT in the multi set, so a Tamil
# client needs language="ta" (selectable in Settings). See models-languages docs.
DEFAULT_LANGUAGE = "multi"


def _build_options(language: str) -> LiveOptions:
    """Deepgram Nova-3 streaming config for a given language.

    Tuned for low-latency question detection. `language` is one of:
      - "multi"  → English + Hindi auto code-switching (default)
      - "ta"     → Tamil (dedicated; Tamil isn't in the multi set)
      - "en-US"  → English only (best pure-English accuracy)
    """
    return LiveOptions(
        model="nova-3",          # Best accuracy, low latency; supports multi + ta
        language=language or DEFAULT_LANGUAGE,
        smart_format=True,
        interim_results=True,
        utterance_end_ms="1000",  # Deepgram minimum; lower values reject with HTTP 400
        vad_events=True,         # EagerEndOfTurn — fires before silence threshold
        endpointing=300,
        encoding="linear16",
        sample_rate=16000,
        channels=1,
    )


class DeepgramStreamer:
    def __init__(
        self,
        api_key: str,
        on_question: Callable[[str], None],
        on_partial: Callable[[str], None],
        on_final: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ):
        self.api_key = api_key
        self.on_question = on_question
        self.on_partial = on_partial
        # Optional: every finalised utterance (question or not) so the UI can
        # render a rolling transcript ticker. Question-only callers can leave
        # this as None and behaviour is unchanged.
        self.on_final = on_final or (lambda _x: None)
        # Optional: mid-session Deepgram failures (auth expiry, rate limit,
        # network cut). Without this the session froze with no explanation.
        self.on_error = on_error or (lambda _x: None)
        self._client: Optional[DeepgramClient] = None
        self._connection = None
        self._buffer: list[str] = []  # Accumulate transcript words
        self._connected = False
        # Observability for the audio->Deepgram->transcript path. The watchdog
        # in main.py catches "no frames captured"; these counters localise the
        # next failure mode: frames captured but not sent, or sent but Deepgram
        # never answers. Logged periodically (not per-frame) to stay off the
        # latency path.
        self._fed_frames = 0
        self._fed_bytes = 0
        self._send_errors = 0
        self._first_send_logged = False
        self._first_rx_logged = False
        # Debounce state: the last fired question and when. The 2026-07-27
        # live test asked the same thing repeatedly and got a burst of
        # near-identical answers — a true repeat inside the window is noise,
        # while a REPHRASED ask (new entities, more detail) must still fire,
        # hence the high similarity bar.
        self._last_question = ""
        self._last_question_at = 0.0

    async def connect(self, language: str = DEFAULT_LANGUAGE) -> None:
        """Open WebSocket connection to Deepgram Nova-3 for `language`."""
        config = DeepgramClientOptions(options={"keepalive": "true"})
        self._client = DeepgramClient(self.api_key, config)
        self._connection = self._client.listen.asyncwebsocket.v("1")

        # Register event handlers
        self._connection.on(
            LiveTranscriptionEvents.Transcript, self._on_transcript
        )
        self._connection.on(
            LiveTranscriptionEvents.UtteranceEnd, self._on_utterance_end
        )
        self._connection.on(
            LiveTranscriptionEvents.SpeechStarted, self._on_speech_started
        )
        self._connection.on(
            LiveTranscriptionEvents.Error, self._on_error
        )

        started = await self._connection.start(_build_options(language))
        if not started:
            raise RuntimeError("Failed to start Deepgram WebSocket connection")

        self._connected = True
        log.info("Deepgram Nova-3 WebSocket connected (language=%s)", language or DEFAULT_LANGUAGE)

    async def disconnect(self) -> None:
        if self._connection and self._connected:
            await self._connection.finish()
            self._connected = False
            log.info("Deepgram disconnected")

    def feed_audio(self, raw_pcm: bytes) -> None:
        """Receive raw PCM bytes from AudioCapture and forward to Deepgram.

        Runs on the event loop (AudioCapture marshals here via
        call_soon_threadsafe), so create_task is safe.
        """
        if not (self._connection and self._connected):
            return
        self._fed_frames += 1
        self._fed_bytes += len(raw_pcm)
        if not self._first_send_logged:
            self._first_send_logged = True
            log.info("First audio frame queued to Deepgram (%d bytes)", len(raw_pcm))
        elif self._fed_frames % 20 == 0:  # ~5s at 256ms/frame
            log.info(
                "Audio -> Deepgram: %d frames, %.0f KB, %d send errors",
                self._fed_frames,
                self._fed_bytes / 1024,
                self._send_errors,
            )
        asyncio.create_task(self._send(raw_pcm))

    async def _send(self, raw_pcm: bytes) -> None:
        """Send one PCM block, surfacing failures instead of swallowing them.

        feed_audio fires these without awaiting; without this guard a failing
        send would vanish as an unretrieved task exception — exactly the kind
        of silent break that left 'Waiting for audio…' unexplained.
        """
        try:
            await self._connection.send(raw_pcm)
        except Exception as e:  # noqa: BLE001
            self._send_errors += 1
            if self._send_errors <= 3:
                log.warning("Deepgram send failed (#%d): %s", self._send_errors, e)

    # ------------------------------------------------------------------
    # Deepgram event handlers
    # ------------------------------------------------------------------

    async def _on_transcript(self, _client, result, **_kwargs) -> None:  # noqa: ANN001
        """Fires on every transcript update (interim + final)."""
        if not self._first_rx_logged:
            self._first_rx_logged = True
            # Even an empty transcript proves Deepgram is alive and processing
            # our audio — it just hasn't recognised speech yet. This is the
            # line that separates "audio never reached DG" from "DG heard only
            # silence".
            log.info("First Deepgram transcript event received (audio is reaching DG)")

        sentence = result.channel.alternatives[0].transcript
        if not sentence:
            return

        is_final = result.is_final
        if is_final:
            self._buffer.append(sentence)
            log.debug(f"Final segment: {sentence!r}")
            # Keep the UI fresh after a final — otherwise the ticker freezes
            # at the last interim text until the next interim arrives.
            self.on_partial(" ".join(self._buffer))
            # Finalise on Deepgram's own endpoint (speech_final) rather than
            # waiting for the UtteranceEnd silence gap. During continuous audio
            # (a video playing, back-to-back speech) that 1s gap may never
            # arrive, so without this NO utterance is ever recorded — no
            # transcript history, no summary, no utterance count, and an empty
            # conversation context. The word cap forces progress mid-monologue.
            buffered_words = sum(len(s.split()) for s in self._buffer)
            if getattr(result, "speech_final", False):
                # Real utterance boundary — safe to evaluate as a question.
                self._flush_utterance(allow_question=True)
            elif buffered_words >= 60:
                # Mid-monologue word cap: record the transcript so context and
                # history keep flowing, but DON'T treat an arbitrary 60-word
                # slice as a question — that fired spurious answers on every
                # long stretch of speech.
                self._flush_utterance(allow_question=False)
        else:
            partial = " ".join(self._buffer + [sentence])
            self.on_partial(partial)

    async def _on_utterance_end(self, *_args, **_kwargs) -> None:
        """Secondary finaliser — fires after the utterance_end_ms silence gap.
        speech_final in _on_transcript handles the common (continuous) case."""
        self._flush_utterance(allow_question=True)

    def _flush_utterance(self, allow_question: bool = True) -> None:
        """Emit the buffered segments as one finalised utterance, and (when
        `allow_question`) fire the question callback if it looks like a
        question. No-op when empty.

        `allow_question=False` is used for the mid-monologue word-cap flush:
        we still want the transcript recorded, but an arbitrary slice of a long
        statement is not a question and must not trigger an answer."""
        if not self._buffer:
            return

        full_text = " ".join(self._buffer).strip()
        self._buffer.clear()

        if len(full_text.split()) < 3:
            # Ignore very short utterances (fillers, coughs)
            log.debug(f"Ignoring short utterance: {full_text!r}")
            return

        # Always notify the UI of a finalised utterance so the ticker has
        # something to render — even when the classifier rejects it as a
        # non-question. The question callback runs in addition.
        self.on_final(full_text)

        if not allow_question:
            return

        if not _looks_like_question(full_text):
            log.debug(f"Ignoring non-question utterance: {full_text!r}")
            return

        now = time.monotonic()
        if (
            now - self._last_question_at <= _DEBOUNCE_WINDOW_S
            and _question_similarity(full_text, self._last_question)
            >= _DEBOUNCE_SIMILARITY
        ):
            log.info("Suppressing repeat question (asked %.1fs ago)",
                     now - self._last_question_at)
            return
        self._last_question = full_text
        self._last_question_at = now

        # Content-free at INFO (production logs); text only at DEBUG.
        log.info("Question detected (%d words)", len(full_text.split()))
        log.debug("Question: %r", full_text)
        self.on_question(full_text)

    async def _on_speech_started(self, *_args, **_kwargs) -> None:
        # Deepgram SDK calls this with varying positional args across event
        # types; accept anything so it never raises a callback error.
        log.debug("Speech started")

    async def _on_error(self, _client, error, **_kwargs) -> None:
        log.error("Deepgram error: %s", error)
        self.on_error(str(error))


# Word caps by opener confidence. A bare aux-verb opener ("is the thing we
# keep coming back to...") is usually a monologue, so it keeps the short cap.
# WH-questions, imperative requests, and person-directed modals ("can you...")
# are trusted out to the longer cap — detailed spoken asks routinely run
# 15-24 words (measured in the 2026-07-27 live test). Only an explicit "?"
# overrides the caps entirely.
_MAX_QUESTION_WORDS = 14
_MAX_REQUEST_WORDS = 24

# Repeat-question debounce: a re-fire only counts as a repeat when it lands
# inside the window AND is nearly word-identical. Rephrased asks (new entities,
# added detail) score below the bar and still fire.
_DEBOUNCE_WINDOW_S = 15.0
_DEBOUNCE_SIMILARITY = 0.85


def _question_similarity(a: str, b: str) -> float:
    """Jaccard similarity over gate-normalised words (0.0 when either empty)."""
    wa, wb = set(_gate_words(a)), set(_gate_words(b))
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _gate_words(text: str) -> list[str]:
    """Lowercased words with edge punctuation stripped, for gate decisions."""
    return [w.strip(".,!?\"'").lower() for w in text.split() if w.strip(".,!?\"'")]


def _looks_like_question(text: str) -> bool:
    stripped = text.strip()
    # An explicit question mark is the strongest signal — trust it regardless
    # of length or language (smart_format punctuates questions across locales).
    if stripped.endswith("?"):
        return True
    words = _gate_words(stripped)
    if not words or len(words) > _MAX_REQUEST_WORDS:
        return False

    first = words[0]
    if first in WH_STARTERS or first in IMPERATIVE_STARTERS:
        return True
    if first in AUX_STARTERS:
        # Person-directed modal ("can you...", "could we...") → a request.
        if any(w in _DIRECTED_WORDS for w in words[1:3]):
            return True
        # Bare aux opener: only short utterances count as questions.
        return len(words) <= _MAX_QUESTION_WORDS
    # Mid-utterance politeness cue ("so, please walk me through X") — the
    # opener missed but the ask is explicit.
    if "please" in words[:6]:
        return True
    return False
