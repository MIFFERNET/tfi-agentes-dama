from __future__ import annotations

import os
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class GenerationResult:
    text: str
    model: str
    latency_ms: float
    input_tokens: int
    output_tokens: int


class GeminiClient:
    """Adaptador del SDK de Gemini siguiendo el cliente incremental de C1."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        api_key = api_key or os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("Falta GEMINI_API_KEY. Configurala en el archivo .env.")
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise RuntimeError(
                "Falta instalar google-genai. Ejecutá: python -m pip install -r requirements.txt"
            ) from exc

        self._types = types
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        self.client = genai.Client(api_key=api_key)

    def generate_json(self, prompt: str, *, system_instruction: str) -> GenerationResult:
        if not prompt.strip():
            raise ValueError("El prompt no puede estar vacío")
        started = time.perf_counter()
        response = self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=self._types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=1800,
                response_mime_type="application/json",
                system_instruction=system_instruction,
            ),
        )
        text = response.text or ""
        if not text.strip():
            raise RuntimeError("Gemini devolvió una respuesta vacía")
        usage = getattr(response, "usage_metadata", None)
        return GenerationResult(
            text=text,
            model=self.model,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            input_tokens=int(getattr(usage, "prompt_token_count", 0) or 0),
            output_tokens=int(getattr(usage, "candidates_token_count", 0) or 0),
        )
