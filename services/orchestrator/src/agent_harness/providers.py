import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, ROUND_CEILING
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from .context import SYSTEM_PROMPT
from .models import LEVELS, Completion, Generation, Model, Usage

OPENAI_URL = "https://api.openai.com/v1/responses"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
API_KEYS = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}
QUOTA_CODES = {
    "insufficient_quota", "credit_balance_exhausted", "organization_usage_limit_exceeded",
    "subscription_sharing_usage_limit_exceeded",
}
TEMPORARY_CODES = {"subscription_sharing_usage_unavailable", "subscription_sharing_user_unavailable"}


@dataclass
class ProviderFailure(Exception):
    reason: str
    retryable: bool = False
    uncertain: bool = False
    retry_after: int = 0
    limits: list[dict] = field(default_factory=list)


def micros(amount: Any) -> int:
    value = Decimal(str(amount)) * 1_000_000
    if not value.is_finite() or value < 0 or value > 10**12:
        raise ValueError("Invalid usage cost")
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def reset_seconds(value: str, now: int) -> int | None:
    try:
        if value.isdecimal():
            return int(value)
        if re.fullmatch(r"(?:\d+(?:\.\d+)?(?:ms|s|m|h|d))+", value):
            units = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
            seconds = sum(float(n) * units[unit] for n, unit in re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)", value))
            return math.ceil(seconds)
        try:
            timestamp = datetime.fromisoformat(value)
        except ValueError:
            timestamp = parsedate_to_datetime(value)
        return max(0, int(timestamp.replace(tzinfo=timestamp.tzinfo or UTC).timestamp()) - now)
    except (OverflowError, ValueError):
        return None


def live_limits(headers: httpx.Headers, now: int) -> list[dict]:
    result = []
    for prefix, units in (
        ("x-ratelimit", ("requests", "tokens", "project-tokens")),
        ("anthropic-ratelimit", ("requests", "tokens", "input-tokens", "output-tokens")),
    ):
        for unit in units:
            def header(kind: str) -> str:
                name = f"{prefix}-{kind}-{unit}" if prefix == "x-ratelimit" else f"{prefix}-{unit}-{kind}"
                return headers.get(name, "")

            limit, remaining = header("limit"), header("remaining")
            if limit.isdecimal() and remaining.isdecimal():
                wait = reset_seconds(header("reset"), now)
                result.append({
                    "source": "live", "kind": unit, "limit": int(limit), "remaining": int(remaining),
                    "reset_at": now + wait if wait is not None else None,
                })
    return result


def _failure(response: httpx.Response, error: dict, now: int) -> ProviderFailure:
    limits = live_limits(response.headers, now)
    wait = reset_seconds(response.headers.get("retry-after", ""), now) or 0
    code = error.get("code")
    metadata = error.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    code = code if isinstance(code, (str, int)) else None
    if code in QUOTA_CODES or response.status_code == 402 or metadata.get("limit_source") == "openrouter_key_limit":
        return ProviderFailure("provider_quota", wait > 0, False, wait, limits)
    if response.status_code in (429, 503, 529) or code in TEMPORARY_CODES:
        waits = [limit["reset_at"] - now for limit in limits if limit["remaining"] == 0 and limit["reset_at"]]
        return ProviderFailure("provider_rate_limit", True, False, max([wait, *waits]), limits)
    if response.status_code in (401, 403):
        return ProviderFailure("provider_auth_or_access", limits=limits)
    return ProviderFailure("provider_request_failed", uncertain=response.status_code >= 500, limits=limits)


