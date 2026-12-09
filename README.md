# copilot-proxy-py

<p>
  <a href="https://github.com/phungmanhcuong/copilot-proxy-py/actions/workflows/sonar.yml"><img src="https://github.com/phungmanhcuong/copilot-proxy-py/actions/workflows/sonar.yml/badge.svg" alt="sonar"></a>
  <img src="https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/dependencies-none-brightgreen" alt="No dependencies">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
</p>

Use the **Claude Code CLI**, and any OpenAI-compatible client, with your **GitHub Copilot** subscription.
`copilot_proxy.py` is one file that needs only Python 3.9+ and its standard library. It runs on your machine and
passes each request to Copilot. It is a Python port of the design of
[ericc-ch/copilot-api](https://github.com/ericc-ch/copilot-api).

```bash
curl -fsSLO https://raw.githubusercontent.com/phungmanhcuong/copilot-proxy-py/main/copilot_proxy.py
python3 copilot_proxy.py start -c     # first run: log in with a GitHub device code
# then start Claude Code with the variables it printed
```

> [!WARNING]
> This is an unofficial, reverse-engineered client. It presents itself as VS Code Copilot Chat and uses Copilot's
> internal endpoints, which GitHub does not support. Heavy or automated use may trigger GitHub's abuse detection
> and get your Copilot access suspended. Use it at your own risk. The rate limit (`-r`) and the per-request
> approval prompt (`--manual`) help.

## Highlights

| | |
|---|---|
| **One file, no install** | Download `copilot_proxy.py` and run it. No `pip install`, no third-party package |
| **Claude models stay native** | Claude requests go to Copilot's own `/v1/messages` (when Copilot lists it for the model) as Claude Code sent them, so the prompt cache, thinking blocks and signatures survive. Other models are translated to `/chat/completions` |
| **Fewer tokens and premium requests** | Server-side context editing, exact `count_tokens`, tool follow-ups marked as agent turns, subagents on the cheap model ([details](docs/reference.md#saving-tokens-and-premium-requests)) |
| **Requests fitted to the model** | Output limit, thinking mode and effort level are adjusted to the model Copilot serves, so Claude Code's settings for another model are not rejected |
| **Faster requests** | Connections to Copilot are kept open and reused; a request skips the new TLS connection ([Speed](docs/reference.md#speed)) |
| **Every failure gets an answer** | An HTTP error before a stream starts, an Anthropic `event: error` after |
| **Safe defaults** | Loopback by default, `Host` and `Origin` checks, optional client key, Unix-socket mode and Claude Code sandbox settings ([SECURITY.md](SECURITY.md)) |
| **Uses the login you have** | A saved token, an existing Copilot editor login, or the GitHub device login |

## A 30-second example

No login and no network needed. [`examples/quickstart/quickstart.py`](examples/quickstart/quickstart.py) starts a
fake Copilot on 127.0.0.1 and the real proxy in front of it. It sends one request the way Claude Code does:

<!-- output: python3 examples/quickstart/quickstart.py -->
```text
Client sends:     POST /v1/messages model=claude-sonnet-4-6
Copilot receives: POST /chat/completions model=claude-sonnet-5.5 messages=[{"role": "user", "content": "Say hello"}]
Client gets:      200 message model=claude-sonnet-4-6 stop_reason=end_turn
                  [{"type": "text", "text": "Hello from the fake Copilot."}]
```

The proxy mapped `claude-sonnet-4-6` to the Claude 5.5 model of its family. The fake Copilot lists that model only
with `/chat/completions`, so the proxy translated the Anthropic request to the OpenAI format and the answer back.

## How it works

```mermaid
flowchart LR
    CC["Claude Code<br/>(Anthropic Messages API)"] -->|"POST /v1/messages"| P{{"copilot_proxy.py<br/>127.0.0.1:4141 or a Unix socket"}}
    OA["OpenAI clients"] -->|"/v1/chat/completions<br/>/v1/responses"| P
    G[("GitHub login<br/>saved token or editor login")] -.->|"Copilot token, refreshed in the background"| P
    P -->|"Claude models: /v1/messages, as sent<br/>other models: translated to /chat/completions"| C["GitHub Copilot API<br/>(TLS, kept-open connections)"]
```

The proxy checks each request (host, origin, client key, size), maps the model name, and fits the request to the
model Copilot serves. It forwards the answer as it arrives.

## Documentation

| Guide | What is in it |
|---|---|
| [Getting started](docs/getting-started.md) | Install, log in, connect Claude Code, models, auto mode, the sandbox setup, troubleshooting |
| [Reference](docs/reference.md) | Every command, option and environment variable; endpoints, errors and limits; token saving, speed, Copilot API version |
| [Security](SECURITY.md) | Who can reach the proxy, six ways to run it safely, every control, the security scan, how to report a problem |
| [Contributing](CONTRIBUTING.md) | Set up, run the tests, the rules for changes |

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for the setup, the tests and the rules.
The tests need no network, login or Copilot quota.

## License

[MIT](LICENSE). Not affiliated with GitHub, Microsoft or Anthropic; see [NOTICE](NOTICE).
