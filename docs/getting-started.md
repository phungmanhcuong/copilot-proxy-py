# Getting started

This guide takes you from download to a Claude Code session on your Copilot subscription. Every option is listed in
the [reference](reference.md).

## Install

You need Python 3.9 or later. There is nothing else to install. Download the one file:

```bash
curl -fsSLO https://raw.githubusercontent.com/phungmanhcuong/copilot-proxy-py/main/copilot_proxy.py
```

Or clone the repository, which also has the tests and the [quickstart example](../examples/quickstart/quickstart.py):

```bash
git clone https://github.com/phungmanhcuong/copilot-proxy-py.git
cd copilot-proxy-py
```

## Start the proxy and log in

```bash
python3 copilot_proxy.py start -c
```

On the first run, if no login is found, the proxy prints a GitHub device code. Open the address it prints
(https://github.com/login/device), enter the code, and approve. The token is saved to
`~/.local/share/copilot-api/github_token` (mode 0600; a missing directory is created as 0700) and reused after that.

The proxy uses the first login of this list that works:

1. `-g <github-oauth-token>`
2. the saved token file (`--token-file`, default `~/.local/share/copilot-api/github_token`)
3. an existing Copilot editor login in `~/.config/github-copilot/apps.json` (skip it with `--no-copilot-config`)
4. `GH_TOKEN` / `GITHUB_TOKEN`, only with `--use-env-token`
5. the GitHub device login (also on its own: `python3 copilot_proxy.py auth`)

`--token-file`, `--copilot-config-dir`, `--no-copilot-config`, `--use-env-token` and `-v` go **before** the command:
`python3 copilot_proxy.py -v start -c`. Tokens are never logged unless you pass `--show-token`.

## Connect Claude Code

`-c` prints the Claude Code environment, built from the models your account offers. With the defaults it prints
this; start Claude Code with it in a second terminal:

<!-- env: start -c -->
```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:4141 \
ANTHROPIC_AUTH_TOKEN=dummy \
ANTHROPIC_MODEL=claude-sonnet-5.6 \
ANTHROPIC_DEFAULT_SONNET_MODEL=claude-sonnet-5.6 \
ANTHROPIC_DEFAULT_OPUS_MODEL=claude-opus-5.6 \
ANTHROPIC_DEFAULT_HAIKU_MODEL=claude-haiku-5.5 \
CLAUDE_CODE_SUBAGENT_MODEL=claude-haiku-5.5 \
CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
CLAUDE_CODE_AUTO_MODE_SERVER=0 \
claude
```

- When Copilot's model list gives the model's prompt limit, `-c` also prints `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, so
  Claude Code compacts a long session before Copilot rejects it.
- `-c` also prints the same variables as a `.claude/settings.json` block. They work from there too (measured with
  TCP). In Unix-socket mode three of them must be in the shell; see [the sandbox setup](#the-sandbox-setup).
- Use the model ids that `start -c` prints for your account.

## Models

By default the proxy offers and uses only `claude-sonnet-5.6` (main), `claude-opus-5.6` and `claude-haiku-5.5`
(subagents and background calls).

- `/v1/models` lists only these three. Claude Code adds them to its `/model` picker only when
  `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1` is set; it is off by default.
- Every Claude request is mapped to the default model of its family (`claude-sonnet-4-6` → `claude-sonnet-5.6`,
  `claude-haiku-4-5-20251001` → `claude-haiku-5.5`, `opus` → `claude-opus-5.6`). Any other name →
  `claude-sonnet-5.6`.
- On the OpenAI routes (`/v1/chat/completions`, `/v1/responses`), a model outside the three families gets a 400.
- At start the proxy warns if your Copilot account doesn't list one of the three. Requests for it then fail upstream
  (`model_not_supported`); the proxy doesn't fall back to an older model.
- `--any-model` (env `COPILOT_PROXY_ANY_MODEL=1`) serves the full Copilot catalog. Claude names are then matched to
  the listed ids (`claude-sonnet-4-6-20260101` → `claude-sonnet-4.6`). The three defaults are preferred, and a family
  whose default is not listed falls back to the newest version listed (for example on legacy annual plans:
  `claude-sonnet-4.6`, `claude-opus-4.8`, `claude-haiku-4.5`).
- Change the three ids with `COPILOT_PROXY_DEFAULT_SONNET`, `COPILOT_PROXY_DEFAULT_OPUS` and
  `COPILOT_PROXY_DEFAULT_HAIKU`. `-m` and `-s` force the model for normal and haiku-class requests; by default
  they must name one of the three families.

## Auto mode

Auto mode is Claude Code's `--permission-mode auto` (or Shift+Tab). Measured with Claude Code 2.1.330:

- Claude Code turns auto mode on only for models it supports. All three default models are supported ([list](https://code.claude.com/docs/en/permission-modes#eliminate-prompts-with-auto-mode)). `claude-haiku-4.5` doesn't,
  so with it Claude Code silently stays in ask mode and asks for every action.
- With a direct Anthropic connection, the safety check of each action runs on Anthropic's server. Copilot rejects
  that request field (400 `safeguards: Extra inputs are not permitted`). Through this proxy Claude Code checks each
  action with its own classifier request instead. Each checked action is one more model request, billed by Copilot
  like a prompt.
- `CLAUDE_CODE_AUTO_MODE_SERVER=0` (printed by `-c`) makes Claude Code use its own classifier from the start. Without
  it the first request fails once and Claude Code prints a notice that the session "isn't eligible".
- **This ends on 16 February 2027.** From then on Claude Code 2.1.345 and later ignores
  `CLAUDE_CODE_AUTO_MODE_SERVER=0` and no longer sends its own classifier requests; behind a gateway that cannot pass
  on the server's check, such as this proxy, checked actions are asked about or denied
  ([Anthropic's page](https://code.claude.com/docs/en/auto-mode-classifier-billing)). Behind a gateway this can already
  happen now when feature flags are not fetched, which `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` (printed by `-c`)
  turns off.

## The sandbox setup

Claude Code's sandbox (`/sandbox`, `"sandbox": {"enabled": true}`) wraps the commands the model runs (Bash,
PowerShell, Monitor). Claude Code's own model calls run outside it, so the proxy works unchanged. Two defaults
matter:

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
  - `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`, so Bash, hooks and MCP servers don't inherit credentials. It leaves
    `GH_TOKEN` and `GITHUB_TOKEN` in place, so don't combine it with `--use-env-token`.
- `--sandbox-self` (macOS) runs the proxy under `sandbox-exec`. It can't read or write the home directory except its
  own script, login, log and socket, and it can't start other programs. The proxy refuses to start if its token
  file, socket or log sits directly in the home directory, because allowing that directory would open all of it.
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

Under `--sandbox-self`, reading `~/.ssh`, `~/.zshrc` and `~/.aws` fails while the proxy serves requests.

On TCP, use `--auth-token auto` if other local programs shouldn't use your account. Without the sandbox, a key in
the environment also reaches the commands Claude Code runs; `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` removes it there.
[SECURITY.md](../SECURITY.md) has all six ways to run the proxy.

## Other clients

Any OpenAI-compatible client can use `http://127.0.0.1:4141/v1` as its base URL: `/v1/chat/completions`,
`/v1/responses` and `/v1/embeddings` are passed through to Copilot. With `--auth-token`, send the key as
`Authorization: Bearer KEY` or `x-api-key: KEY`.

## Watch your quota

```bash
python3 copilot_proxy.py check-usage      # plan and premium-request quota
curl -s http://127.0.0.1:4141/stats       # tokens and cache-hit ratio since the proxy started
```

`--usage-log FILE` writes one JSON line per request. Ways to spend less are in the
[reference](reference.md#saving-tokens-and-premium-requests).

## Troubleshooting

| What you see | Cause | What to do |
|---|---|---|
| 403 `Host '...' not allowed (use --allow-host)` | The request names a host the proxy does not know (protection against DNS rebinding) | Call it as `127.0.0.1` or `localhost`, or add the name: `--allow-host my-name` |
| 403 `Origin '...' not allowed (use --cors-origin)` or `Browser request from another site not allowed` | The request comes from a web page | For your own web client: `--cors-origin https://your.app`. Never `'*'` |
| 401 `Missing or wrong proxy key` | The proxy runs with `--auth-token` and the client did not send the key | Set `ANTHROPIC_AUTH_TOKEN` to the key (`-c` prints it), or send `x-api-key: KEY` |
| 403 `Disabled. Start with --show-token to enable.` or `GET /token needs a client key` | `/token` is off unless you ask for it, and never open without a key on TCP | `--show-token` together with `--auth-token` or `--unix-socket`; avoid it on shared machines |
| 400 `The requested model is not supported. (model_not_supported) This Copilot account does not serve ...` | The default mode uses only the three default Claude models and your account does not have that one | Start with `--any-model`; the message lists the Claude models your account has |
| 400 `model ...: only ... are enabled` on `/v1/chat/completions` or `/v1/responses` | The same default, on the OpenAI routes | `--any-model` |
| 400 `messages: must be a list`, `max_tokens: must be a positive integer`, `Invalid JSON body` | The request itself is malformed | Fix the client |
| 400 `Content-Length and Transfer-Encoding together` | A client or a server in front sends both | Send one of them |
| 408 `No request data for 120 s` | The client stopped in the middle of its request | A very slow upload: raise `COPILOT_PROXY_CLIENT_TIMEOUT` (seconds) |
| 413 `Request body over ... bytes` or `more than 2000000 JSON items` | The request is over the limits | Send less: clear or compact the session |
| 429 `Local rate limit. Retry after ...` | You started with `-r SECONDS` | Add `-w` to wait instead, or lower `-r` |
| 502 `Upstream error` or `Upstream connection error` | GitHub or Copilot could not be reached, or the login was refused | Check the network and `HTTPS_PROXY`; if the message names the token exchange, log in again: `python3 copilot_proxy.py auth` |
| `event: error` at the end of a stream | Copilot failed after the answer had started | Retry; the message carries Copilot's reason |
| `copilot_proxy: cannot listen on ...` with `Address already in use` | Another copy is running on that port | `lsof -nP -iTCP:4141 -sTCP:LISTEN`, stop that copy, or pick another port with `-p` |
| `copilot_proxy: refusing to listen on ... without a client key` | A host other than a loopback address needs a key | `--auth-token auto`, or better an SSH tunnel; see [SECURITY.md](../SECURITY.md) |
| `copilot_proxy.py: error: unrecognized arguments: -v` | A global option was put after the command | Put `-v`, `--token-file`, `--copilot-config-dir`, `--no-copilot-config` and `--use-env-token` before it: `copilot_proxy.py -v start` |
| Claude Code: `API Error: 400 ... does not support reasoning effort` or `adaptive thinking is not supported` | A copy from before commit `a35abc5` is running; it did not fit the request to the model | Update and restart |
| Claude Code cannot connect in Unix-socket mode | The socket variables were put in `settings.json` | Export `ANTHROPIC_UNIX_SOCKET`, `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN` in the shell; `-c` prints the line |
| The quota drops faster than expected | With `--any-model`, a model name the account does not list falls back to Sonnet; subagents start billed prompts | Pin the models with `-m` and `-s`, set `--subagent-model`, and read `GET /stats` or the usage log (`initiator` says who started each request) |