class ProviderClient:
    def __init__(self, http: httpx.Client, options: dict[str, str | None],
                 stored_key: Callable[[str], str | None] | None = None) -> None:
        self.http = http
        self.options = options
        self.stored_key = stored_key
        self.ollama_url = options.get("OLLAMA_BASE_URL") or "http://127.0.0.1:11434"
        url = urlsplit(self.ollama_url)
        if (url.scheme not in ("http", "https") or url.hostname not in ("127.0.0.1", "::1", "localhost")
                or url.username or url.password or url.query or url.fragment or url.path not in ("", "/")):
            raise ValueError("OLLAMA_BASE_URL must be a loopback server origin.")
        self.ollama_url = self.ollama_url.rstrip("/")

    def _key(self, provider: str) -> str | None:
        if provider not in API_KEYS:
            return None
        key = self.options.get(API_KEYS[provider])
        return key or (self.stored_key(provider) if self.stored_key else None)

    def available(self, model: Model) -> bool:
        try:
            return model.provider == "ollama" or bool(self._key(model.provider))
        except ProviderFailure:
            return False

    def _request(self, model: Model, request: Generation, output: int, token: str | None):
        provider = model.provider
        key = token or self._key(provider)
        if provider != "ollama" and not key:
            raise ProviderFailure("provider_not_connected")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        instructions = SYSTEM_PROMPT
        messages = [
            {"role": item.role if item.role != "tool" else "user",
             "content": item.content if item.role != "tool" else f"Tool output:\n{item.content}"}
            for item in request.messages
        ]
        if request.summary:
            messages.insert(0, {"role": "user", "content": f"Earlier context extract:\n{request.summary}"})
        body: dict = {"model": model.model}
        effort = model.effort(request.thinking)
        thinking = model.thinking
        if provider in ("openai", "chatgpt"):
            body.update(input=messages, instructions=instructions, store=False)
            if provider == "chatgpt":
                body["stream"] = True
            else:
                body["max_output_tokens"] = output
            if thinking == "levels":
                body["reasoning"] = {"effort": effort}
            return OPENAI_URL, headers, body
        if provider == "anthropic":
            body.update(messages=messages, system=instructions, max_tokens=output)
            if thinking == "levels":
                body.update(thinking={"type": "adaptive"}, output_config={"effort": "low" if effort == "minimal" else effort})
            return "https://api.anthropic.com/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, body
        if provider == "gemini":
            config: dict = {"maxOutputTokens": output}
            if thinking == "levels":
                config["thinkingConfig"] = {"thinkingLevel": effort.upper()}
            elif thinking == "budget":
                config["thinkingConfig"] = {"thinkingBudget": int(output * (0, .15, .35, .6, .85)[LEVELS.index(effort)])}
            body = {
                "systemInstruction": {"parts": [{"text": instructions}]},
                "contents": [
                    {"role": "model" if item["role"] == "assistant" else "user", "parts": [{"text": item["content"]}]}
                    for item in messages
                ],
                "generationConfig": config,
            }
            name = quote(model.model.removeprefix("models/"), safe="")
            return f"https://generativelanguage.googleapis.com/v1beta/models/{name}:generateContent", {"x-goog-api-key": key}, body
        messages.insert(0, {"role": "system", "content": instructions})
        body.update(messages=messages, stream=False)
        if provider == "openrouter":
            routing: dict = {"allow_fallbacks": False, "require_parameters": True}
            if model.input_price is not None and model.output_price is not None:
                routing["max_price"] = {"prompt": float(model.input_price), "completion": float(model.output_price), "request": 0}
            body.update(max_tokens=output, provider=routing)
            if thinking == "levels":
                body["reasoning"] = {"effort": effort, "exclude": True}
            return f"{OPENROUTER_URL}/chat/completions", headers, body
        body["options"] = {"num_predict": output, "num_ctx": model.input_bound}
        if thinking == "toggle":
            body["think"] = effort != "minimal"
        elif thinking == "levels":
            body["think"] = ("low", "low", "medium", "high", "high")[LEVELS.index(effort)]
        return f"{self.ollama_url}/api/chat", {}, body

    def generate(self, model: Model, request: Generation, output: int, now: int, token: str | None = None):
        url, headers, body = self._request(model, request, output, token)
        if model.provider == "openai":
            self._check_openai_input(model, headers, body, now)
        observed: list[dict] = []
        try:
            with self.http.stream("POST", url, headers=headers, json=body) as response:
                observed = live_limits(response.headers, now)
                if response.is_error:
                    response.read()
                    try:
                        error = response.json().get("error", {})
                    except ValueError:
                        error = {}
                    raise _failure(response, error if isinstance(error, dict) else {}, now)
                if model.provider == "chatgpt":
                    data = self._read_responses_stream(response, now)
                else:
                    response.read()
                    data = response.json()
                if isinstance(data.get("error"), dict):
                    raise _failure(response, data["error"], now)
                return self._completion(model, data), observed
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ProviderFailure("provider_unreachable", retryable=True) from exc
        except (httpx.HTTPError, ArithmeticError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            raise ProviderFailure("provider_result_uncertain", uncertain=True, limits=observed) from exc

    def _check_openai_input(self, model: Model, headers: dict, body: dict, now: int) -> None:
        count_body = {key: value for key, value in body.items() if key not in ("store", "max_output_tokens")}
        try:
            response = self.http.post(f"{OPENAI_URL}/input_tokens", headers=headers, json=count_body)
            try:
                data = response.json()
            except ValueError:
                data = {}
            if response.is_error:
                error = data.get("error")
                failure = _failure(response, error if isinstance(error, dict) else {}, now)
                failure.uncertain = False
                raise failure
            count = data["input_tokens"]
            if type(count) is not int or count < 0:
                raise ValueError("Invalid input count")
        except httpx.HTTPError as exc:
            raise ProviderFailure("input_count_unavailable", retryable=True) from exc
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProviderFailure("input_count_unavailable") from exc
        if count > model.input_bound:
            raise ProviderFailure("input_exceeds_bound", limits=live_limits(response.headers, now))

    def _read_responses_stream(self, response: httpx.Response, now: int) -> dict:
        """Use terminal SSE data so an interrupted response cannot be marked complete."""
        data_lines = []
        for line in response.iter_lines():
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif line == "" and data_lines:
                event = json.loads("\n".join(data_lines))
                data_lines.clear()
                kind = event.get("type")
                if kind in ("response.completed", "response.incomplete"):
                    return event["response"]
                if kind in ("response.failed", "error"):
                    error = event.get("response", {}).get("error") or event.get("error") or event
                    raise _failure(response, error, now)
        raise ValueError("Missing terminal event")

    def _completion(self, model: Model, data: dict) -> Completion:
        provider = model.provider
        price = None
        if provider in ("openai", "chatgpt"):
            usage = data["usage"]
            text = "".join(
                part["text"] for item in data["output"] if item["type"] == "message"
                for part in item["content"] if part["type"] == "output_text"
            )
            inputs, outputs, finish = usage["input_tokens"], usage["output_tokens"], data["status"]
        elif provider == "anthropic":
            usage = data["usage"]
            text = "".join(part["text"] for part in data["content"] if part["type"] == "text")
            inputs = usage["input_tokens"] + usage.get("cache_creation_input_tokens", 0) + usage.get("cache_read_input_tokens", 0)
            outputs, finish = usage["output_tokens"], data["stop_reason"]
        elif provider == "gemini":
            usage = data["usageMetadata"]
            candidates = data.get("candidates") or [{}]
            candidate = candidates[0]
            text = "".join(part.get("text", "") for part in candidate.get("content", {}).get("parts", []) if not part.get("thought"))
            inputs = usage["promptTokenCount"]
            outputs = usage["totalTokenCount"] - inputs
            finish = candidate.get("finishReason", "blocked")
        elif provider == "openrouter":
            usage = data["usage"]
            choice = data["choices"][0]
            text, finish = choice["message"].get("content") or "", choice["finish_reason"]
            inputs, outputs = usage["prompt_tokens"], usage["completion_tokens"]
            if usage.get("cost") is not None:
                price = micros(usage["cost"])
        else:
            text, finish = data["message"]["content"], data.get("done_reason", "stop")
            inputs, outputs = data.get("prompt_eval_count", 0), data.get("eval_count", 0)
        return Completion(text=text, finish_reason=finish, usage=Usage(
            input_tokens=inputs, output_tokens=outputs,
            cost_usd_micros=price if price is not None else model.cost(inputs, outputs),
        ))

    def weekly_openrouter(self) -> dict | None:
        try:
            key = self._key("openrouter")
            if not key:
                return None
            response = self.http.get(f"{OPENROUTER_URL}/key", headers={"Authorization": f"Bearer {key}"})
            response.raise_for_status()
            data = response.json()["data"]
            if data.get("limit_reset") != "weekly" or data.get("limit") is None:
                return None
            limit, remaining = micros(data["limit"]), micros(data["limit_remaining"])
            return {
                "source": "live", "window": "7d", "basis": "provider_week",
                "used_usd_micros": max(0, limit - remaining), "limit_usd_micros": limit,
            }
        except (ProviderFailure, httpx.HTTPError, ArithmeticError, KeyError, TypeError, ValueError):
            return None
