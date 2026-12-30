"""Speech-to-Text (STT) and Text-to-Speech (TTS) provider abstraction.

Defaults to `local_browser`, which pairs cleanly with the browser Web Speech API
(zero cloud cost / zero API keys needed locally) while keeping a clean provider
boundary so `openai` Whisper/TTS can be enabled purely via environment variables.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.core.config import get_settings
from app.core.exceptions import ServiceUnavailableError


@dataclass(slots=True)
class SpeechCapabilityInfo:
    stt_provider: str
    tts_provider: str
    server_audio_enabled: bool
    browser_web_speech_recommended: bool
    note: str


class SpeechProvider(ABC):
    @abstractmethod
    def capability_info(self) -> SpeechCapabilityInfo: ...


class LocalBrowserSpeechProvider(SpeechProvider):
    def capability_info(self) -> SpeechCapabilityInfo:
        return SpeechCapabilityInfo(
            stt_provider="local_browser",
            tts_provider="local_browser",
            server_audio_enabled=False,
            browser_web_speech_recommended=True,
            note=(
                "Using lightweight browser Web Speech API for voice input/output. "
                "Set AI_STT_PROVIDER=openai, AI_TTS_PROVIDER=openai, and OPENAI_API_KEY "
                "for server-side Whisper/TTS."
            ),
        )


class OpenAISpeechProvider(SpeechProvider):
    def __init__(self, api_key: str | None) -> None:
        if not api_key:
            raise ServiceUnavailableError(
                "OpenAI speech provider requires OPENAI_API_KEY to be configured.",
                code="SPEECH_PROVIDER_NOT_CONFIGURED",
            )
        self.api_key = api_key

    def capability_info(self) -> SpeechCapabilityInfo:
        return SpeechCapabilityInfo(
            stt_provider="openai",
            tts_provider="openai",
            server_audio_enabled=True,
            browser_web_speech_recommended=False,
            note="OpenAI Whisper STT and TTS configured.",
        )


def get_speech_provider() -> SpeechProvider:
    settings = get_settings()
    if settings.AI_STT_PROVIDER == "openai" or settings.AI_TTS_PROVIDER == "openai":
        return OpenAISpeechProvider(settings.OPENAI_API_KEY)
    return LocalBrowserSpeechProvider()
