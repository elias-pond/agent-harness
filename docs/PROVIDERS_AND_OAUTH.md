# Providers and OAuth

Start the local API using the Windows steps in [README.md](../README.md). Use its [interactive API docs](http://127.0.0.1:8765/docs) to create an agent, create a task for that agent, submit an inference job, and run it.

## Connect a model

1. Copy `.env.example` to `.env` at the repository root. Create `.agent-harness/models.json` using the catalog format below and set `HARNESS_MODELS_FILE=.agent-harness/models.json`.
2. Choose the exact provider model ID and verify its input bound, output limit, and prices. Set the corresponding environment variable in the ignored `.env`, then restart the API.
3. Inspect `GET /providers` or the desktop model selector. Approve each external provider request when starting a job.

| Adapter | Setup |
| --- | --- |
| OpenAI API | Create an API key in the [OpenAI developer platform](https://platform.openai.com/api-keys), set `OPENAI_API_KEY`, and add a catalog entry with `provider: "openai"`. |
| ChatGPT | Use `provider: "chatgpt"` and the sign-in steps below. This is a separate connection from an OpenAI API key. |
| Anthropic | Create a key in the [Claude Console](https://console.anthropic.com/), set `ANTHROPIC_API_KEY`, and use `provider: "anthropic"`. |
| Gemini | Create a key in [Google AI Studio](https://aistudio.google.com/app/apikey), set `GEMINI_API_KEY`, and use `provider: "gemini"`. |
| OpenRouter | Create a key in [OpenRouter](https://openrouter.ai/settings/keys), set `OPENROUTER_API_KEY`, and use `provider: "openrouter"` with the routed model ID. |
| Ollama | Install and start [Ollama](https://ollama.com/download), pull a local model, and set `OLLAMA_MODEL` to its name. The default endpoint is `http://127.0.0.1:11434`. |

For a local Ollama installation, set `OLLAMA_MODEL` in the ignored `.env` to a model already available in Ollama. Restart the API and select the `local` connection. Ollama must be listening on a loopback address. See the [Ollama chat API](https://docs.ollama.com/api/chat).

For API-key providers, use `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, or `OPENROUTER_API_KEY` in your ignored configuration. To store a key in SQLite, set `HARNESS_CREDENTIAL_KEY` and submit `{"key":"…"}` to `PUT /providers/{provider}/credential`. Environment values take precedence. The Windows runtime accepts a Fernet key, and Python hosts can pass a keychain lookup to `CredentialVault`. Keep the same key across restarts. [Fernet documentation](https://cryptography.io/en/latest/fernet/).

Set `HARNESS_MODELS_FILE=.agent-harness/models.json` and put the connection catalog in that file. The catalog contains model capabilities and rates. Put credentials in the ignored environment configuration or encrypted vault.

```json
{
  "local-code": {
    "provider": "ollama",
    "model": "replace-with-your-local-model",
    "input_bound": 8192,
    "output_limit": 1024,
    "gauge_5h_tokens": 30000,
    "gauge_7d_tokens": 150000
  }
}
```

Other provider values are `openai`, `chatgpt`, `anthropic`, `gemini`, and `openrouter`. For paid routes, set `input_price` and `output_price` to verified upper rates in USD per million tokens. Use the provider's maximum billable input for `input_bound`. OpenAI API-key connections also check actual input through the token-count endpoint before generation, so those connections can use a smaller verified bound. Ollama uses the bound as its context setting. [OpenAI token counting](https://developers.openai.com/api/docs/guides/token-counting), [OpenRouter provider routing](https://openrouter.ai/docs/guides/routing/provider-selection).

## Thinking levels

Jobs accept `minimal`, `low`, `medium`, `high`, and `xhigh`. Leave a model's `thinking` setting at `default` to use its own defaults. In `levels` mode, set `efforts` to the levels the exact model accepts. If a level is unavailable, the adapter selects the nearest supported lower level, or the lowest supported level.

| Provider | Controls |
| --- | --- |
| OpenAI and ChatGPT | Responses reasoning effort |
| Anthropic | Adaptive thinking and output effort. Minimal maps to low. |
| Gemini | Native thinking levels or `budget` mode for models accepting a thinking token budget |
| OpenRouter | Routed reasoning effort |
| Ollama | `toggle` mode or low, medium, and high in `levels` mode |

Check the provider's model-specific support table before enabling controls. [OpenAI reasoning](https://developers.openai.com/api/docs/guides/reasoning), [Claude thinking](https://platform.claude.com/docs/en/build-with-claude/thinking), [Gemini thinking](https://ai.google.dev/gemini-api/docs/thinking), [OpenRouter reasoning](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens), [Ollama thinking](https://docs.ollama.com/capabilities/thinking).

## Sign in with ChatGPT

1. Set a persistent `HARNESS_CREDENTIAL_KEY` and add an eligible model with provider `chatgpt` to the catalog.
2. Start the loopback API. Call `POST /auth/chatgpt/start` and open its authorization URL in your system browser.
3. Select your ChatGPT account and grant the requested scope. The loopback callback completes the exchange and stores the encrypted registration and tokens. The default callback is `http://127.0.0.1:8765/auth/chatgpt/callback`. You can set `HARNESS_CHATGPT_OAUTH_REDIRECT_URI` to change the port.

The default OSS flow dynamically registers a public client. For a previously issued registration, the app reuses the saved client ID. `HARNESS_CHATGPT_OAUTH_CLIENT_ID` can supply an issued client ID for initial setup. ChatGPT plan access depends on the selected account, workspace and consent. OpenAI's preview omits a hard output-token control, so ChatGPT plan jobs require both the agent and task token and dollar budgets to be explicitly `null`. OpenAI API-key and other capped routes can be selected from the job's alternatives. Review shared allowance and connected apps under ChatGPT Settings → Usage. [OSS registration](https://developers.openai.com/siwc/token-sharing-open-source/sign-in), [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations), [Account usage](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions).

## Run, pause, and switch

- Cloud generation requires `approve_external: true` in the job or its run request. A run that switches to a different cloud connection needs a new approval in that request.
- Agent and task limits are total tokens and microdollars. The service atomically reserves the input bound and provider output limit against both budgets. Unknown prices block work with a dollar cap. Other paid adapters rely on the configured provider input and price ceilings. An actual invoice can also reflect external usage and changes to provider pricing.
- The local API automatically tries eligible transient retries while running. Paused requests retain their payload and next eligible time after a restart. Permanent quota or credential errors wait for an explicit run or switch. An ambiguous dispatch keeps its reservation or records an estimated charge and requires reconciliation before replay.
- `GET /usage/{connection}` reports 5-hour and 7-day SQLite estimates for that model and separately identifies observed live rate limits. `POST /usage/{connection}` also queries the OpenRouter key endpoint when applicable and includes its live weekly key allowance. Provider-defined weeks use the provider's reset schedule. [OpenAI rate-limit headers](https://developers.openai.com/api/docs/guides/rate-limits), [OpenRouter key usage](https://openrouter.ai/docs/api/api-reference/api-keys/get-current-key).
