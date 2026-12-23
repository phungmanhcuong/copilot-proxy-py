"""The command line: where the GitHub token comes from, `start` and its banner, `auth`, `check-usage`, sandbox."""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import stat
import sys
import threading
from pathlib import Path
from typing import Any, Callable

import pytest

import copilot_proxy as cp
from tests.helpers import FakeTokens, call, captured_log, catalog_for, copilot_token, msg

needs_unix_sockets = pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="no Unix sockets on this platform")
SANDBOX_EXEC = "/usr/bin/sandbox-exec"


def parse(*argv: str) -> argparse.Namespace:
    return cp.build_parser().parse_args(list(argv))


@pytest.fixture
def login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The token sources of resolve_github_token under the test's control. `works` says which saved tokens
    GitHub accepts, `editor` is the editor login, `device` counts device flows."""
    state: dict[str, Any] = {"works": set(), "editor": None, "device": 0, "file": tmp_path / "github_token"}

    def device_flow(path: Path, show_token: bool = False) -> str:
        state["device"] += 1
        state["device_args"] = (path, show_token)
        return "gho_device"

    monkeypatch.setattr(cp, "copilot_token_works", lambda token: (token in state["works"], 401))
    monkeypatch.setattr(cp, "token_from_copilot_config", lambda config_dir: state["editor"])
    monkeypatch.setattr(cp, "run_device_auth_flow", device_flow)
    monkeypatch.setenv("GH_TOKEN", " gho_env ")
    monkeypatch.setenv("GITHUB_TOKEN", "gho_env_2")
    return state


def token_for(login: dict[str, Any], *argv: str) -> str:
    return cp.resolve_github_token(parse("--token-file", str(login["file"]), *argv))


def test_token_order_option_then_file(login: dict[str, Any]) -> None:
    login["file"].write_text("gho_saved\n")
    login["works"] = {"gho_saved"}
    login["editor"] = "ghu_editor"
    assert token_for(login, "--use-env-token", "start", "-g", " gho_option ") == "gho_option"
    assert token_for(login, "--use-env-token", "start") == "gho_saved"
    assert login["device"] == 0


def test_token_order_rejected_file_then_editor_login(login: dict[str, Any]) -> None:
    login["file"].write_text("gho_revoked\n")
    login["editor"] = "ghu_editor"
    with captured_log() as log:
        assert token_for(login, "--use-env-token", "start") == "ghu_editor"
    assert "rejected (401)" in log.getvalue()
    assert "Using the existing Copilot editor login" in log.getvalue()


def test_token_order_environment_then_device_flow(login: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    login["editor"] = "ghu_editor"
    assert token_for(login, "--no-copilot-config", "--use-env-token", "start") == "gho_env"
    monkeypatch.delenv("GH_TOKEN")
    assert token_for(login, "--no-copilot-config", "--use-env-token", "start") == "gho_env_2"
    # the environment token is used only on request
    assert token_for(login, "--no-copilot-config", "start", "--show-token") == "gho_device"
    assert (login["device"], login["device_args"]) == (1, (login["file"], True))


def test_auth_command_runs_the_device_flow(login: dict[str, Any]) -> None:
    args = parse("--token-file", str(login["file"]), "auth")
    args.func(args)
    assert (login["device"], login["device_args"]) == (1, (login["file"], False))


def check_usage(monkeypatch: pytest.MonkeyPatch, answer: tuple[int, dict[str, Any]], *argv: str) -> None:
    monkeypatch.setattr(cp.TokenManager, "fetch_usage", lambda self: answer)
    args = parse("check-usage", "-g", "gho_x", *argv)
    args.func(args)


def test_check_usage_prints_plan_and_quotas(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    usage = {
        "copilot_plan": "individual_pro",
        "quota_reset_date": "2026-12-01",
        "quota_snapshots": {
            "chat": {"unlimited": True},
            "premium_interactions": {"remaining": 120, "entitlement": 300, "percent_remaining": 40},
            "odd": "not a quota",
        },
    }
    check_usage(monkeypatch, (200, usage))
    assert capsys.readouterr().out.splitlines() == [
        "Copilot plan: individual_pro",
        "Quota reset: 2026-12-01",
        "Quotas:",
        "  - chat: unlimited",
        "  - premium_interactions: 120/300 remaining (40.0%)",
    ]


def test_check_usage_without_quota_list_prints_the_answer(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    check_usage(monkeypatch, (200, {"login": "octocat"}))
    out = capsys.readouterr().out
    assert out.startswith("Copilot plan: unknown\n")
    assert json.loads(out.split("\n", 1)[1]) == {"login": "octocat"}


def test_check_usage_failure_exits_1(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        check_usage(monkeypatch, (401, {"message": "Bad credentials"}))
    assert exit_info.value.code == 1
    assert "Usage request failed (401)" in capsys.readouterr().err


def test_main_runs_the_command_and_reports_errors_in_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["copilot_proxy.py", "-v", "check-usage", "-g", "gho_x", "-a", "business"])
    monkeypatch.setattr(cp.TokenManager, "fetch_usage", lambda self: (200, {"copilot_plan": "business"}))
    cp.main()
    assert "Copilot plan: business" in capsys.readouterr().out

    def unreachable(_self: cp.TokenManager) -> tuple[int, dict[str, Any]]:
        raise cp.UpstreamError("Cannot reach https://api.github.com")

    monkeypatch.setattr(cp.TokenManager, "fetch_usage", unreachable)
    with pytest.raises(SystemExit, match="copilot_proxy: Cannot reach https://api.github.com"):
        cp.main()


def test_ctrl_c_while_waiting_for_the_login_is_no_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(*_args: Any, **_kw: Any) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr(cp, "run_device_auth_flow", interrupted)
    monkeypatch.setattr(sys, "argv", ["copilot_proxy.py", "auth"])
    try:
        with pytest.raises(SystemExit, match="copilot_proxy: stopped"):
            cp.main()
    except KeyboardInterrupt:  # would end the whole test run
        pytest.fail("Ctrl+C came through")


def test_main_needs_a_command(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["copilot_proxy.py"])
    with pytest.raises(SystemExit) as exit_info:
        cp.main()
    assert exit_info.value.code == 2
    assert "command" in capsys.readouterr().err


# -- start ------------------------------------------------------------------


@pytest.fixture
def account(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A GitHub login that works, and a Copilot API at the fake upstream."""
    real = cp.http_json_request

    def request(method: str, url: str, headers: Any = None, payload: Any = None) -> tuple[int, dict[str, Any]]:
        if url.startswith(cp.GITHUB_API_BASE_URL):
            return copilot_token("copilot-test")
        return real(method, url, headers, payload)

    monkeypatch.setattr(cp, "http_json_request", request)
    monkeypatch.setitem(cp.COPILOT_API_URLS, "individual", base)


