"""Gemini API client for ATLAS reasoning, planning, verification, and synthesis."""

from __future__ import annotations

import json
import re
from typing import Any

import requests


class LLMError(Exception):
    """Base exception for Gemini API failures."""


class LLMAuthError(LLMError):
    """Raised when GEMINI_API_KEY is missing or rejected."""


class LLMRateLimitError(LLMError):
    """Raised when Gemini API quota or rate limits are exceeded."""


class LLMNetworkError(LLMError):
    """Raised on network or timeout errors communicating with Gemini."""


class LLMInvalidResponseError(LLMError):
    """Raised when Gemini returns an empty, blocked, or unparseable response."""


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract and parse a JSON object from raw model output."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise LLMInvalidResponseError("Model returned an empty response.")

    # Strip markdown code fences if present.
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Fallback: locate the outermost JSON object boundaries.
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        candidate = cleaned[start : end + 1]
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise LLMInvalidResponseError(
                f"Model returned invalid JSON: {exc}"
            ) from exc

    raise LLMInvalidResponseError("Model response did not contain a valid JSON object.")


class GeminiClient:
    """HTTP client for the Google Gemini generateContent REST API."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
    DEFAULT_FALLBACK_MODELS = (
        "gemini-3.5-flash-lite",
        "gemini-3-flash-preview",
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
    )

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        timeout: int = 35,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = (model or "gemini-3.5-flash-lite").strip()
        self.timeout = timeout

    def _candidate_models(self) -> list[str]:
        ordered = [self.model]
        for fallback in self.DEFAULT_FALLBACK_MODELS:
            if fallback not in ordered:
                ordered.append(fallback)
        return ordered

    def _post_generate(
        self,
        model_name: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        url = f"{self.BASE_URL}/{model_name}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }
        try:
            response = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise LLMNetworkError(
                f"Gemini API request timed out after {self.timeout}s."
            ) from exc
        except requests.RequestException as exc:
            raise LLMNetworkError(
                f"Network error contacting Gemini API: {exc}"
            ) from exc

        if response.status_code in (401, 403):
            raise LLMAuthError(
                "Gemini API key is invalid or lacks permission. Please verify GEMINI_API_KEY."
            )
        if response.status_code == 429:
            raise LLMRateLimitError(
                "Gemini API rate limit or quota exceeded. Please wait a moment and try again."
            )
        if response.status_code == 404:
            raise FileNotFoundError(
                f"Gemini model '{model_name}' is unavailable (404)."
            )
        if response.status_code >= 400:
            raise LLMError(
                f"Gemini API returned error {response.status_code}: {response.text[:300]}"
            )

        try:
            return response.json()
        except ValueError as exc:
            raise LLMInvalidResponseError("Gemini API returned non-JSON HTTP payload.") from exc

    def generate_text(
        self,
        prompt: str,
        system_instruction: str | None = None,
        temperature: float = 0.2,
        max_output_tokens: int = 2048,
        json_mode: bool = False,
    ) -> str:
        """Generate text (or JSON string in json_mode) from Gemini."""
        if not self.api_key:
            raise LLMAuthError(
                "GEMINI_API_KEY is not configured. Add it to your backend .env file."
            )

        generation_config: dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
        }
        if json_mode:
            generation_config["responseMimeType"] = "application/json"

        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": generation_config,
        }
        if system_instruction:
            payload["systemInstruction"] = {
                "parts": [{"text": system_instruction}]
            }

        data: dict[str, Any] | None = None
        last_404: Exception | None = None
        for model_name in self._candidate_models():
            try:
                data = self._post_generate(model_name, payload)
                # Cache working fallback model for subsequent calls in this session.
                self.model = model_name
                break
            except FileNotFoundError as exc:
                last_404 = exc
                continue

        if data is None:
            raise LLMError(str(last_404 or "No configured Gemini model succeeded."))

        candidates = data.get("candidates") or []
        if not candidates:
            prompt_feedback = data.get("promptFeedback") or {}
            block_reason = prompt_feedback.get("blockReason")
            if block_reason:
                raise LLMInvalidResponseError(
                    f"Gemini blocked the response ({block_reason})."
                )
            raise LLMInvalidResponseError("Gemini returned no candidate responses.")

        parts = (candidates[0].get("content") or {}).get("parts") or []
        texts = [str(p.get("text", "")) for p in parts if p.get("text") is not None]
        combined = "".join(texts).strip()
        if not combined:
            raise LLMInvalidResponseError("Gemini candidate contained empty text.")
        return combined

    def generate_json(
        self,
        prompt: str,
        system_instruction: str | None = None,
        temperature: float = 0.1,
        max_output_tokens: int = 2048,
    ) -> dict[str, Any]:
        """Generate and parse a structured JSON object from Gemini."""
        raw = self.generate_text(
            prompt=prompt,
            system_instruction=system_instruction,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            json_mode=True,
        )
        return extract_json_object(raw)
