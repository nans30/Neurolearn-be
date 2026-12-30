import asyncio
import json
import re
from collections.abc import AsyncIterator, Sequence
from functools import lru_cache

import httpx

from app.core.config import get_settings
from app.integrations.ai.base import LLMMessage, LLMProvider, LLMResponse

SOURCE_BLOCK_RE = re.compile(
    r"\[S(\d+)\]\s*([^\n]+)\n(.*?)(?=\n\[S\d+\]|\n</source_context>|$)",
    re.DOTALL,
)


def _approx_tokens(text: str) -> int:
    return max(1, int(len(text.split()) * 1.3))


class GroundedExtractiveLLMProvider(LLMProvider):
    """Offline source-grounded synthesis provider (0 extra RAM, zero fabricated citations).

    Extracts and structures answers strictly from <source_context> blocks attached to the prompt.
    Switch AI_LLM_PROVIDER to "openai", "gemini", or "anthropic" with a real API key for
    full frontier-model reasoning without changing any business service code.
    """

    def __init__(self, model_name: str = "local-grounded-v1") -> None:
        self.model_name = model_name

    def _synthesize(self, messages: Sequence[LLMMessage]) -> str:
        user_msg = ""
        for msg in reversed(messages):
            if msg.role == "user":
                user_msg = msg.content
                break

        sources = SOURCE_BLOCK_RE.findall(user_msg)
        question_match = re.search(
            r"<user_question>\s*(.*?)\s*</user_question>",
            user_msg,
            re.DOTALL,
        )
        question = question_match.group(1).strip() if question_match else user_msg[:240].strip()

        mode_match = re.search(r"<tutor_mode>(.*?)</tutor_mode>", user_msg)
        mode = mode_match.group(1).strip() if mode_match else "standard"

        if not sources:
            return (
                "I could not find supporting evidence in your current workspace documents "
                f'for "{question}".\n\n'
                "Upload relevant study materials or switch to a workspace that contains "
                "sources covering this topic so I can give you a verified, cited answer."
            )

        intro_map = {
            "step_by_step": (
                "Here is a step-by-step breakdown grounded directly in your workspace sources:"
            ),
            "eli5": "Here is a plain-language explanation built directly from your study sources:",
            "socratic": (
                "Based on your uploaded sources, let us examine the core evidence together:"
            ),
            "compare": (
                "Here is a structured comparison using the relevant passages from your sources:"
            ),
            "standard": "Based on your workspace knowledge base, here is what your sources state:",
        }
        lines: list[str] = [intro_map.get(mode, intro_map["standard"]), ""]

        for idx, (src_num, header, body) in enumerate(sources[:4], start=1):
            clean_body = " ".join(body.strip().split())
            excerpt = clean_body[:420] + ("..." if len(clean_body) > 420 else "")
            if mode == "step_by_step":
                lines.append(f"**Step {idx} — {header.strip()}** [S{src_num}]")
                lines.append(excerpt)
            else:
                lines.append(f"- **{header.strip()}** [S{src_num}]: {excerpt}")
            lines.append("")

        if mode == "socratic":
            lines.append(
                "**Check your understanding:** How would you explain the connection between "
                f"these points in your own words to answer \"{question}\"?"
            )
        else:
            lines.append(
                "_Generated using local grounded synthesis. Configure `AI_LLM_PROVIDER` "
                "(`openai`, `gemini`, or `anthropic`) with an API key in `.env` for "
                "deeper multi-step LLM synthesis._"
            )
        return "\n".join(lines).strip()

    async def generate(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        _ = (temperature, max_tokens)
        content = self._synthesize(messages)
        prompt_tokens = sum(_approx_tokens(m.content) for m in messages)
        return LLMResponse(
            content=content,
            model=model or self.model_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=_approx_tokens(content),
        )

    async def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        _ = (model, temperature, max_tokens)
        content = self._synthesize(messages)
        tokens = re.findall(r"\S+\s*", content)
        batch_size = 4
        for idx in range(0, len(tokens), batch_size):
            yield "".join(tokens[idx : idx + batch_size])
            await asyncio.sleep(0.01)


class OpenAILLMProvider(LLMProvider):
    """OpenAI Chat Completions provider supporting both sync JSON and SSE streaming."""

    def __init__(self, *, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model_name = model

    async def generate(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        target_model = model or self.model_name
        payload: dict[str, object] = {
            "model": target_model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            body = resp.json()
            choice = body["choices"][0]["message"]["content"] or ""
            usage = body.get("usage") or {}
            return LLMResponse(
                content=choice,
                model=target_model,
                prompt_tokens=int(usage.get("prompt_tokens", 0)),
                completion_tokens=int(usage.get("completion_tokens", 0)),
                raw=body,
            )

    async def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        target_model = model or self.model_name
        payload: dict[str, object] = {
            "model": target_model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "stream": True,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        async with (
            httpx.AsyncClient(timeout=90.0) as client,
            client.stream(
                "POST",
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            ) as resp,
        ):
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                delta = chunk["choices"][0].get("delta", {}).get("content")
                if delta:
                    yield str(delta)


class GeminiLLMProvider(LLMProvider):
    """Google Gemini REST provider supporting standard generation and SSE streaming."""

    def __init__(self, *, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model_name = model

    def _build_body(
        self,
        messages: Sequence[LLMMessage],
        temperature: float,
        max_tokens: int | None,
    ) -> dict[str, object]:
        system_parts = [m.content for m in messages if m.role == "system"]
        contents = [
            {
                "role": "model" if m.role == "assistant" else "user",
                "parts": [{"text": m.content}],
            }
            for m in messages
            if m.role != "system"
        ]
        gen_cfg: dict[str, object] = {"temperature": temperature}
        if max_tokens is not None:
            gen_cfg["maxOutputTokens"] = max_tokens

        body: dict[str, object] = {"contents": contents, "generationConfig": gen_cfg}
        if system_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        return body

    async def generate(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        target_model = model or self.model_name
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{target_model}:generateContent?key={self.api_key}"
        )
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                url,
                json=self._build_body(messages, temperature, max_tokens),
            )
            resp.raise_for_status()
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(str(p.get("text", "")) for p in parts)
            usage = data.get("usageMetadata") or {}
            return LLMResponse(
                content=text,
                model=target_model,
                prompt_tokens=int(usage.get("promptTokenCount", 0)),
                completion_tokens=int(usage.get("candidatesTokenCount", 0)),
                raw=data,
            )

    async def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        target_model = model or self.model_name
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{target_model}:streamGenerateContent?alt=sse&key={self.api_key}"
        )
        async with (
            httpx.AsyncClient(timeout=90.0) as client,
            client.stream(
                "POST",
                url,
                json=self._build_body(messages, temperature, max_tokens),
            ) as resp,
        ):
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                payload = json.loads(line[6:].strip())
                candidates = payload.get("candidates") or []
                if not candidates:
                    continue
                for part in candidates[0].get("content", {}).get("parts", []):
                    if part.get("text"):
                        yield str(part["text"])


class AnthropicLLMProvider(LLMProvider):
    """Anthropic Messages API provider supporting standard and SSE streaming."""

    def __init__(self, *, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model_name = model

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    async def generate(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        target_model = model or self.model_name
        system_text = "\n\n".join(m.content for m in messages if m.role == "system")
        chat_msgs = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
        payload: dict[str, object] = {
            "model": target_model,
            "max_tokens": max_tokens or 1500,
            "temperature": temperature,
            "messages": chat_msgs,
        }
        if system_text:
            payload["system"] = system_text

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            text = "".join(
                str(b.get("text", "")) for b in data.get("content", []) if b.get("type") == "text"
            )
            usage = data.get("usage") or {}
            return LLMResponse(
                content=text,
                model=target_model,
                prompt_tokens=int(usage.get("input_tokens", 0)),
                completion_tokens=int(usage.get("output_tokens", 0)),
                raw=data,
            )

    async def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        target_model = model or self.model_name
        system_text = "\n\n".join(m.content for m in messages if m.role == "system")
        chat_msgs = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
        payload: dict[str, object] = {
            "model": target_model,
            "max_tokens": max_tokens or 1500,
            "temperature": temperature,
            "messages": chat_msgs,
            "stream": True,
        }
        if system_text:
            payload["system"] = system_text

        async with (
            httpx.AsyncClient(timeout=90.0) as client,
            client.stream(
                "POST",
                "https://api.anthropic.com/v1/messages",
                headers=self._headers(),
                json=payload,
            ) as resp,
        ):
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:].strip())
                if event.get("type") == "content_block_delta":
                    delta = event.get("delta", {}).get("text")
                    if delta:
                        yield str(delta)


@lru_cache(maxsize=1)
def get_llm_provider() -> LLMProvider:
    settings = get_settings()
    provider = settings.AI_LLM_PROVIDER

    if provider == "openai":
        if not settings.OPENAI_API_KEY:
            raise RuntimeError("AI_LLM_PROVIDER=openai requires OPENAI_API_KEY.")
        return OpenAILLMProvider(api_key=settings.OPENAI_API_KEY, model=settings.AI_LLM_MODEL)

    if provider == "gemini":
        if not settings.GEMINI_API_KEY:
            raise RuntimeError("AI_LLM_PROVIDER=gemini requires GEMINI_API_KEY.")
        return GeminiLLMProvider(api_key=settings.GEMINI_API_KEY, model=settings.AI_LLM_MODEL)

    if provider == "anthropic":
        if not settings.ANTHROPIC_API_KEY:
            raise RuntimeError("AI_LLM_PROVIDER=anthropic requires ANTHROPIC_API_KEY.")
        return AnthropicLLMProvider(
            api_key=settings.ANTHROPIC_API_KEY,
            model=settings.AI_LLM_MODEL,
        )

    return GroundedExtractiveLLMProvider(model_name=settings.AI_LLM_MODEL)
