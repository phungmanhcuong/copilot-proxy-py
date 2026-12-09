# copilot-proxy-py

A single-file proxy that uses only the Python standard library. It lets the **Claude Code CLI** (and any
OpenAI-compatible client) use your **GitHub Copilot** subscription. It's a Python port of the design of
[ericc-ch/copilot-api](https://github.com/ericc-ch/copilot-api).

- One file, `copilot_proxy.py`, Python 3.9+, no `pip install`
- Anthropic Messages API to OpenAI Chat Completions, with or without streaming, including tools and images
- Automatic Copilot token refresh, live model list, and mapping of Claude model names
  (`claude-sonnet-4-6-20260101` → `claude-sonnet-4.6`)
- Connections to Copilot are kept open and reused: about 0.6 s less per request (see [Speed](#speed))

> **Warning.** This is an unofficial, reverse-engineered client. It presents itself as VS Code Copilot Chat and uses
> Copilot's internal endpoints, which is not supported by GitHub. Heavy or automated use may trigger GitHub's abuse
> detection and get your Copilot access suspended. Use it at your own risk; the rate limit (`-r`) and the per-request
> approval prompt (`--manual`) help.

## Quick start

```bash
git clone https://github.com/phungmanhcuong/copilot-proxy-py.git
cd copilot-proxy-py
python3 copilot_proxy.py start -c
```

On the first run, if no login is found, it prints a GitHub device code. Open https://github.com/login/device,
enter the code, and approve. The token is saved to `~/.local/share/copilot-api/github_token` (mode 0600) and reused
after that.

`-c` prints the exact Claude Code environment, built from the models your plan offers. In a second terminal:

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:4141 \
ANTHROPIC_AUTH_TOKEN=dummy \
ANTHROPIC_MODEL=claude-sonnet-5.5 \
ANTHROPIC_DEFAULT_SONNET_MODEL=claude-sonnet-5.5 \
ANTHROPIC_DEFAULT_OPUS_MODEL=claude-opus-5.5 \
ANTHROPIC_DEFAULT_HAIKU_MODEL=claude-haiku-5.5 \
CLAUDE_CODE_SUBAGENT_MODEL=claude-haiku-5.5 \
CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
CLAUDE_CODE_AUTO_MODE_SERVER=0 \
claude
```

**Models: only the three Claude 5.5 models.** By default the proxy offers and uses only `claude-sonnet-5.5` (main),
`claude-opus-5.5` and `claude-haiku-5.5` (subagents and background calls).
- `/v1/models` lists only these three, so Claude Code's model picker shows only them.
- Every Claude request is mapped to the 5.5 model of its family (`claude-sonnet-4-6` → `claude-sonnet-5.5`,
  `claude-haiku-4-5-20251001` → `claude-haiku-5.5`, `opus` → `claude-opus-5.5`); any other name → `claude-sonnet-5.5`.
- On the OpenAI routes (`/v1/chat/completions`, `/v1/responses`) a non-Claude model gets a 400.
- At start the proxy warns if your Copilot account doesn't list one of the three. Requests for it then fail upstream
  (`model_not_supported`); the proxy doesn't fall back to an older model.
- `--any-model` (env `COPILOT_PROXY_ANY_MODEL=1`) restores the full Copilot catalog. There the 5.5 models are the
  defaults and a family without a 5.5 model falls back to the newest version listed (e.g. legacy annual plans:
  `claude-sonnet-4.6`, `claude-opus-4.8`, `claude-haiku-4.5`).
- Change the three ids with `COPILOT_PROXY_DEFAULT_SONNET`, `COPILOT_PROXY_DEFAULT_OPUS` and
  `COPILOT_PROXY_DEFAULT_HAIKU`; `-m` / `-s` pick among them.

**Auto mode** (`--permission-mode auto`, or Shift+Tab). Measured with Claude Code 2.1.330:
- Claude Code turns auto mode on only for models it supports. All three 5.5 models pass. `claude-haiku-4.5` doesn't,
  so with it Claude Code silently stays in ask mode and asks for every action.
- With a direct Anthropic connection, the safety check of each action runs on Anthropic's server. Copilot rejects
  that request field (400 `safeguards: Extra inputs are not permitted`), so through this proxy Claude Code checks
  each action with its own classifier request. Each checked action is one more model request, billed by Copilot
  like a prompt.
- `CLAUDE_CODE_AUTO_MODE_SERVER=0` (printed by `-c`) makes Claude Code use its own classifier from the start. Without
  it the first request fails once and Claude Code prints a notice that the session "isn't eligible".
- Claude Code says a later release will remove this fallback for sessions behind a gateway. After that, checked
  actions are asked about or denied.

Use the model ids that `start -c` prints for your account. You can also put the same variables under `"env"` in
`.claude/settings.json` (measured with TCP). In Unix-socket mode, the connection variables must be in the shell; see
[Sandbox mode](#sandbox-mode).

## Login order
The proxy uses the first of these that works:
1. `-g <github-oauth-token>`
2. the saved token file (`--token-file`, default `~/.local/share/copilot-api/github_token`)
3. an existing Copilot editor login in `~/.config/github-copilot/apps.json` (skip with `--no-copilot-config`)
4. `GH_TOKEN` / `GITHUB_TOKEN`, only with `--use-env-token`
5. the GitHub device login (also available on its own: `python3 copilot_proxy.py auth`)

Tokens are never logged unless you pass `--show-token`.

## Commands and options

```bash
python3 copilot_proxy.py start [-p 4141] [-H 127.0.0.1] [-a individual|business|enterprise]
                               [-m MAIN_MODEL] [-s SMALL_MODEL] [-r SECONDS] [-w] [--manual] [-c] [-v]
python3 copilot_proxy.py check-usage      # plan and premium-request quota
python3 copilot_proxy.py auth             # GitHub device login only
```

| Option | Meaning |
|---|---|
| `-r 5 -w` | at most one request per 5 s; with `-w` it waits instead of returning 429 |
| `--manual` | ask y/N in the terminal before each request is forwarded |
| `-m`, `-s` | force the model ids used for normal and haiku-class requests (one of the three 5.5 models) |
| `--any-model` | serve the full Copilot catalog instead of only the three Claude 5.5 models |
| `-a` | account type for Copilot Business or Enterprise |
| `--unix-socket PATH` | listen on a Unix socket (mode 0600) instead of TCP; see [Sandbox mode](#sandbox-mode) |
| `--auth-token KEY\|auto` | require a client key on every route except `/health`; `auto` generates one and prints it in the `-c` env. Prefer env `COPILOT_PROXY_AUTH_TOKEN` over the flag (command lines are visible in `ps`) |
| `--context-edit tools\|thinking\|both\|off` | server-side context editing on the native Claude route (default `tools`) |
| `--sandbox` | with `-c`: also print the Claude Code sandbox and permission settings |
| `--sandbox-self` | macOS: run the proxy itself under `sandbox-exec` |

The proxy honours `HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY` for all upstream calls, streaming included (HTTP CONNECT
tunnel; `http://user:pass@host:port` works).

## Token and premium-request saving

Copilot bills in one of two ways:
- **Legacy annual plans** pay **premium requests**: one per prompt *you* send, multiplied by the model's rate
  (Haiku 4.5 = 0.33, Sonnet 4.6 = 9, Opus 4.8 = 27). Tool-call follow-ups are free.
- **Usage-based plans** (since June 2026) pay **per token**, and a cached input token costs a tenth of an uncached one.

The proxy cuts both:

| What | Switch | Measured (Claude Code 2.1.330, same 2–3 tool-turn task) |
|---|---|---|
| **Native `/v1/messages` pass-through** for models that list it (Claude). It forwards the request as is, so Claude Code's `cache_control` breakpoints, thinking blocks and signatures survive. Everything else is translated to `/chat/completions`. If Copilot rejects a native request, the proxy falls back to translation. | `--mode auto` (default), `native`, `translate`; env `COPILOT_PROXY_MODE` | Warm runs: **18–26** uncached input tokens native against **18,022–18,238** translated; cache hit 99.0–99.1% against 73.6–80.1%; at Copilot's Haiku token prices the warm run costs about 64% less. The first run of a session pays a one-time cache write. All answers correct (8 runs). |
| **Server-side context editing** (`clear_tool_uses_20250919`, as the official Copilot client sends it): once a request is over 100,000 input tokens, Copilot replaces old tool results with a placeholder. The proxy adds it next to Claude Code's own `context_management` and the needed beta. It clears in **steps of 10 tool uses** (keeping at least the last 3), so the cleared part, and the prompt cache, stay unchanged between steps. If Copilot rejects the addition, the request is re-sent as the client sent it. | `--context-edit` (default `tools`); env `COPILOT_PROXY_CLEAR_TRIGGER` (100000), `COPILOT_PROXY_CLEAR_STEP` (10), `COPILOT_PROXY_CLEAR_KEEP` (3) | One request with 4 tool results: 20,032 → 5,656 input tokens, answer correct. Growing tool loop (trigger lowered to 5,000): stepped clearing sent 11.6k–15.2k cached tokens per turn instead of 28.6k–32.2k and wrote only the new 1,774 tokens per turn; a full cache rewrite happens only every 10 tool uses. A fixed `keep: 3` (the official client's setting) rewrote the whole cache on every turn. Long sessions also reach Claude Code's auto-compaction (a new, billed prompt) later. |
| **Exact `count_tokens`** from Copilot's native endpoint, so Claude Code compacts at the right time | `--count-tokens auto` (default), `native`, `estimate` | native count = real input tokens on 5 of 5 requests; the old local estimate was off by 25.5% on average (−52% with tool definitions) |
| **Agent follow-ups marked as agent:** turns that only carry tool results are sent with `X-Initiator: agent` and are not billed as new prompts | always on | 4 Haiku task runs (12 model calls) cost 1 premium request (4 × 0.33) |
| **Subagents on the cheap model:** `start -c` prints `CLAUDE_CODE_SUBAGENT_MODEL` = the Haiku model, because every subagent starts with a fresh, billed prompt | `--subagent-model` | 0.33 instead of 9 premium requests per subagent on legacy plans |
| **Compaction window = Copilot's prompt limit:** `start -c` prints `CLAUDE_CODE_AUTO_COMPACT_WINDOW` from `/models` (200,000 for Sonnet 4.6), so a long session compacts before Copilot rejects it | printed env | – |
| **Output clamp:** `max_tokens` is capped at the model's output limit, and `thinking.budget_tokens` is kept below it, so a request is never rejected and re-sent | always on | – |
| **Fit to the model:** Claude Code sends the settings of the model it was told it has (adaptive thinking, an effort level, a per-turn effort message). When the proxy maps the request to a model without them, it turns adaptive thinking into a fixed budget and lowers or removes the effort, using the capabilities in Copilot's model list | always on | Claude Code 2.1.332 set to `claude-fable-5-2`, served by `claude-haiku-4.5`: before, 2 of 2 requests got a 400 and the run failed; after, 2 requests, none rejected, correct answer |
| **`Retry-After` passed through:** on a Copilot 429/5xx the proxy forwards `retry-after` and the request id, so Claude Code's own retry waits the right time. Optional retries inside the proxy, before streaming, are for other clients; a rejected 429/5xx costs no tokens either way. | env `COPILOT_PROXY_RETRIES` (default 0) | – |
| **Usage log:** one JSON line per request with input, cache read, cache write and output tokens, cleared tokens, route, model and initiator; totals and cache-hit ratio at `GET /stats` | `--usage-log FILE`, env `COPILOT_PROXY_USAGE_LOG` | – |

Claude Code settings that also cut tokens (all exist in Claude Code 2.1.330):
- `MAX_MCP_OUTPUT_TOKENS` caps large MCP tool outputs.
- `ENABLE_TOOL_SEARCH` loads MCP tool definitions only when they are needed.
- `CLAUDE_CODE_EFFORT_LEVEL` and `MAX_THINKING_TOKENS` limit thinking.
- `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` makes compaction start earlier.

Don't set `DISABLE_PROMPT_CACHING`.

## Speed

The proxy keeps its connections to Copilot open and reuses them: up to 8, each for at most 90 s of idle
time (Copilot itself closes an idle connection between 90 and 120 s, measured). A request then skips the new TLS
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

## Sandbox mode

Claude Code's sandbox (`/sandbox`, `"sandbox": {"enabled": true}`) wraps the commands the model runs (Bash,
PowerShell, Monitor). Claude Code's own model calls run outside it, so the proxy works unchanged. Two defaults matter:
- sandboxed commands can **read the whole disk**, including the proxy's GitHub login;
- the built-in Read tool runs **outside** the sandbox.

The best setup:

```bash
python3 copilot_proxy.py start --unix-socket ~/.local/share/copilot-api/proxy.sock -c --sandbox --sandbox-self
```

- `--unix-socket`: no TCP port. Claude Code connects through `ANTHROPIC_UNIX_SOCKET`. The socket is mode 0600 in a
  0700 directory, so other users can't connect. Sandboxed commands can't connect either, unless you list it in
  `sandbox.network.allowUnixSockets` (don't).
  - `-c` prints an `export` line with `ANTHROPIC_UNIX_SOCKET`, `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN`.
    These three must be in the **shell environment**. From `settings.json` `env` they apply too late in Claude Code
    2.1.330 (measured: connection refused, or TLS on the socket). The rest of the settings can go in
    `settings.json`.
  - macOS limits socket paths to 104 bytes; the default location above fits.
- `-c --sandbox` prints settings with:
  - `sandbox.filesystem.denyRead` for the login files;
  - `permissions.deny` `Read(//…)` rules for the Read tool;
  - `allowUnsandboxedCommands: false`;
  - `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`, so Bash, hooks and MCP servers don't inherit credentials.
- `--sandbox-self` (macOS) runs the proxy under `sandbox-exec`. It can't read or write the home directory except its
  own script, login, log and socket, and it can't start other programs.
  - On Linux, a similar `bwrap` line binds only what the proxy needs. It is not tested here, and a Python
    installed under `$HOME` (pyenv) also needs a `--ro-bind` for it:
    `bwrap --ro-bind / / --tmpfs $HOME --ro-bind ~/.config/github-copilot ~/.config/github-copilot --bind ~/.local/share/copilot-api ~/.local/share/copilot-api --ro-bind copilot_proxy.py /proxy.py python3 -I /proxy.py start ...`.

Measured with Claude Code 2.1.330 on macOS: one run used exactly the printed `export` line and settings, with the
proxy on Python 3.9 under `--sandbox-self`.

| Attempt from inside Claude Code | Result |
|---|---|
| sandboxed `cat` of a login file, `wc -c ~/.config/github-copilot/apps.json` | denied |
| sandboxed `curl --unix-socket` to the proxy | exit 7 (no connection) |
| sandboxed `echo $ANTHROPIC_AUTH_TOKEN` | `unset` (removed by the env scrub) |
| Read tool on the login file | denied by the `permissions.deny` rule |
| Grep tool on the login directory | denied (the Read rules cover Grep) |
| the task itself (1 prompt, 4 tool turns) | correct answer, prompt cache hits on every turn |

Under `--sandbox-self`, reading `~/.ssh`, `~/.zshrc` and `~/.aws` fails while the proxy serves requests. The proxy
refuses to start if its token file, socket or log sits directly in the home directory, because allowing that
directory would open all of it.

On TCP, use `--auth-token auto` if other local programs shouldn't use your account. Without the sandbox, a key in
the environment also reaches the commands Claude Code runs; `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` removes it there.

## Security
The full guide is [SECURITY.md](SECURITY.md): who can reach the proxy, six ways to run it safely, every control and
its switch, what the proxy keeps, the scan of 26 Nov 2026 and how to check it yourself. In short:
- The proxy binds to `127.0.0.1` by default.
- Requests whose `Host` isn't `127.0.0.1`, `localhost` or `[::1]` get 403. This blocks DNS rebinding. Add names
  with `--allow-host`.
- Browser requests that carry an `Origin`, or that the browser marks as coming from another site
  (`Sec-Fetch-Site`), get 403, and no CORS headers are sent. This stops any web page from using your account.
  Allow an origin with `--cors-origin`.
- On TCP without `--auth-token`, every local process can use the proxy. Use `--unix-socket` or
  `--auth-token auto` if other programs on the machine shouldn't.
- A host other than a loopback address needs a client key: without `--auth-token` the proxy refuses to start.
  Anyone who can reach the port and knows the key uses your Copilot account.
- `GET /token` needs `--show-token` and a client key (or the Unix socket).
- A client that stays silent for 120 s while the proxy waits for its request is disconnected
  (`COPILOT_PROXY_CLIENT_TIMEOUT`).
- Control characters sent by a client are shown as text in the log and in the `--manual` prompt.
- The Copilot API address in GitHub's token answer is used only when it is `https` on `*.githubcopilot.com` or
  `*.ghe.com`.
- `-g TOKEN` and `--auth-token KEY` on the command line are visible in `ps`. Prefer the saved login and
  `COPILOT_PROXY_AUTH_TOKEN`.
- `-H ::1` listens on IPv6.
- If a copy from before commit `6f22f41` (24 Nov 2026) is still running, stop it. That first version answered
  every website with `Access-Control-Allow-Origin: *`.

A scan of 26 Nov 2026 (static analysis, the git history, 28 live probes) found no high-severity issue in the
code. Its findings are fixed, and `pytest tests/test_security.py` runs the 21 checks that cover them.

## Endpoints
- `POST /v1/messages`: Anthropic Messages, with or without streaming
- `POST /v1/messages/count_tokens`: exact count from Copilot for Claude models, otherwise a local estimate
- `POST /v1/chat/completions`: passed through to Copilot
- `POST /v1/responses`: passed through to Copilot, for `/responses`-only models such as `gpt-5.3-codex`
- `GET /stats`: token totals and cache-hit ratio since start
- `POST /v1/embeddings`: passed through to Copilot
- `GET /v1/models`
- `GET /usage`
- `GET /health`
- `GET /token`: disabled unless you pass `--show-token` and a client key

## Errors
Every failure gets an answer; the proxy doesn't close the connection without one.
- A request the proxy can't read gets a 400: invalid JSON, `messages` that isn't a list of objects, a `max_tokens`
  that isn't a positive integer, `Content-Length` together with `Transfer-Encoding`. A body over 64 MB, or with
  more than 2,000,000 JSON items, gets a 413. A body that stops arriving gets a 408.
- A Copilot error is passed on with its status, body and `retry-after`.
- If the account doesn't serve one of the three 5.5 models, Copilot answers `model_not_supported`. The proxy passes
  that on with the Claude models the account does list and the way out (`--any-model`).
- If GitHub or Copilot can't be reached, the answer is a 502. In the default mode `/v1/models` still lists the
  three models; with `--any-model` it answers 502 until the model list can be loaded.
- After a stream has started, a failure is sent as an `event: error`. On the translated route this includes an
  error object inside Copilot's stream and a stream that ends before its finish reason.
- Text cut in the middle of an emoji (half a surrogate pair) is forwarded as it arrived.

## Troubleshooting

| What you see | Cause | What to do |
|---|---|---|
| 403 `Host '...' not allowed (use --allow-host)` | The request names a host the proxy does not know (protection against DNS rebinding) | Call it as `127.0.0.1` or `localhost`, or add the name: `--allow-host my-name` |
| 403 `Origin '...' not allowed (use --cors-origin)` or `Browser request from another site not allowed` | The request comes from a web page | For your own web client: `--cors-origin https://your.app`. Never `'*'` |
| 401 `Missing or wrong proxy key` | The proxy runs with `--auth-token` and the client did not send the key | Set `ANTHROPIC_AUTH_TOKEN` to the key (`-c` prints it), or send `x-api-key: KEY` |
| 403 `Disabled. Start with --show-token to enable.` or `GET /token needs a client key` | `/token` is off unless you ask for it, and never open without a key on TCP | `--show-token` together with `--auth-token` or `--unix-socket`; avoid it on shared machines |
| 400 `The requested model is not supported. (model_not_supported) This Copilot account does not serve ...` | The default mode uses only the three Claude 5.5 models and your account does not have that one | Start with `--any-model`; the message lists the Claude models your account has |
| 400 `model ...: only ... are enabled` on `/v1/chat/completions` or `/v1/responses` | The same default, on the OpenAI routes | `--any-model` |
| 400 `messages: must be a list`, `max_tokens: must be a positive integer`, `Invalid JSON body` | The request itself is malformed | Fix the client |
| 400 `Content-Length and Transfer-Encoding together` | A client or a server in front sends both | Send one of them |
| 408 `No request data for 120 s` | The client stopped in the middle of its request | A very slow upload: raise `COPILOT_PROXY_CLIENT_TIMEOUT` (seconds) |
| 413 `Request body over ... bytes` or `more than 2000000 JSON items` | The request is over the limits | Send less: clear or compact the session |
| 429 `Local rate limit. Retry after ...` | You started with `-r SECONDS` | Add `-w` to wait instead, or lower `-r` |
| 502 `Upstream error` or `Upstream connection error` | GitHub or Copilot could not be reached, or the login was refused | Check the network and `HTTPS_PROXY`; if the message names the token exchange, log in again: `python3 copilot_proxy.py auth` |
| `event: error` at the end of a stream | Copilot failed after the answer had started | Retry; the message carries Copilot's reason |
| `copilot_proxy: cannot listen on 127.0.0.1:4141: Address already in use` | Another copy is running | `lsof -nP -iTCP:4141 -sTCP:LISTEN`, stop that copy, or pick another port with `-p` |
| `copilot_proxy: refusing to listen on ... without a client key` | A host other than a loopback address needs a key | `--auth-token auto`, or better an SSH tunnel; see [SECURITY.md](SECURITY.md) |
| Claude Code: `API Error: 400 ... does not support reasoning effort` or `adaptive thinking is not supported` | A copy from before commit `a35abc5` is running; it did not fit the request to the model | Update and restart |
| Claude Code cannot connect in Unix-socket mode | The socket variables were put in `settings.json` | Export `ANTHROPIC_UNIX_SOCKET`, `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN` in the shell; `-c` prints the line |
| The quota drops faster than expected | A model name the account does not list falls back to Sonnet with `--any-model`; subagents start billed prompts | Pin the models with `-m` and `-s`, set `--subagent-model`, and read `GET /stats` or the usage log (`initiator` says who started each request) |

## Notes
- On the translated route (non-Claude models), Anthropic `thinking` blocks in the history are dropped, because the
  OpenAI format has no field for them. Anthropic server tools (for example `web_search`) are not forwarded. The
  native route keeps both.
- Follow-up turns in a tool loop are sent with `X-Initiator: agent`, as copilot-api does. Fresh prompts, including
  a subagent's first prompt, are sent as `user`: the proxy never relabels a new prompt to avoid billing.
  The last user or assistant message decides. A control message such as Claude Code's per-turn setting
  (`{"role": "system", "content": [], "output_config": {...}}`, sent right after the prompt) never changes it.

## Tests
```bash
pip install -e '.[test]'   # pytest and pytest-cov; the proxy itself needs no package
pytest                     # all tests
pytest tests/test_security.py -k "host or key"   # one file, or the tests whose name matches
pytest --cov=copilot_proxy --cov-report=term-missing
```
176 tests in `tests/` run against a fake Copilot upstream on 127.0.0.1 (`tests/helpers.py`). They need no network,
login or Copilot quota, run on Python 3.9 and later (checked on 3.9 and 3.13), and cover 99 % of the lines of
`copilot_proxy.py`. The Sonar workflow runs them on every push and pull request. The 119 checks of the former
`test_offline.py` are all there, each with its id (`T1`, `P3`, `SC10`, ...) in the assertion message.

| File | Tests | What it covers |
|---|---|---|
| `test_translation.py` | 6 | Request, response and stream translation between the Anthropic and OpenAI formats |
| `test_models.py` | 17 | Model catalog and mapping, fit to the model, default mode with and without the Claude 5.5 models |
| `test_context_edit.py` | 8 | Context editing: the edits that are added, and Copilot refusing them |
| `test_pure_helpers.py` | 11 | Retry wait, host names, token estimate, initiator and vision flags, usage log, token file |
| `test_routes.py` | 10 | Native, translated and OpenAI routes, count_tokens, stats, health |
| `test_bad_requests.py` | 11 | Malformed requests, request framing, Host / Origin / client key |
| `test_upstream_errors.py` | 12 | Copilot errors, retries, fallback, unreachable upstream |
| `test_connections.py` | 13 | Rate limit, manual approval, connection reuse, IPv6 and Unix-socket listeners |
| `test_upstream_link.py` | 12 | JSON requests to GitHub, HTTP(S)_PROXY and the CONNECT tunnel, the connection pool |
| `test_security.py` | 20 | The security scan: 10 controls that held and 11 findings (log and prompt text, timeouts, limits, `/token`, API address) |
| `test_auth.py` | 24 | Token file, editor login, device flow, the cached and background-refreshed Copilot token |
| `test_cli.py` | 32 | Where the GitHub token comes from, `start` and its banner, `auth`, `check-usage`, `--sandbox-self` |

## License
MIT. See `LICENSE`.