def run_start(monkeypatch: pytest.MonkeyPatch, args: argparse.Namespace, probe: Callable[[Any], None]) -> list[Any]:
    """cmd_start with a server that runs until `probe(server)` returns, then gets Ctrl+C. Returns the signal
    handlers it installed."""
    handlers: list[Any] = []
    serve_forever = cp.socketserver.BaseServer.serve_forever

    def serve_during_probe(server: Any) -> None:
        loop = threading.Thread(target=serve_forever, args=(server, 0.02), daemon=True)
        loop.start()
        try:
            probe(server)
        finally:
            server.shutdown()
            loop.join()
        raise KeyboardInterrupt

    monkeypatch.setattr(cp.ProxyServer, "serve_forever", serve_during_probe)
    monkeypatch.setattr(cp.UnixProxyServer, "serve_forever", serve_during_probe)
    monkeypatch.setattr(signal, "signal", lambda signum, handler: handlers.append((signum, handler)))
    cp.cmd_start(args)
    return handlers


def never_serves(_server: Any) -> None:
    raise AssertionError("the proxy must not start")


@pytest.mark.usefixtures("account")
def test_start_tcp_with_generated_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    usage_log = tmp_path / "usage.jsonl"
    args = parse(
        *("start", "-g", "gho_x", "-p", "0", "--any-model", "-c", "--auth-token", "auto"),
        *("--usage-log", str(usage_log), "--cors-origin", "https://app.example", "--allow-host", "Proxy.Test"),
    )
    monkeypatch.setenv("COPILOT_PROXY_SANDBOXED", "1")  # a stray variable: this run is not sandboxed
    seen: dict[str, Any] = {}

    def probe(server: Any) -> None:
        key = {"x-api-key": server.auth_token}
        seen["key"] = server.auth_token
        seen["status"] = (
            call(server, "GET", "/v1/models")[0],
            call(server, "GET", "/v1/models", headers=key)[0],
            call(server, "GET", "/v1/models", headers={**key, "Host": "proxy.test"})[0],
            call(server, "GET", "/v1/models", headers={**key, "Host": "other.test"})[0],
            call(server, "POST", "/v1/messages", msg(), headers=key)[0],
        )
        seen["settings"] = (server.cors_origins, server.context_edit, server.mode)

    handlers = run_start(monkeypatch, args, probe)
    out = capsys.readouterr().out
    assert seen["status"] == (401, 200, 200, 403, 200)
    assert seen["settings"] == ({"https://app.example"}, "auto", "auto")
    assert len(seen["key"]) >= 32
    assert "Copilot proxy listening on http://127.0.0.1:0\n" in out  # no "(inside macOS sandbox-exec)"
    assert "COPILOT_PROXY_SANDBOXED" not in os.environ
    assert "Client key: required" in out
    assert "Chat models (2): claude-sonnet-5.6, gpt-test" in out
    assert "native /v1/messages models: claude-sonnet-5.6" in out
    assert f"usage log: {usage_log}" in out
    for setting in (
        "ANTHROPIC_BASE_URL=http://127.0.0.1:0",
        f"ANTHROPIC_AUTH_TOKEN={seen['key']}",
        "ANTHROPIC_MODEL=claude-sonnet-5.6",
        "CLAUDE_CODE_AUTO_MODE_SERVER=0",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW=200000",
    ):
        assert setting in out
    assert "Or put this in .claude/settings.json (keep it out of git: it holds the proxy key):" in out
    assert out.rstrip().endswith("Shutting down...")
    assert json.loads(usage_log.read_text())["route"] == "native"
    signum, on_term = handlers[0]
    assert signum == signal.SIGTERM
    with pytest.raises(KeyboardInterrupt):  # SIGTERM stops the proxy the same way as Ctrl+C
        on_term(signum, None)


