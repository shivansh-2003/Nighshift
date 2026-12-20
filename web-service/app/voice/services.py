"""STT / LLM / TTS factories. STT_PROVIDER and TTS_PROVIDER pick the provider; no code changes needed."""

from typing import get_args

from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transcriptions.language import Language

from app.core.config import settings
from app.schemas import Lang

# Adding a language: extend Lang in app/schemas.py and both maps here.
LANGUAGES = {"en": Language.EN_IN, "hi": Language.HI_IN}
LANGUAGE_NAMES = {"en": "English", "hi": "Hindi"}  # how the prompt names the reply language
assert set(LANGUAGES) == set(LANGUAGE_NAMES) == set(get_args(Lang))
SARVAM_TTS_MODEL = "bulbul:v4-flash"  # set explicitly: Pipecat defaults to bulbul:v3


def language_for(code: str) -> Language:
    return LANGUAGES[code]


def make_llm() -> OpenAILLMService:
    # gpt-6-luna only supports tool calling on Chat Completions with reasoning_effort="none";
    # Settings.extra is merged into every request (verified in tests/test_voice.py).
    return OpenAILLMService(
        api_key=settings.openai_api_key,
        settings=OpenAILLMService.Settings(
            model=settings.openai_model,
            temperature=0.3,
            extra={"reasoning_effort": settings.openai_reasoning_effort},
        ),
    )


def make_stt(language: str):  # noqa: ANN201 - each provider returns its own STTService subclass
    match settings.stt_provider:
        case "sarvam":
            from pipecat.services.sarvam.stt import SarvamRealtimeSTTService

            # language=None auto-detects per utterance; codemix keeps Hinglish in one transcript.
            return SarvamRealtimeSTTService(
                api_key=settings.sarvam_api_key,
                settings=SarvamRealtimeSTTService.Settings(model="saaras:v4", mode="codemix", language=None),
            )
        case "assemblyai":
            from pipecat.services.assemblyai.stt import AssemblyAISTTService

            # Declaring both keeps Hinglish code-switching in one transcript, the traveller's first.
            primary = language_for(language)
            others = [lang for lang in LANGUAGES.values() if lang != primary]
            return AssemblyAISTTService(
                api_key=settings.assemblyai_api_key,
                settings=AssemblyAISTTService.Settings(language_codes=[primary, *others]),
            )
        case "elevenlabs":
            from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService

            return ElevenLabsRealtimeSTTService(api_key=settings.elevenlabs_api_key)
        case "smallest":
            from pipecat.services.smallest.stt import SmallestSTTService

            return SmallestSTTService(
                api_key=settings.smallest_api_key,
                settings=SmallestSTTService.Settings(language=language_for(language)),
            )
    raise ValueError(f"Unknown STT_PROVIDER {settings.stt_provider!r}")


def make_tts(language: str):  # noqa: ANN201
    lang = language_for(language)
    match settings.tts_provider:
        case "sarvam":
            from pipecat.services.sarvam.tts import SarvamTTSService

            return SarvamTTSService(
                api_key=settings.sarvam_api_key,
                settings=SarvamTTSService.Settings(model=SARVAM_TTS_MODEL, language=lang),
            )
        case "assemblyai":
            from pipecat.services.assemblyai.tts import AssemblyAITTSService

            return AssemblyAITTSService(api_key=settings.assemblyai_api_key)
        case "elevenlabs":
            from pipecat.services.elevenlabs.tts import ElevenLabsTTSService

            return ElevenLabsTTSService(
                api_key=settings.elevenlabs_api_key,
                settings=ElevenLabsTTSService.Settings(voice=settings.elevenlabs_voice_id, language=lang),
            )
        case "smallest":
            from pipecat.services.smallest.tts import SmallestTTSService

            return SmallestTTSService(
                api_key=settings.smallest_api_key, settings=SmallestTTSService.Settings(language=lang)
            )
    raise ValueError(f"Unknown TTS_PROVIDER {settings.tts_provider!r}")
