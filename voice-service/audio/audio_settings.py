"""Dynamic settings for the NightShift audio processing layer.

"Dynamic settings" means: every value that bot.py hard-coded (STT model and mode,
min_turn_silence, the backchannel and emergency word lists, silence timeouts, TTS
voice, sample rates, the greeting) lives in one ``AudioSettings`` object instead.
That object is built once at call start from the call context the context layer
returns (``GET /journeys/{id}/call-context``), so it can differ per user and per call
purpose (a routine check-in vs an SOS call), with safe defaults for anything the
context leaves out.

Precedence, lowest to highest:

    1. ``AudioSettings`` field defaults        (what bot.py used)
    2. the preset for the call purpose         (``PURPOSE_PRESETS``)
    3. the preset for the user's speech style  (``SPEECH_PROFILE_PRESETS``);
       on an SOS call the SOS preset is re-applied on top, so speed wins
    4. per-user / per-call overrides           (``call_context["audio"]``)
    5. the transport                           (8 kHz is forced on Twilio)

This module has no Pipecat imports, so it is cheap to import and test.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from typing import Any, Literal, Mapping

CallPurpose = Literal["checkin", "sos", "contact_alert", "browser_test"]
TransportKind = Literal["webrtc", "twilio"]
SpeechProfile = Literal["normal", "hesitant"]
STTMode = Literal["min_latency", "balanced", "max_accuracy"]
NoiseFilter = Literal["none", "rnnoise", "krisp"]
GreetingMode = Literal["llm", "fixed"]

# Sounds people make to show they're listening. They don't stop the agent mid-sentence.
# "yes", "no", "stop", "wait" are left out on purpose (from bot.py).
DEFAULT_BACKCHANNELS: frozenset[str] = frozenset(
    "ah cool er gotcha great hmm mhm mm mmhmm mmm nice oh ok okay right sure uh uhhuh um yeah yep".split()
)

# Phrases that mean the caller may be in danger. They always interrupt the bot, set
# the emergency flag, and are reported to the agent at once (no end-of-turn wait).
DEFAULT_EMERGENCY_PHRASES: tuple[str, ...] = (
    "help",
    "help me",
    "sos",
    "emergency",
    "i'm not safe",
    "i am not safe",
    "not safe",
    "i don't feel safe",
    "i do not feel safe",
    "danger",
    "i'm in danger",
    "someone is following me",
    "somebody is following me",
    "being followed",
    "call the police",
    "call police",
    "call my contact",
    "call for help",
    "get help",
    "save me",
    "let me go",
    "leave me alone",
    "get away from me",
    "i'm scared",
    "i am scared",
    "he's hurting me",
    "she's hurting me",
    "they're hurting me",
)

# Words that always cut the bot off, but are not an emergency on their own.
DEFAULT_INTERRUPT_PHRASES: tuple[str, ...] = (
    "stop",
    "wait",
    "hold on",
    "hang on",
    "shut up",
    "quiet",
    "no",
)

# First things a voicemail greeting or carrier message says.
DEFAULT_VOICEMAIL_PHRASES: tuple[str, ...] = (
    "leave a message",
    "leave your message",
    "after the tone",
    "after the beep",
    "at the tone",
    "record your message",
    "not available",
    "unavailable",
    "can't take your call",
    "cannot take your call",
    "can't come to the phone",
    "you've reached",
    "you have reached",
    "voicemail",
    "voice mail",
    "mailbox",
    "the number you have dialed",
    "the number you have called",
    "the person you are calling",
    "is not reachable",
    "switched off",
    "please try again later",
    "not in service",
)

# What someone says when the call reached the wrong person.
DEFAULT_WRONG_PERSON_PHRASES: tuple[str, ...] = (
    "wrong number",
    "you have the wrong",
    "you've got the wrong",
    "no one by that name",
    "nobody by that name",
    "no one here by that name",
    "there's no",
    "doesn't live here",
    "does not live here",
    "i don't know who that is",
    "i don't know anyone",
    "who are you looking for",
    "who is this for",
)


@dataclass(frozen=True)
class AudioSettings:
    """Everything the audio layer needs to know about one call, fixed at call start.

    Build it with :meth:`for_call` from the call context. Every field has a default,
    so ``AudioSettings()`` alone reproduces bot.py's behaviour on a browser call.
    """

    # --- Call identity (labels for logs and traces; internal ids only, never phone numbers)
    call_purpose: CallPurpose = "browser_test"
    transport: TransportKind = "webrtc"
    call_id: str | None = None
    user_first_name: str | None = None
    language: Literal["en"] = "en"  # English only for now

    # --- Sample rates. None = pick from the transport (Twilio 8000/8000, browser 16000/24000).
    audio_in_sample_rate: int | None = None
    audio_out_sample_rate: int | None = None

    # --- STT (AssemblyAI streaming)
    stt_model: str = "assemblyai-stt-3-7-realtime-agent"
    stt_mode: STTMode = "balanced"  # "min_latency" replies sooner, "max_accuracy" waits longer
    # Silence (ms) AssemblyAI needs before it may end a confident turn. None = server default.
    # Raise it (300-600) for hesitant or stressed speakers who pause mid-thought.
    min_turn_silence_ms: int | None = None
    # Longest silence (ms) before AssemblyAI ends a turn regardless. None = server default.
    max_turn_silence_ms: int | None = None
    end_of_turn_confidence_threshold: float | None = None
    # Words to bias recognition towards: the user's name, home area, contact names.
    keyterms: tuple[str, ...] = ()
    # AssemblyAI U3 Pro "voice focus": suppress background voices. None = off.
    voice_focus: Literal["near-field", "far-field"] | None = None
    # Seconds the aggregator waits for a stop signal before closing a turn itself.
    user_turn_stop_timeout_s: float = 5.0

    # --- TTS (AssemblyAI TTS)
    tts_model: str | None = None  # None = provider default
    tts_voice: str | None = None  # None = provider default (Montgomery)

    # --- Turn taking
    backchannels: frozenset[str] = DEFAULT_BACKCHANNELS
    interrupt_phrases: tuple[str, ...] = DEFAULT_INTERRUPT_PHRASES
    emergency_phrases: tuple[str, ...] = DEFAULT_EMERGENCY_PHRASES
    # A private code word the user chose. Hearing it is treated as an emergency.
    safe_word: str | None = None
    # Act on emergency words in partial transcripts (faster) or only finals (fewer false alarms).
    emergency_on_interim: bool = True
    # Ignore what sounds like the bot's own voice leaking back (speakerphone echo).
    echo_guard: bool = True
    echo_overlap_threshold: float = 0.8

    # --- Silence handling
    silence_prompt_after_s: float = 8.0  # quiet after the bot spoke -> "are you there?"
    max_silence_prompts: int = 2  # prompts before the call is given up as no response
    silence_prompt_texts: tuple[str, ...] = (
        "Are you there?",
        "I can't hear you. If you can't talk, that's okay. Say anything, or I'll check on you another way.",
    )
    # Treat a caller who goes silent as a possible emergency (vs a plain missed call).
    silence_is_emergency: bool = False
    # Peak loudness (0-100 %) above which the line counts as live (someone's there, room noise).
    live_line_peak_pct: float = 2.0

    # --- Voicemail and wrong person
    voicemail_phrases: tuple[str, ...] = DEFAULT_VOICEMAIL_PHRASES
    wrong_person_phrases: tuple[str, ...] = DEFAULT_WRONG_PERSON_PHRASES
    # Only the first N seconds of speech are checked for a voicemail greeting.
    voicemail_window_s: float = 20.0

    # --- Greeting and goodbye
    greeting_mode: GreetingMode = "llm"
    greeting_instruction: str = "Greet the user briefly."
    greeting_text: str = "Hi, it's NightShift. Just checking in. Are you okay?"
    goodbye_text: str = "Okay. Take care. Goodbye."

    # --- Call limits
    max_call_duration_s: float = 600.0

    # --- Echo and noise
    noise_filter: NoiseFilter = "none"

    # --- Resilience
    stt_reconnect_on_error: bool = True
    # Say this if the voice provider fails and the call can't continue.
    failure_text: str = "Sorry, I'm having trouble hearing you. I'll call you back."

    # --- Observability
    trace_mic: bool = True  # one [MIC] line per second of audio

    def __post_init__(self) -> None:
        if self.max_silence_prompts < 0:
            raise ValueError("max_silence_prompts must be >= 0")
        if self.silence_prompt_after_s <= 0:
            raise ValueError("silence_prompt_after_s must be > 0")
        if self.min_turn_silence_ms is not None and not 0 <= self.min_turn_silence_ms <= 5000:
            raise ValueError("min_turn_silence_ms must be between 0 and 5000")
        if not 0 < self.echo_overlap_threshold <= 1:
            raise ValueError("echo_overlap_threshold must be in (0, 1]")
        for rate in (self.audio_in_sample_rate, self.audio_out_sample_rate):
            if rate is not None and rate not in (8000, 16000, 24000, 44100, 48000):
                raise ValueError(f"unsupported sample rate {rate}")
        if self.transport == "twilio" and (
            self.audio_in_sample_rate not in (None, 8000) or self.audio_out_sample_rate not in (None, 8000)
        ):
            raise ValueError("Twilio Media Streams carry 8 kHz audio only")

    # ----- derived values -----

    @property
    def in_rate(self) -> int:
        """Input sample rate the pipeline runs at."""
        if self.audio_in_sample_rate:
            return self.audio_in_sample_rate
        return 8000 if self.transport == "twilio" else 16000

    @property
    def out_rate(self) -> int:
        """Output sample rate the pipeline and TTS run at."""
        if self.audio_out_sample_rate:
            return self.audio_out_sample_rate
        return 8000 if self.transport == "twilio" else 24000

    @property
    def all_emergency_phrases(self) -> tuple[str, ...]:
        """Emergency phrases plus the user's safe word."""
        if self.safe_word and self.safe_word.strip():
            return self.emergency_phrases + (self.safe_word.strip().lower(),)
        return self.emergency_phrases

    # ----- construction -----

    @classmethod
    def for_call(cls, call_context: Mapping[str, Any] | None = None, **overrides: Any) -> "AudioSettings":
        """Build the settings for one call from the context layer's call context.

        Args:
            call_context: The call context. Keys read (all optional):
                ``call_type`` / ``call_purpose``: "checkin", "sos", "contact_alert", "browser_test".
                ``transport``: "webrtc" or "twilio".
                ``call_id`` (or ``call_sid``), ``user_first_name``, ``safe_word``,
                ``speech_profile``: "normal" or "hesitant".
                ``keyterms``: list of words to bias STT towards.
                ``audio``: a mapping of any ``AudioSettings`` field to override.
            **overrides: Final overrides, applied last (handy in tests).

        Unknown keys in ``audio`` raise ``ValueError`` so a typo isn't silently ignored.
        """
        ctx = dict(call_context or {})
        purpose = ctx.get("call_purpose") or ctx.get("call_type") or "browser_test"
        if purpose not in PURPOSE_PRESETS:
            raise ValueError(f"unknown call purpose {purpose!r}")
        profile = ctx.get("speech_profile") or "normal"
        if profile not in SPEECH_PROFILE_PRESETS:
            raise ValueError(f"unknown speech profile {profile!r}")

        values: dict[str, Any] = {"call_purpose": purpose}
        values.update(PURPOSE_PRESETS[purpose])
        values.update(SPEECH_PROFILE_PRESETS[profile])
        if purpose == "sos":
            # On an SOS call speed and the silence rule win over the speech profile,
            # but a hesitant caller still gets a little more room before the turn ends.
            values.update(PURPOSE_PRESETS["sos"])
            if profile == "hesitant":
                values["min_turn_silence_ms"] = 400
        for key in ("transport", "user_first_name", "safe_word"):
            if ctx.get(key):
                values[key] = ctx[key]
        if ctx.get("call_id") or ctx.get("call_sid"):
            values["call_id"] = ctx.get("call_id") or ctx.get("call_sid")
        if ctx.get("keyterms"):
            values["keyterms"] = tuple(ctx["keyterms"])
        if values.get("user_first_name") and values["user_first_name"] not in values.get("keyterms", ()):
            values["keyterms"] = tuple(values.get("keyterms", ())) + (values["user_first_name"],)

        audio = dict(ctx.get("audio") or {})
        audio.update(overrides)
        known = {f.name for f in fields(cls)}
        unknown = set(audio) - known
        if unknown:
            raise ValueError(f"unknown audio settings: {sorted(unknown)}")
        for key, value in audio.items():
            if key in {"backchannels"}:
                value = frozenset(value)
            elif isinstance(value, list):
                value = tuple(value)
            values[key] = value
        return cls(**values)

    def with_changes(self, **changes: Any) -> "AudioSettings":
        """Return a copy with some fields changed (settings are immutable during a call)."""
        return replace(self, **changes)

    def summary(self) -> dict[str, Any]:
        """Settings safe to log or attach to a trace (no safe word, no names)."""
        return {
            "call_purpose": self.call_purpose,
            "transport": self.transport,
            "in_rate": self.in_rate,
            "out_rate": self.out_rate,
            "stt_model": self.stt_model,
            "stt_mode": self.stt_mode,
            "min_turn_silence_ms": self.min_turn_silence_ms,
            "silence_prompt_after_s": self.silence_prompt_after_s,
            "max_silence_prompts": self.max_silence_prompts,
            "silence_is_emergency": self.silence_is_emergency,
            "greeting_mode": self.greeting_mode,
            "has_safe_word": bool(self.safe_word),
            "noise_filter": self.noise_filter,
        }