@needs_unix_sockets
@pytest.mark.usefixtures("account")
def test_start_on_a_unix_socket_with_sandbox_settings(
    short_tmp: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = short_tmp / "run" / "proxy.sock"
    token_file = short_tmp / "login" / "github_token"
    args = parse(
        *("--token-file", str(token_file), "--no-copilot-config"),
        *("start", "-g", "gho_x", "--unix-socket", str(path), "-c", "--sandbox"),
    )
    seen: dict[str, Any] = {}

    def probe(server: Any) -> None:
        seen["mode"] = stat.S_IMODE(path.stat().st_mode)
        seen["check_host"] = server.check_host

    with captured_log() as log:
        run_start(monkeypatch, args, probe)
    out = capsys.readouterr().out
    assert (seen["mode"], seen["check_host"], path.exists()) == (0o600, False, False)
    assert f"Copilot proxy listening on unix socket {path}" in out
    assert "Client key: none (socket is mode 0600: only your user can connect)" in out
    assert "Models: only claude-sonnet-5.6, claude-opus-5.6, claude-haiku-5.5" in out
    assert "does not list claude-opus-5.6, claude-haiku-5.5" in log.getvalue()
    export = next(line for line in out.splitlines() if line.startswith("  export "))
    assert f"ANTHROPIC_UNIX_SOCKET={path}" in export
    assert "ANTHROPIC_BASE_URL=http://localhost" in export
    settings = json.loads(out.split(".claude/settings.json:\n")[1].split("\n\nCtrl+C")[0])
    assert settings["env"]["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1"
    assert not {"ANTHROPIC_UNIX_SOCKET", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN"} & set(settings["env"])
    assert str(token_file) in settings["sandbox"]["filesystem"]["denyRead"]
    assert f"Read(/{token_file})" in settings["permissions"]["deny"]


@pytest.mark.usefixtures("account")
@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (("-H", "192.168.1.5"), "refusing to listen on 192.168.1.5 without a client key"),
        (("-m", "gpt-4.1"), "gpt-4.1: only claude-sonnet-5.6"),
        (("--context-edit", "off", "--mode", "native"), "must be one of auto, off, tools, thinking, both"),
    ],
)
def test_start_refuses(argv: tuple[str, ...], message: str, monkeypatch: pytest.MonkeyPatch) -> None:
    args = parse("start", "-g", "gho_x", "-p", "0", *argv)
    if "--context-edit" in argv:
        args.context_edit = "everything"  # as from COPILOT_PROXY_CONTEXT_EDIT, which argparse does not check
    with pytest.raises(SystemExit, match=message):
        run_start(monkeypatch, args, never_serves)


@pytest.mark.usefixtures("account")
def test_start_port_in_use(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    port = base.rsplit(":", 1)[1]  # the fake upstream listens there
    with pytest.raises(SystemExit, match=f"cannot listen on 127.0.0.1:{port}"):
        run_start(monkeypatch, parse("start", "-g", "gho_x", "-p", port), never_serves)


def banner(base: str, capsys: pytest.CaptureFixture[str], *argv: str, auth: str | None = None) -> str:
    tm = FakeTokens(base)
    cp.print_banner(parse("start", *argv), tm, catalog_for(tm), "http://127.0.0.1:4141", None, auth)
    return capsys.readouterr().out


def test_banner_without_claude_code_settings(
    base: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = banner(base, capsys, "--context-edit", "off")
    assert "Client key: none (any local process can use this proxy; see --auth-token)" in out
    assert "Upstream: https://api.githubcopilot.com\n" in out
    assert "context editing: off\n" in out
    assert "ANTHROPIC_BASE_URL" not in out
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.local:3128")
    out = banner(base, capsys, auth="k3y")
    assert "Upstream: https://api.githubcopilot.com via HTTP proxy proxy.local:3128" in out
    assert "Client key (send as Authorization: Bearer or x-api-key): k3y" in out
    assert "context editing: auto (on Haiku only: above 100000 input tokens" in out


def test_banner_lines() -> None:
    args = parse("start", "--context-edit", "off", "--mode", "translate", "--count-tokens", "estimate")
    assert cp.route_summary(args, []) == (
        "Messages route: translate (native /v1/messages models: none); count_tokens: estimate; context editing: off"
    )
    args = parse("start", "--context-edit", "both", "--usage-log", "u.jsonl")
    line = cp.route_summary(args, ["a", "b"])
    assert "native /v1/messages models: a, b)" in line
    assert f"context editing: both (above {cp.CLEAR_TRIGGER} input tokens" in line
    assert line.endswith("; usage log: u.jsonl")
    assert [cp.client_key_summary(sock, auth) for sock, auth in ((None, "k"), ("/s", "k"), ("/s", None))] == [
        "Client key: required",
        "Client key: required",
        "Client key: none (socket is mode 0600: only your user can connect)",
    ]


def test_models_line(base: str) -> None:
    tm = FakeTokens(base)
    assert cp.models_summary(catalog_for(tm), ["a", "b"]) == "Chat models (2): a, b"
    with captured_log() as log:
        line = cp.models_summary(catalog_for(tm, any_model=False), [])
    assert line.startswith("Models: only claude-sonnet-5.6, claude-opus-5.6, claude-haiku-5.5 (every request")
    assert "does not list claude-opus-5.6, claude-haiku-5.5" in log.getvalue()


def test_claude_code_help_for_tcp_and_for_a_unix_socket(base: str, tmp_path: Path) -> None:
    catalog = catalog_for(FakeTokens(base))
    url = "http://127.0.0.1:4141"
    run, settings = cp.claude_code_help(parse("start", "-c"), catalog, url, None, "k3y")
    assert run.startswith("\nRun Claude Code in another terminal:\n  ANTHROPIC_BASE_URL=http://127.0.0.1:4141 ")
    assert "ANTHROPIC_AUTH_TOKEN=k3y" in run and run.endswith(" claude")
    assert settings.startswith("\nOr put this in .claude/settings.json (keep it out of git: it holds the proxy key):")
    assert json.loads(settings.split(":\n", 1)[1])["env"]["ANTHROPIC_AUTH_TOKEN"] == "k3y"
    args = parse("--token-file", str(tmp_path / "login" / "github_token"), "start", "-c", "--sandbox")
    run, export, settings = cp.claude_code_help(args, catalog, "http://localhost", "/run/p.sock", None)
    assert "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1" in run
    assert export.endswith(
        "  export ANTHROPIC_UNIX_SOCKET=/run/p.sock ANTHROPIC_BASE_URL=http://localhost ANTHROPIC_AUTH_TOKEN=dummy"
    )
    assert settings.startswith("\nand put this in .claude/settings.json:\n")
    written = json.loads(settings.split(":\n", 1)[1])
    assert written["sandbox"]["enabled"] is True
    assert "ANTHROPIC_BASE_URL" not in written["env"]


def test_start_checks_before_anything_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    cp.check_start_args(parse("start"))
    monkeypatch.delattr(cp.socketserver, "UnixStreamServer", raising=False)
    with pytest.raises(SystemExit, match="--unix-socket is not available on this platform"):
        cp.check_start_args(parse("start", "--unix-socket", "/run/p.sock"))


def test_values_from_the_environment_are_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    # COPILOT_PROXY_MODE=natve started, and sent every request over the translated route without a word
    for name, message in (("MODE", "--mode / COPILOT_PROXY_MODE must be one of auto, native, translate"),
                          ("COUNT_TOKENS", "COPILOT_PROXY_COUNT_TOKENS must be one of auto, native, estimate"),
                          ("CONTEXT_EDIT", "COPILOT_PROXY_CONTEXT_EDIT must be one of auto, off, tools")):
        with monkeypatch.context() as env:
            env.setenv(f"COPILOT_PROXY_{name}", "natve")
            with pytest.raises(SystemExit, match=message):
                cp.check_start_args(parse("start"))
    monkeypatch.setenv("COPILOT_PROXY_AUTH_TOKEN", " ")  # a key was asked for: never start open to all instead
    with pytest.raises(SystemExit, match="COPILOT_PROXY_AUTH_TOKEN is empty"):
        cp.check_start_args(parse("start"))


def test_port_out_of_range_is_one_line() -> None:
    with pytest.raises(SystemExit, match="cannot listen on 127.0.0.1:70000"):
        cp.build_server(parse("start", "-p", "70000"), *[None] * 4)


def test_build_server_on_every_interface_warns(base: str) -> None:
    tm = FakeTokens(base)
    args = parse("start", "-H", "0.0.0.0", "-p", "0", "--auth-token", "k", "--context-edit", "off", "--mode", "native")
    with captured_log() as log:
        server, sock, url = cp.build_server(args, tm, catalog_for(tm), cp.RequestGuard(None, False, False), "k")
    try:
        assert (sock, url, server.check_host, server.auth_token) == (None, "http://0.0.0.0:0", False, "k")
        assert (server.context_edit, server.mode, server.count_mode) == ("off", "native", "auto")
        assert "Bound to 0.0.0.0: any Host is accepted" in log.getvalue()
    finally:
        server.server_close()


def test_tcp_server_base_url_for_ipv6(base: str) -> None:
    tm = FakeTokens(base)
    guard = cp.RequestGuard(None, False, False)
    try:
        server, url = cp.tcp_server(parse("start", "-H", "::1", "-p", "0"), tm, catalog_for(tm), guard, None)
    except SystemExit:
        pytest.skip("no IPv6 loopback on this machine")
    server.server_close()
    assert url == "http://[::1]:0"


def test_start_with_sandbox_self_goes_through_the_sandbox_check(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[argparse.Namespace] = []

    def stop_here(args: argparse.Namespace) -> None:
        seen.append(args)
        raise SystemExit("stopped by the test")

    monkeypatch.setattr(cp, "reexec_sandboxed", stop_here)
    args = parse("start", "--sandbox-self")
    with pytest.raises(SystemExit, match="stopped by the test"):
        cp.cmd_start(args)
    assert seen == [args]


def test_claude_code_env_with_forced_models(base: str) -> None:
    catalog = catalog_for(FakeTokens(base))
    env = cp.claude_code_env("http://127.0.0.1:4141", catalog, "gpt-test", "gpt-test", subagent="claude-sonnet-5.6")
    assert (env["ANTHROPIC_MODEL"], env["ANTHROPIC_DEFAULT_HAIKU_MODEL"], env["CLAUDE_CODE_SUBAGENT_MODEL"]) == (
        "gpt-test",
        "gpt-test",
        "claude-sonnet-5.6",
    )
    assert "CLAUDE_CODE_AUTO_COMPACT_WINDOW" not in env  # Copilot lists no prompt limit for gpt-test


# -- sandbox ------------------------------------------------------------------


def sandbox_args(tmp: Path, *argv: str) -> argparse.Namespace:
    paths = ("--token-file", str(tmp / "login" / "github_token"), "--copilot-config-dir", str(tmp / "editor"))
    return parse(*paths, "start", "--sandbox-self", *argv)


def test_sandbox_profile_opens_only_the_proxy_files(tmp_path: Path) -> None:
    args = sandbox_args(tmp_path, "--usage-log", str(tmp_path / "log" / "u.jsonl"), "--unix-socket", "/run/p/p.sock")
    profile = cp.self_sandbox_profile(args).splitlines()
    home = cp.real_home()
    assert profile[:3] == ["(version 1)", "(allow default)", f'(deny file-read* file-write* (subpath "{home}"))']
    writable = profile[4]
    assert writable.startswith("(allow file-write* ")
    for path in (tmp_path / "login", tmp_path / "log" / "u.jsonl", Path("/run/p")):
        assert f'(subpath "{path}")' in writable
    assert str(tmp_path / "editor") not in writable  # the editor login is read, never written
    assert f'(subpath "{tmp_path / "editor"}")' in profile[3]
    assert profile[-2] == "(deny process-exec*)"
    assert f'(literal "{os.path.realpath(sys.executable)}")' in profile[-1]


@pytest.mark.parametrize("option", ["--token-file", "--usage-log", "--unix-socket"])
def test_sandbox_profile_refuses_files_directly_in_the_home_directory(option: str, tmp_path: Path) -> None:
    home = cp.real_home()
    args = sandbox_args(tmp_path, "--usage-log", str(tmp_path / "u.jsonl"))
    setattr(args, option.strip("-").replace("-", "_"), home if option == "--usage-log" else f"{home}/proxy.file")
    with pytest.raises(SystemExit, match="would open the whole home directory"):
        cp.self_sandbox_profile(args)


def test_home_unreadable_only_on_permission_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def listdir(error: type[Exception] | None) -> Callable[[str], list[str]]:
        def fake(_path: str) -> list[str]:
            if error:
                raise error("no")
            return []

        return fake

    results = []
    for error in (None, PermissionError, FileNotFoundError):
        monkeypatch.setattr(os, "listdir", listdir(error))
        results.append(cp._home_unreadable())
    assert results == [False, True, False]


def test_sandbox_variable_alone_proves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COPILOT_PROXY_SANDBOXED", "1")
    monkeypatch.setattr(cp, "_home_unreadable", lambda: False)
    with pytest.raises(SystemExit, match="not running inside the sandbox"):
        cp.reexec_sandboxed(sandbox_args(tmp_path))
    monkeypatch.setattr(cp, "_home_unreadable", lambda: True)
    assert cp.reexec_sandboxed(sandbox_args(tmp_path)) is None  # inside the sandbox: go on and start


def test_sandbox_self_needs_macos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COPILOT_PROXY_SANDBOXED", "0")
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(SystemExit, match="needs macOS sandbox-exec"):
        cp.reexec_sandboxed(sandbox_args(tmp_path))


def test_sandbox_self_starts_the_proxy_again_under_sandbox_exec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exists = Path.exists
    executed: list[tuple[str, list[str]]] = []
    monkeypatch.setenv("COPILOT_PROXY_SANDBOXED", "0")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "exists", lambda self: str(self) == SANDBOX_EXEC or exists(self))
    monkeypatch.setattr(os, "execv", lambda path, argv: executed.append((path, argv)))
    monkeypatch.setattr(sys, "argv", ["copilot_proxy.py", "start", "--sandbox-self", "-p", "4142"])
    socket_path = tmp_path / "run" / "p.sock"
    args = sandbox_args(tmp_path, "--usage-log", str(tmp_path / "log" / "u.jsonl"), "--unix-socket", str(socket_path))
    with captured_log() as log:
        cp.reexec_sandboxed(args)
    path, argv = executed[0]
    assert (path, argv[:2], argv[3:5]) == (
        SANDBOX_EXEC,
        ["sandbox-exec", "-p"],
        [os.path.realpath(sys.executable), "-I"],
    )
    assert argv[2] == cp.self_sandbox_profile(args)
    assert argv[5:] == [os.path.realpath("copilot_proxy.py"), "start", "-p", "4142", "--sandbox-self"]
    assert os.environ["COPILOT_PROXY_SANDBOXED"] == "1"
    # created before the sandbox closes the home directory; the login and socket directories are private
    modes = [stat.S_IMODE((tmp_path / name).stat().st_mode) for name in ("login", "run")]
    assert (modes, (tmp_path / "log").is_dir()) == ([0o700, 0o700], True)
    assert "sandbox profile: (version 1)" in log.getvalue()


def test_home_directory_sign_in_the_login_options(monkeypatch: pytest.MonkeyPatch) -> None:
    # the login is saved where the printed sandbox settings protect it, not in a directory called "~"
    monkeypatch.setenv("HOME", "/home/me")
    args = parse("--token-file=~/x/token", "--copilot-config-dir=~/cfg", "start")
    assert (args.token_file, args.copilot_config_dir) == ("/home/me/x/token", "/home/me/cfg")
    assert set(cp.secret_paths(args)) >= {args.token_file, args.copilot_config_dir}
