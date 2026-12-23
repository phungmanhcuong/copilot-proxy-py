# Reference

Every command, option and environment variable of `copilot_proxy.py`, what the proxy serves, and how it behaves.
`tests/test_docs.py` checks that each option and variable has a row here and that the defaults shown are the code's.

## Commands

```bash
python3 copilot_proxy.py [global options] start [options]         # run the proxy
python3 copilot_proxy.py [global options] auth [--show-token]     # GitHub device login only
python3 copilot_proxy.py [global options] check-usage [options]   # plan and premium-request quota
```

Global options go **before** the command. `python3 copilot_proxy.py COMMAND -h` lists the options of a command.

### Global options

| Option | Default | Meaning |
|---|---|---|
| `--token-file PATH` | `~/.local/share/copilot-api/github_token` | Where the GitHub login is saved and read (under `$XDG_DATA_HOME` when it is set) |
| `--copilot-config-dir PATH` | `~/.config/github-copilot` | The Copilot editor login to reuse (under `$XDG_CONFIG_HOME` when it is set) |
| `--no-copilot-config` | - | Don't reuse the Copilot editor login |
| `--use-env-token` | - | Allow `GH_TOKEN` / `GITHUB_TOKEN` as the GitHub login |
| `-v`, `--verbose` | - | Debug logging |

### `start` options