# Per call purpose. Values here are starting points to tune on real calls.
PURPOSE_PRESETS: dict[str, dict[str, Any]] = {
    "browser_test": {},
    "checkin": {
        "transport": "twilio",
        "min_turn_silence_ms": 300,
        "silence_prompt_after_s": 8.0,
        "max_silence_prompts": 2,
        "greeting_mode": "fixed",
        "greeting_text": "Hi, it's NightShift, checking in on your journey. Are you okay?",
        "max_call_duration_s": 300.0,
    },
    "sos": {
        "transport": "twilio",
        "stt_mode": "min_latency",
        "min_turn_silence_ms": 200,
        "silence_prompt_after_s": 5.0,
        "max_silence_prompts": 1,
        "silence_is_emergency": True,
        "greeting_mode": "fixed",
        "greeting_text": "This is NightShift. I'm here. Are you safe right now?",
        "max_call_duration_s": 900.0,
    },
    "contact_alert": {
        "transport": "twilio",
        "min_turn_silence_ms": 300,
        "silence_prompt_after_s": 6.0,
        "max_silence_prompts": 1,
        "greeting_mode": "fixed",
        "greeting_text": "Hello, this is NightShift, calling with an urgent safety alert.",
        "max_call_duration_s": 300.0,
    },
}

# Per speech style of the user, saved on their profile.
SPEECH_PROFILE_PRESETS: dict[str, dict[str, Any]] = {
    "normal": {},
    # Slow, hesitant or stressed speakers: wait longer before taking the turn.
    "hesitant": {
        "min_turn_silence_ms": 500,
        "stt_mode": "max_accuracy",
        "silence_prompt_after_s": 12.0,
    },
}
