# Contributing

Thanks for helping. A bug report with the command line, the request and what the proxy answered is the most useful
thing you can send. For a security problem, follow [SECURITY.md](SECURITY.md#reporting-a-problem) instead of opening
a public issue.

## Set up

```bash
git clone https://github.com/phungmanhcuong/copilot-proxy-py.git && cd copilot-proxy-py
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'   # pytest and pytest-cov; the proxy itself needs no package
```

## Check your change

```bash
pytest                                            # all tests, docs checks included
pytest tests/test_security.py -k "host or key"    # one file, or the tests whose name matches
pytest --cov=copilot_proxy --cov-report=term-missing
python3 examples/quickstart/quickstart.py         # the README example
```

The tests run against a fake Copilot upstream on 127.0.0.1 (`tests/helpers.py`). They need no network, login or
Copilot quota, and run on Python 3.9 and later. The Sonar workflow runs `pytest` with coverage on Python 3.13 on
every push and pull request. Its quality gate fails on any new issue and on less than 80 % coverage of the changed
lines.

| File | What it covers |
|---|---|
| `test_translation.py` | Request, response and stream translation between the Anthropic and OpenAI formats |
| `test_models.py` | Model catalog and mapping, fit to the model, default mode with and without the Claude 5.5 models |
| `test_context_edit.py` | Context editing: the edits that are added, and Copilot refusing them |
| `test_pure_helpers.py` | Retry wait, host names, token estimate, initiator and vision flags, usage log, token file |
| `test_routes.py` | Native, translated and OpenAI routes, count_tokens, stats, health |
| `test_bad_requests.py` | Malformed requests, request framing, Host / Origin / client key |
| `test_upstream_errors.py` | Copilot errors, retries, fallback, unreachable upstream |
| `test_connections.py` | Rate limit, manual approval, connection reuse, IPv6 and Unix-socket listeners |
| `test_upstream_link.py` | JSON requests to GitHub, HTTP(S)_PROXY and the CONNECT tunnel, the connection pool |
| `test_security.py` | The security scan: 10 controls that held (`SC1`-`SC10`) and 11 findings (`H1`-`H11`) |
| `test_auth.py` | Token file, editor login, device flow, the cached and background-refreshed Copilot token |
| `test_cli.py` | Where the GitHub token comes from, `start` and its banner, `auth`, `check-usage`, `--sandbox-self` |
| `test_docs.py` | The docs match the code: links, the README example output, every option and variable, defaults, limits, quoted messages |
| `test_fast_paths.py` | The shortcuts on the request path give the same results as the full work |

The checks of the former `test_offline.py` keep their ids (`T1`, `P3`, `SC10`, ...) in the assertion messages.

## Rules for changes

- **One file, standard library only.** Users download `copilot_proxy.py` on its own and run it. Don't split it into a
  package and don't add a dependency. Keep it working on Python 3.9.
- **Test first.** A fix or a feature comes with a test that fails without it. Say in the pull request what the test
  showed before the change. A speed-up comes with a before/after measurement.
- **No network in tests.** Use the fake upstream in `tests/helpers.py`. A fake server must read the whole request
  before it answers or closes the connection, or the test can fail at random.
- **Sonar.** No `http://` literal except for the proxy's own local listener or a local test server; mark that line
  `# NOSONAR` and give the reason in a comment on the line above. No broad `except` without a reason, and keep each
  function's cognitive complexity at 15 or below.

## Docs

The README, [docs/getting-started.md](docs/getting-started.md) and [docs/reference.md](docs/reference.md) are
written by hand. `tests/test_docs.py` fails when:

- a local link or anchor is broken;
- `examples/quickstart/quickstart.py` no longer prints what the README shows;
- the `-c` environment in Getting started differs from what the proxy prints;
- an option or environment variable has no row in the reference, or its default there is not the code's;
- a limit in the reference differs from the constant in the code;
- a message quoted in the troubleshooting table is not in the code;
- a test file has no row in the table above.

If you add an option or a variable, add its row to [docs/reference.md](docs/reference.md).