| Option | Default | Meaning |
|---|---|---|
| `-a`, `--account-type` | `individual` | `individual`, `business` or `enterprise`: picks the built-in Copilot API address |
| `-g`, `--github-token TOKEN` | - | Use this GitHub OAuth token and skip the login lookup. Visible in `ps`: prefer the saved login |
| `--show-token` | - | Log tokens and enable `GET /token` (which also needs a client key or the Unix socket) |
| `-p`, `--port` | `4141` | TCP port |
| `-H`, `--host` | `127.0.0.1` | Listen address. Anything but a loopback address needs `--auth-token`. `-H ::1` listens on IPv6 |
| `-m`, `--model` | - | Force the model for normal requests. By default it must be in one of the three families |
| `-s`, `--small-model` | - | Force the model for haiku-class requests. By default it must be in one of the three families |
| `-r`, `--rate-limit SECONDS` | - | At least this many seconds between requests; a request that comes sooner gets 429. `count_tokens` calls are not slowed down |
| `-w`, `--wait` | - | With `-r`: wait instead of answering 429. A request whose client closes its connection, or its sending side, while it waits is not sent to Copilot (the same with `--manual`) |
| `--manual` | - | Ask y/N in the terminal before each request is forwarded (one prompt at a time). `count_tokens` is then answered with the local estimate, so no prompt reaches Copilot unasked |
| `-c`, `--claude-code` | - | Print the Claude Code environment and a `.claude/settings.json` block |
| `--any-model` | - | Serve the full Copilot catalog instead of only the three default models. Env `COPILOT_PROXY_ANY_MODEL=1` |
| `--cors-origin ORIGIN` | - | Allow browser requests from this `Origin` (repeatable; `'*'` = any website: don't) |
| `--allow-host NAME` | - | Accept this extra `Host` header value (repeatable) |
| `--subagent-model` | - | `CLAUDE_CODE_SUBAGENT_MODEL` in the `-c` output (default there: the haiku model) |
| `--mode` | `auto` | `auto`: Copilot's own `/v1/messages` for models that list it, else translate to `/chat/completions`; `native`; `translate`. Env `COPILOT_PROXY_MODE` |
| `--count-tokens` | `auto` | `auto`: exact count from Copilot when the model has `/v1/messages`, else a local estimate; `native`; `estimate`. Env `COPILOT_PROXY_COUNT_TOKENS` |
| `--usage-log FILE` | - | Append one JSON line per request (new file: mode 0600). Env `COPILOT_PROXY_USAGE_LOG` |
| `--context-edit` | `auto` | Server-side context editing on the native route: `auto` (on Haiku only), `tools`, `thinking`, `both`, `off`. Env `COPILOT_PROXY_CONTEXT_EDIT`. See [below](#saving-tokens-and-premium-requests) |
| `--unix-socket PATH` | - | Listen on a Unix socket (mode 0600) instead of TCP; a missing directory is created as 0700. Env `COPILOT_PROXY_UNIX_SOCKET` |
| `--auth-token KEY\|auto` | - | Require a client key (`Authorization: Bearer` or `x-api-key`) on every route except `/health`; `auto` generates one. Prefer env `COPILOT_PROXY_AUTH_TOKEN`: command lines are visible in `ps` |
| `--sandbox` | - | With `-c`: also print the Claude Code sandbox and permission settings |
| `--sandbox-self` | - | macOS: run the proxy itself under `sandbox-exec` |

### `auth` options

| Option | Default | Meaning |
|---|---|---|
| `--show-token` | - | Also print the GitHub token after the login |

### `check-usage` options

| Option | Default | Meaning |
|---|---|---|
| `-a`, `--account-type` | `individual` | As for `start` |
| `-g`, `--github-token TOKEN` | - | As for `start` |
| `--show-token` | - | As for `start` |

## Environment variables

An option given on the command line wins over its variable.

| Variable | Default | Meaning |
|---|---|---|
| `COPILOT_PROXY_ANY_MODEL` | - | `1` = `--any-model` |
| `COPILOT_PROXY_MODE` | `auto` | Default of `--mode` |
| `COPILOT_PROXY_COUNT_TOKENS` | `auto` | Default of `--count-tokens` |
| `COPILOT_PROXY_CONTEXT_EDIT` | `auto` | Default of `--context-edit` |
| `COPILOT_PROXY_USAGE_LOG` | - | Default of `--usage-log` |
| `COPILOT_PROXY_UNIX_SOCKET` | - | Default of `--unix-socket` |
| `COPILOT_PROXY_AUTH_TOKEN` | - | Default of `--auth-token` |
| `COPILOT_PROXY_DEFAULT_SONNET` | `claude-sonnet-5.6` | The sonnet-family model |
| `COPILOT_PROXY_DEFAULT_OPUS` | `claude-opus-5.6` | The opus-family model |
| `COPILOT_PROXY_DEFAULT_HAIKU` | `claude-haiku-5.5` | The haiku-family model |
| `COPILOT_PROXY_CLEAR_TRIGGER` | `100000` | Context editing: input tokens above which Copilot clears old tool results (1000 to 10000000) |
| `COPILOT_PROXY_CLEAR_STEP` | `10` | Context editing: tool uses cleared per step (1 to 1000) |
| `COPILOT_PROXY_CLEAR_KEEP` | `3` | Context editing: tool uses always kept (0 to 1000) |
| `COPILOT_PROXY_RETRIES` | `0` | Retries of a Copilot 429/5xx before the answer starts (0 to 5) |
| `COPILOT_PROXY_CLIENT_TIMEOUT` | `120` | Seconds a client may stay silent while the proxy reads its request or sends the answer (1 to 3600) |
| `COPILOT_PROXY_DROP_BETA` | - | `1` = don't forward the client's `anthropic-beta` header |
| `COPILOT_PROXY_VSCODE_VERSION` | `1.147.0` | `Editor-Version` sent to Copilot; see [Copilot API version](#copilot-api-version) |
| `COPILOT_PROXY_CHAT_VERSION` | `0.75.0` | Copilot Chat version in `Editor-Plugin-Version` and `User-Agent` |
| `COPILOT_PROXY_COPILOT_API_VERSION` | `2026-08-01` | `X-GitHub-Api-Version` on Copilot API calls |
| `COPILOT_PROXY_GITHUB_API_VERSION` | `2025-04-01` | `X-GitHub-Api-Version` for the token exchange and quota on api.github.com |
| `COPILOT_PROXY_SANDBOXED` | - | Set by `--sandbox-self` for the re-started proxy. Don't set it yourself |
| `GH_TOKEN`, `GITHUB_TOKEN` | - | GitHub login, only with `--use-env-token` |
| `XDG_DATA_HOME` | `~/.local/share` | Base of the default `--token-file` |
| `XDG_CONFIG_HOME` | `~/.config` | Base of the default `--copilot-config-dir` |
| `HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY`, `NO_PROXY` | - | Company HTTP proxy for every upstream call, streaming included (HTTP CONNECT tunnel; `http://user:pass@host:port` works). Other proxy schemes are refused |

A number outside its range is raised or lowered to the nearest end of it; a value that is not a number gives the
default.

## Endpoints

The POST routes and `/v1/models` also answer without the `/v1` prefix.

| Route | What it does |
|---|---|
| `POST /v1/messages` | Anthropic Messages, with or without streaming |
| `POST /v1/messages/count_tokens` | Exact count from Copilot for models with `/v1/messages`, otherwise a local estimate |
| `POST /v1/chat/completions` | Passed through to Copilot |
| `POST /v1/responses` | Passed through to Copilot, for `/responses`-only models such as `gpt-5.3-codex` |
| `POST /v1/embeddings` | Passed through to Copilot |
| `GET /v1/models` | The model list (by default only the three default models) |
| `GET /usage` | Your Copilot plan and quota, from GitHub |
| `GET /stats` | Token totals, by route and model, and the cache-hit ratio since start |
| `GET /health`, `GET /` | `"status": "ok"`; needs no client key; shows the API address only when no key is set |
| `GET /token` | The Copilot token; only with `--show-token` and a client key (or the Unix socket) |

## Errors

Every failure gets an answer; the proxy doesn't close the connection without one. The proxy's own errors use the
Anthropic format (`{"type": "error", "error": {...}}`), and the OpenAI format on the OpenAI routes.

- A request the proxy can't read gets a 400: invalid JSON, `messages` that isn't a list of objects, a `max_tokens`
  that isn't a positive integer, `Content-Length` together with `Transfer-Encoding`. A body over the size limit, or
  with too many JSON items, gets a 413. A body that stops arriving gets a 408.
- A Copilot error is passed on with its status, body, `retry-after`, `x-should-retry` and request id.
- If the account doesn't serve one of the three default models, Copilot answers `model_not_supported`. The proxy passes
  that on with the Claude models the account does list and the way out (`--any-model`).
- If GitHub or Copilot can't be reached, the answer is a 502. In the default mode `/v1/models` still lists the
  three models; with `--any-model` it answers 502 until the model list can be loaded.
- After a stream has started, a failure is sent as an `event: error`. On the translated route this includes an
  error object inside Copilot's stream and a stream that ends before its finish reason.
- On the translated route tool calls are sent whole, once their arguments are complete. While Copilot is still sending
  them the client gets a `ping` event every 5 seconds, so it does not take the stream for a stalled one.
- Text cut in the middle of an emoji (half a surrogate pair) is forwarded as it arrived.

The [troubleshooting table](getting-started.md#troubleshooting) lists each message and what to do.

## Limits and timeouts

| Limit | Value | In the code |
|---|---|---|
| Request body | 64 MB | `MAX_BODY` |
| JSON items (commas, brackets, braces) in a body | 2000000 | `MAX_JSON_ITEMS` |
| Silent client | 120 s | `CLIENT_TIMEOUT` |
| Connecting to GitHub or Copilot, and each short GitHub API call | 15 s | `CONNECT_TIMEOUT` |
| Longest silence from Copilot while it answers | 600 s | `REQUEST_TIMEOUT` |
| Longest `Retry-After` the proxy waits itself (longer ones go to the client) | 20 s | `MAX_RETRY_WAIT` |
| Kept-open connections to Copilot | 8 | `POOL_MAX_IDLE` |
| Idle time before a kept connection is dropped | 90 s | `POOL_IDLE_SECONDS` |
| Model list kept before it is fetched again | 300 s | `ModelCatalog.MAX_AGE` |
| Headers per request, and bytes per header line or request line | 100, 65536 | Python's `http.client` |

## Saving tokens and premium requests

Copilot bills in one of two ways:
- **Legacy annual plans** pay **premium requests**: one per prompt *you* send, multiplied by the model's rate
  (Haiku 4.5 = 0.33, Sonnet 4.6 = 9, Opus 4.8 = 27). Tool-call follow-ups are free.
- **Usage-based plans** (since June 2026) pay **per token**, and a cached input token costs a
  twentieth (Sonnet and Opus 5.5 and 5.6) or a tenth (Haiku 5.5 and the 4.x models) of an uncached one
  ([GitHub's prices](https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing), December 2026).

The proxy cuts both:

| What | Switch | Measured (Claude Code 2.1.330, same 2–3 tool-turn task) |
|---|---|---|
| **Native `/v1/messages` pass-through** for models that list it (Claude). It forwards the request as is, so Claude Code's `cache_control` breakpoints, thinking blocks and signatures survive. Everything else is translated to `/chat/completions`. If Copilot rejects a native request, the proxy falls back to translation. | `--mode auto` (default), `native`, `translate`; env `COPILOT_PROXY_MODE` | Warm runs: **18–26** uncached input tokens native against **18,022–18,238** translated; cache hit 99.0–99.1% against 73.6–80.1%; at Copilot's Haiku token prices the warm run costs about 64% less. The first run of a session pays a one-time cache write. All answers correct (8 runs). |
| **Server-side context editing** (`clear_tool_uses_20250919`, as the official Copilot client sends it): once a request is over 100,000 input tokens, Copilot replaces old tool results with a placeholder. By default only on Haiku: on Sonnet 5.6 four long Claude Code tasks cost $6.92 with it and $5.98 without (December 2026, real models behind a fake Copilot), because each clearing writes the rest of the prompt to the cache again; `--context-edit tools` switches it on for all models. The proxy adds it next to Claude Code's own `context_management` and the needed beta. It clears in **steps of 10 tool uses** (keeping at least the last 3), so the cleared part, and the prompt cache, stay unchanged between steps. When an answer shows that the server itself holds the cleared part until the trigger is passed again, as Anthropic's API does since December 2026 at the latest, the proxy keeps a fixed 3 instead for that model, until the server clears anew on every turn. Except on Haiku, a clearing has to remove at least half of the trigger (`clear_at_least`), because each one makes the server write the rest of the prompt to the cache again; until then a prompt can grow past the trigger. On Haiku 5.5 every clearing pays, because Copilot charges five times the price above 100,000 tokens. `thinking` adds `clear_thinking_20251015` (keep the last thinking turn) when thinking is on. If Copilot rejects the addition, the request is re-sent as the client sent it. | `--context-edit` (default `auto`); env `COPILOT_PROXY_CLEAR_TRIGGER` (100000), `COPILOT_PROXY_CLEAR_STEP` (10), `COPILOT_PROXY_CLEAR_KEEP` (3) | One request with 4 tool results: 20,032 → 5,656 input tokens, answer correct. Growing tool loop (trigger lowered to 5,000): stepped clearing sent 11.6k–15.2k cached tokens per turn instead of 28.6k–32.2k and wrote only the new 1,774 tokens per turn; a full cache rewrite happens only every 10 tool uses. A fixed `keep: 3` (the official client's setting) rewrote the whole cache on every turn (Copilot, November 2026). On a server that holds the cleared part it is the other way round: in a session of 37 requests on Haiku 5.5 the steps wrote about 1,020,000 cache tokens; the proxy wrote about 250,000 in the first session, while it found out, and about 180,000 after that. Long sessions also reach Claude Code's auto-compaction (a new, billed prompt) later. |
| **Exact `count_tokens`** from Copilot's native endpoint, so Claude Code compacts at the right time | `--count-tokens auto` (default), `native`, `estimate` | native count = real input tokens on 5 of 5 requests; the old local estimate was off by 25.5% on average (−52% with tool definitions) |
| **Agent follow-ups marked as agent:** turns that only carry tool results are sent with `X-Initiator: agent` and are not billed as new prompts | always on | 4 Haiku task runs (12 model calls) cost 1 premium request (4 × 0.33) |
| **Subagents on the cheap model:** `start -c` prints `CLAUDE_CODE_SUBAGENT_MODEL` = the Haiku model, because every subagent starts with a fresh, billed prompt. A model named in the agent's definition, or by Claude when it starts the agent, wins over it; `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` changes that | `--subagent-model` | 0.33 instead of 9 premium requests per subagent on legacy plans |
| **Compaction window = Copilot's prompt limit:** `start -c` prints `CLAUDE_CODE_AUTO_COMPACT_WINDOW` from `/models` (200,000 for Sonnet 4.6), so a long session compacts before Copilot rejects it | printed env | – |
| **Output clamp:** `max_tokens` is capped at the model's output limit, and `thinking.budget_tokens` is kept below it, so a request is never rejected and re-sent | always on | – |
| **Fit to the model:** Claude Code sends the settings of the model it was told it has (adaptive thinking, an effort level, a per-turn effort message). When the proxy maps the request to a model without them, it turns adaptive thinking into a fixed budget and lowers or removes the effort, using the capabilities in Copilot's model list. The other way round, Claude 4.7 and later refuse `temperature`, `top_p` and `top_k` of older models, and most of them refuse to run with thinking off; a fixed thinking budget is documented as refused too, though Opus and Sonnet 5.5 and 5.6 accepted one in December 2026 ([Anthropic's table](https://platform.claude.com/docs/en/build-with-claude/thinking/reference/configuration)): the budget becomes adaptive thinking, thinking off is sent as `between_tools` on Sonnet 5.5 and as `disabled` on Haiku 5.5, up to effort `high`, and the other refused fields are left out (without the field, Opus 5.5 and the 5.6 models think) | always on | Claude Code 2.1.332 set to `claude-fable-5-2`, served by `claude-haiku-4.5`: before, 2 of 2 requests got a 400 and the run failed; after, 2 requests, none rejected, correct answer |
| **`Retry-After` passed through:** on a Copilot 429/5xx the proxy forwards `retry-after` and the request id, so Claude Code's own retry waits the right time. Optional retries inside the proxy, before streaming, are for other clients; a rejected 429/5xx costs no tokens either way. | env `COPILOT_PROXY_RETRIES` (default 0) | – |
| **Usage log:** one JSON line per request with input, cache read, cache write and output tokens, cleared tokens, route, model and initiator; totals and cache-hit ratio at `GET /stats` | `--usage-log FILE`, env `COPILOT_PROXY_USAGE_LOG` | – |

Claude Code settings that also cut tokens (all exist in Claude Code 2.1.330):
- `MAX_MCP_OUTPUT_TOKENS` caps large MCP tool outputs.
- `ENABLE_TOOL_SEARCH` loads MCP tool definitions only when they are needed.
- `CLAUDE_CODE_EFFORT_LEVEL` limits thinking. `MAX_THINKING_TOKENS` does so only on models without adaptive
  thinking, so not on the 5.5 and 5.6 models.
- `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` makes compaction start earlier.

Don't set `DISABLE_PROMPT_CACHING`.

### Who a request is billed to

- Follow-up turns in a tool loop are sent with `X-Initiator: agent`, as copilot-api does. Fresh prompts, including
  a subagent's first prompt, are sent as `user`: the proxy never relabels a new prompt to avoid billing.
- The last user or assistant message decides. A control message such as Claude Code's per-turn setting
  (`{"role": "system", "content": [], "output_config": {...}}`, sent right after the prompt) never changes it.

### What the translated route drops

On the translated route (non-Claude models), Anthropic `thinking` blocks in the history are dropped, because the
OpenAI format has no field for them. Anthropic server tools (for example `web_search`) are not forwarded. A text
document is sent as text; for a PDF or a remote file the model gets a note that it is missing. The effort level and
`output_config.format` are not passed on. The native route keeps all of these.

## Speed

The proxy keeps its connections to Copilot open and reuses them: up to 8, each for at most 90 s of idle time
(Copilot itself closes an idle connection between 90 and 120 s, measured). A request then skips the new TLS
connection, which took 524 ms here (median of 5).

Measured on 2026-11-26 with the previous and the current proxy running side by side, calls alternating:

| | Before | After |
|---|---|---|
| `count_tokens` (2,984 input tokens), median of 11 calls after the first | 941 ms | 355 ms |
| Time to the first byte of a streamed answer (`gpt-4o-mini`), median of 7 calls after the first | 1,141 ms | 536 ms |
| Forwarding a 20,000-event stream on loopback (fake upstream) | 452–597 ms | 287–291 ms |
| Writes to the client for that stream | 60,000 | 20,025 |

- The first request after a start, or after a pause longer than the idle limit, still opens a connection.
- If Copilot has closed a kept connection, the proxy sees it before sending (5 of 5 in a live test). If the close
  arrives while the request goes out, the proxy sends the request once more on a new connection.
- A native or OpenAI stream is forwarded in the pieces it arrives in, not line by line, and request bodies are sent
  as compact JSON.

## Copilot API version

The proxy presents itself as the current stable Copilot client: **VS Code 1.147.0 with Copilot Chat 0.75.0**.
Copilot Chat now ships inside VS Code; the standalone extension repo was archived in May 2026. The values come from
`microsoft/vscode` at tag `1.147.0`, `extensions/copilot`.

| Header | Value | Override |
|---|---|---|
| `Editor-Version` | `vscode/1.147.0` | `COPILOT_PROXY_VSCODE_VERSION` |
| `Editor-Plugin-Version`, `User-Agent` | `copilot-chat/0.75.0`, `GitHubCopilotChat/0.75.0` | `COPILOT_PROXY_CHAT_VERSION` |
| `X-GitHub-Api-Version` on Copilot API calls | `2026-08-01` (set by the `@vscode/copilot-api` 0.5.2 package the extension uses; `networking.ts` alone says 2026-01-09) | `COPILOT_PROXY_COPILOT_API_VERSION` |
| `X-GitHub-Api-Version` for the token exchange and quota on api.github.com | `2025-04-01` | `COPILOT_PROXY_GITHUB_API_VERSION` |
| `OpenAI-Intent`, `X-Interaction-Type` | `conversation-panel` | – |

Copilot rejects an unknown API version (`400 invalid apiVersion`), and it accepted 2026-08-01 on every route in the
final test. If a future Copilot release rejects these values, set the overrides to the new client's values.

## Files

| File | Written by | Mode |
|---|---|---|
| `~/.local/share/copilot-api/github_token` (`--token-file`) | The device login, written atomically | 0600; a missing directory is created as 0700 |
| `~/.config/github-copilot/apps.json` (`--copilot-config-dir`) | Your editor's Copilot plug-in; the proxy only reads it | As the plug-in made it |
| `--usage-log FILE` | The proxy, one JSON line per request Copilot answered: time, route, model, stream, initiator, status (499: the client left in the middle, 502: the answer broke off), token counts, ms | 0600 when it creates the file |
| `--unix-socket PATH` | The proxy; removed when it stops. An existing file that is not a socket is never replaced | 0600; a missing directory is created as 0700 |
