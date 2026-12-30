from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class LLMMessage:
    role: str
    content: str


@dataclass(slots=True)
class LLMResponse:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    raw: dict[str, Any] | None = None


class LLMProvider(ABC):
    @abstractmethod
    async def generate(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        raise NotImplementedError

    @abstractmethod
    def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        raise NotImplementedError


class EmbeddingProvider(ABC):
    @abstractmethod
    async def embed_texts(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]:
        raise NotImplementedError


class STTProvider(ABC):
    @abstractmethod
    async def transcribe(self, audio_bytes: bytes, *, mime_type: str) -> str:
        raise NotImplementedError


class TTSProvider(ABC):
    @abstractmethod
    async def synthesize(self, text: str, *, voice: str | None = None) -> bytes:
        raise NotImplementedError


class OCRProvider(ABC):
    @abstractmethod
    async def extract_text(self, image_bytes: bytes, *, mime_type: str) -> str:
        raise NotImplementedError
