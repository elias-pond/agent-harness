from decimal import Decimal, ROUND_CEILING
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

from .context import Message

Provider = Literal["openai", "chatgpt", "anthropic", "gemini", "openrouter", "ollama"]
Thinking = Literal["minimal", "low", "medium", "high", "xhigh"]
LEVELS = get_args(Thinking)
ModelId = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,159}$")]
Bound = Annotated[int, Field(ge=0, le=10**12)]
Price = Annotated[Decimal, Field(ge=0, le=10**6, allow_inf_nan=False)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: Provider
    model: ModelId
    # Use an upper bound on billable input for the exact model and API route.
    input_bound: int = Field(ge=1, le=10_000_000)
    output_limit: int = Field(default=1024, ge=16, le=128_000)
    input_price: Price | None = None
    output_price: Price | None = None
    thinking: Literal["default", "levels", "budget", "toggle"] = "default"
    efforts: tuple[Thinking, ...] = ()
    gauge_5h_tokens: Bound | None = None
    gauge_7d_tokens: Bound | None = None

    @model_validator(mode="after")
    def validate_thinking_mode(self) -> "Model":
        if self.thinking == "budget" and self.provider != "gemini":
            raise ValueError("Thinking budget mode is for Gemini models.")
        if self.thinking == "toggle" and self.provider != "ollama":
            raise ValueError("Thinking toggle mode is for Ollama models.")
        return self

    def effort(self, requested: Thinking) -> Thinking:
        supported = sorted(self.efforts or LEVELS, key=LEVELS.index)
        return next(
            (level for level in reversed(supported) if LEVELS.index(level) <= LEVELS.index(requested)),
            supported[0],
        )

    def cost(self, inputs: int, outputs: int) -> int | None:
        if self.provider == "ollama":
            return 0
        if self.provider == "chatgpt" or self.input_price is None or self.output_price is None:
            return None
        # USD per million tokens is numerically equivalent to microdollars per token.
        amount = self.input_price * inputs + self.output_price * outputs
        return int(amount.to_integral_value(rounding=ROUND_CEILING))


def load_models(options: dict[str, str | None]) -> dict[str, Model]:
    path = options.get("HARNESS_MODELS_FILE")
    models = TypeAdapter(dict[ModelId, Model]).validate_json(Path(path).read_bytes()) if path else {}
    if model := options.get("OLLAMA_MODEL"):
        if model.endswith("-cloud") or ":cloud" in model:
            raise ValueError("OLLAMA_MODEL must identify a local model.")
        models.setdefault("local", Model(provider="ollama", model=model, input_bound=8192))
    for model in models.values():
        if model.provider == "ollama" and (model.model.endswith("-cloud") or ":cloud" in model.model):
            raise ValueError("Ollama model aliases must identify local models.")
    return models


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tokens: Bound | None = 16_384
    usd_micros: Bound | None = 100_000


class Generation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[Message] = Field(min_length=1, max_length=8)
    summary: str = Field(default="", max_length=2048)
    thinking: Thinking = "low"
    max_output_tokens: int = Field(default=512, ge=16, le=128_000)
    approve_external: bool = False


class Usage(BaseModel):
    input_tokens: Bound
    output_tokens: Bound
    cost_usd_micros: Bound | None = None


class Completion(BaseModel):
    text: str
    usage: Usage
    finish_reason: str
