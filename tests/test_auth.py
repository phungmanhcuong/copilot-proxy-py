"""GitHub login: token file, editor login, device flow, and the Copilot token that is cached and refreshed."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
from pathlib import Path
from typing import Any

import pytest

import copilot_proxy as cp
from tests import helpers
from tests.helpers import FakeGitHub, captured_log, copilot_token

DEVICE = {
    "device_code": "dev-1",
    "user_code": "ABCD-1234",
    "verification_uri": "https://github.com/login/device",
    "interval": 1,
    "expires_in": 60,
}
PENDING = (200, {"error": "authorization_pending"})


def github(monkeypatch: pytest.MonkeyPatch, *answers: tuple[int, dict[str, Any]]) -> FakeGitHub:
    fake = FakeGitHub(*answers)
    monkeypatch.setattr(cp, "http_json_request", fake)
    return fake


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The waits the code asks for, without waiting."""
    asked: list[float] = []
    monkeypatch.setattr(cp.time, "sleep", asked.append)
    return asked


def test_default_paths_follow_xdg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", "/data")
    monkeypatch.setenv("XDG_CONFIG_HOME", "/config")
    assert cp.default_token_path() == Path("/data/copilot-api/github_token")
    assert cp.default_copilot_config_dir() == Path("/config/github-copilot")
    monkeypatch.delenv("XDG_DATA_HOME")
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert cp.default_token_path() == Path.home() / ".local" / "share" / "copilot-api" / "github_token"
    assert cp.default_copilot_config_dir() == Path.home() / ".config" / "github-copilot"


def test_token_file_is_replaced_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    token = tmp_path / "login" / "github_token"
    cp.save_github_token(token, "gho_first")

    def fail(_src: Any, _dst: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        cp.save_github_token(token, "gho_second")
    # the old token is still there and the temporary file is gone
    assert cp.load_github_token(token) == "gho_first"
    assert [p.name for p in token.parent.iterdir()] == ["github_token"]


def test_empty_token_file_is_no_token(tmp_path: Path) -> None:
    (tmp_path / "github_token").write_text("  \n")
    assert cp.load_github_token(tmp_path / "github_token") is None


def test_private_dir_warns_when_others_can_write(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    with captured_log() as log:
        cp.private_dir(shared)
        cp.private_dir(tmp_path / "new" / "private")
    assert "shared is writable by other users" in log.getvalue()
    assert log.getvalue().count("writable") == 1
    assert stat.S_IMODE((tmp_path / "new" / "private").stat().st_mode) == 0o700


def test_copilot_token_works(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = github(monkeypatch, (200, {"token": "t"}), (401, {"message": "Bad credentials"}), (200, {}))
    assert [cp.copilot_token_works("gho_x") for _ in range(3)] == [(True, 200), (False, 401), (False, 200)]
    method, url, headers, _ = fake.calls[0]
    assert (method, url, headers["Authorization"]) == (
        "GET",
        "https://api.github.com/copilot_internal/v2/token",
        "token gho_x",
    )


def test_copilot_token_check_tells_an_outage_from_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    github(monkeypatch, (0, {"error": "TimeoutError: timed out"}))
    with pytest.raises(cp.UpstreamError, match="Cannot reach https://api.github.com: TimeoutError"):
        cp.copilot_token_works("gho_x")
    # GitHub is there but cannot answer: a new device login would not help
    github(monkeypatch, (503, {"error": "Unicorn!"}), (429, {}))
    for status in (503, 429):
        with pytest.raises(cp.UpstreamError, match=f"cannot check the login now .{status}."):
            cp.copilot_token_works("gho_x")


def test_editor_login_first_working_token_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    apps = {"github.com:Iv1.b507": {"user": "octocat", "oauth_token": "ghu_expired", "note": "ghx_not_a_token"}}
    hosts = {"github.com": {"oauth_token": "gho_good"}, "other": [{"oauth_token": "ghp_never_tried"}]}
    (tmp_path / "apps.json").write_text(json.dumps(apps))
    (tmp_path / "hosts.json").write_text(json.dumps(hosts))
    tried: list[str] = []

    def works(token: str) -> tuple[bool, int]:
        tried.append(token)
        return (token == "gho_good", 200 if token == "gho_good" else 401)

    monkeypatch.setattr(cp, "copilot_token_works", works)
    with captured_log() as log:
        found = cp.token_from_copilot_config(tmp_path)
    assert (found, tried) == ("gho_good", ["ghu_expired", "gho_good"])
    assert "ghu_expired" not in log.getvalue()  # only the first four characters of a token are logged


def test_editor_login_missing_or_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cp, "copilot_token_works", lambda token: (False, 401))
    assert cp.token_from_copilot_config(tmp_path / "none") is None
    (tmp_path / "apps.json").write_text("{not json")
    (tmp_path / "hosts.json").write_text(json.dumps({"github.com": {"oauth_token": "gho_rejected"}}))
    with captured_log() as log:
        assert cp.token_from_copilot_config(tmp_path) is None
    assert "Cannot read" in log.getvalue()
    assert "apps.json" in log.getvalue()


def test_device_flow_waits_slows_down_and_saves_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    fake = github(
        monkeypatch,
        (200, DEVICE),
        PENDING,
        (200, {"error": "slow_down"}),
        (0, {"error": "network down"}),  # a network error waits for the next poll
        (200, {"access_token": "gho_new"}),
    )
    token_file = tmp_path / "login" / "github_token"
    assert cp.run_device_auth_flow(token_file) == "gho_new"
    assert sleeps == [1, 1, 6, 6]  # slow_down adds 5 seconds (RFC 8628)
    assert cp.load_github_token(token_file) == "gho_new"
    start, poll = fake.calls[0], fake.calls[1]
    assert (start[1], start[3]["client_id"], start[3]["scope"]) == (
        "https://github.com/login/device/code",
        cp.GITHUB_CLIENT_ID,
        "read:user",
    )
    assert (poll[1], poll[3]["device_code"], poll[3]["grant_type"]) == (
        "https://github.com/login/oauth/access_token",
        "dev-1",
        "urn:ietf:params:oauth:grant-type:device_code",
    )
    shown = capsys.readouterr().out
    assert "https://github.com/login/device" in shown
    assert "ABCD-1234" in shown
    assert "gho_new" not in shown


def test_device_flow_shows_the_token_only_on_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    github(monkeypatch, (200, DEVICE), (200, {"access_token": "gho_new"}))
    cp.run_device_auth_flow(tmp_path / "github_token", show_token=True)
    assert "GitHub token: gho_new" in capsys.readouterr().out
    assert sleeps == [1]


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ([(500, {"error": "oops"})], r"device flow start failed \(500\)"),
        ([(200, {"interval": 5})], "device flow start failed"),
        ([(200, DEVICE), (200, {"error": "expired_token"})], "device flow failed: .*expired_token"),
        ([(200, DEVICE), (200, {"error": "access_denied"})], "device flow failed: .*access_denied"),
        ([(200, {**DEVICE, "expires_in": 0})], "timed out"),
    ],
)
def test_device_flow_failures(
    answers: list[tuple[int, dict[str, Any]]],
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
) -> None:
    github(monkeypatch, *answers)
    with pytest.raises(cp.UpstreamError, match=message):
        cp.run_device_auth_flow(tmp_path / "github_token")
    assert not (tmp_path / "github_token").exists()
    assert len(sleeps) <= 1


def test_copilot_token_is_cached_until_a_minute_before_it_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = github(monkeypatch, copilot_token("c1"), copilot_token("c2", lifetime=30), copilot_token("c3"))
    tm = cp.TokenManager("gho_x")
    assert [tm.get_token()[0] for _ in range(3)] == ["c1", "c1", "c1"]
    assert len(fake.calls) == 1
    assert tm.get_token(force_refresh=True)[0] == "c2"
    assert tm.get_token()[0] == "c3"  # c2 had 30 seconds left: replaced before use
    assert fake.calls[0][2]["Authorization"] == "token gho_x"


def test_copilot_token_without_expiry_uses_refresh_in(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = github(monkeypatch, (200, {"token": "c1", "refresh_in": 600, "expires_at": 5}), copilot_token("c2"))
    tm = cp.TokenManager("gho_x")
    assert [tm.get_token()[0], tm.get_token()[0]] == ["c1", "c1"]
    assert len(fake.calls) == 1


def test_parallel_requests_share_one_token_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    exchanges: list[str] = []

    def slow_exchange(*_args: Any, **_kwargs: Any) -> tuple[int, dict[str, Any]]:
        exchanges.append("x")
        time.sleep(0.05)
        return copilot_token(f"c{len(exchanges)}")

    monkeypatch.setattr(cp, "http_json_request", slow_exchange)
    tm = cp.TokenManager("gho_x")
    got: list[str] = []
    threads = [threading.Thread(target=lambda: got.append(tm.get_token()[0])) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert (got, len(exchanges)) == (["c1"] * 8, 1)


def test_slow_refresh_does_not_hold_up_requests_with_a_good_token(monkeypatch: pytest.MonkeyPatch) -> None:
    github(monkeypatch, copilot_token("c1", lifetime=1000))
    tm = cp.TokenManager("gho_x")
    tm.get_token()
    asked, answer = threading.Event(), threading.Event()
    exchanges: list[str] = []

    def hanging_exchange(*_args: Any, **_kwargs: Any) -> tuple[int, dict[str, Any]]:
        exchanges.append("x")
        asked.set()
        assert answer.wait(5)
        return copilot_token("c2")

    monkeypatch.setattr(cp, "http_json_request", hanging_exchange)
    got: list[str] = []
    refused = [threading.Thread(target=lambda: got.append(tm.get_token(force_refresh=True)[0])) for _ in range(8)]
    for t in refused:
        t.start()
    assert asked.wait(5)
    started = time.monotonic()
    release = threading.Timer(1, answer.set)
    release.start()
    assert (tm.get_token()[0], time.monotonic() - started < 0.5) == ("c1", True)
    for t in refused:
        t.join()
    # eight requests refused with 401 at the same time: one exchange, not eight
    assert (got, len(exchanges)) == (["c2"] * 8, 1)


def test_late_401_answers_do_not_throw_the_new_token_away(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = github(monkeypatch, *(copilot_token(f"c{i}") for i in range(1, 9)))
    tm = cp.TokenManager("gho_x")
    tm.get_token()
    monkeypatch.setattr(cp, "trusted_api_url", lambda url: base)
    guard = cp.RequestGuard(None, False, False)
    server = helpers.serve(cp.ProxyServer(("127.0.0.1", 0), tm, cp.ModelCatalog(tm), guard, False, mode="native"))
    post = cp.UpstreamPool.post

    def refuses_c1(self: Any, _base: str, path: str, headers: dict[str, str], body: bytes) -> Any:
        if headers["Authorization"] == "Bearer c1":
            tm.get_token(refused="c1")  # another request had its 401 first and has replaced the token since
            helpers.STATE["script"] = ["401"]
        return post(self, base, path, headers, body)

    monkeypatch.setattr(cp.UpstreamPool, "post", refuses_c1)
    assert helpers.call(server, "POST", "/v1/messages", helpers.msg())[0] == 200
    assert (tm.get_token()[0], len(fake.calls)) == ("c2", 2)


def test_token_and_expiry_are_replaced_together(monkeypatch: pytest.MonkeyPatch) -> None:
    api = {"api": "https://api.githubcopilot.com"}
    github(monkeypatch, copilot_token("c1", lifetime=0.05, endpoints=api), copilot_token("c2", endpoints=api))
    tm = cp.TokenManager("gho_x")
    tm.get_token()
    time.sleep(0.1)
    got: list[str] = []
    trusted = cp.trusted_api_url

    def meanwhile(url: Any) -> Any:  # called in the middle of the exchange
        reader = threading.Thread(target=lambda: got.append(tm.get_token()[0]))
        reader.start()
        reader.join(0.2)
        return trusted(url)

    monkeypatch.setattr(cp, "trusted_api_url", meanwhile)
    tm.get_token()
    time.sleep(0.1)
    assert set(got) == {"c2"}, "a request got the expired token"


def test_parallel_requests_share_one_failed_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    tries: list[str] = []

    def slow_failure(*_args: Any, **_kwargs: Any) -> tuple[int, dict[str, Any]]:
        tries.append("x")
        time.sleep(0.3)
        return 0, {"error": "TimeoutError: timed out"}

    monkeypatch.setattr(cp, "http_json_request", slow_failure)
    tm = cp.TokenManager("gho_x")
    errors: list[str] = []

    def request() -> None:
        try:
            tm.get_token()
        except cp.UpstreamError as exc:
            errors.append(str(exc))

    threads = [threading.Thread(target=request) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert (len(tries), len(errors), "timed out" in errors[-1]) == (1, 8, True)
    with pytest.raises(cp.UpstreamError):
        tm.get_token()
    assert len(tries) == 2  # a later request tries again


def test_token_is_used_until_it_expires_when_github_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    github(monkeypatch, copilot_token("c1", lifetime=40), (503, {"error": "down"}))
    tm = cp.TokenManager("gho_x")
    assert [tm.get_token()[0] for _ in range(2)] == ["c1", "c1"]
    with pytest.raises(cp.UpstreamError):  # Copilot refused it (401): it is no good any more
        tm.get_token(force_refresh=True)


def test_token_exchange_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    github(monkeypatch, (401, {"message": "Bad credentials"}))
    with pytest.raises(cp.UpstreamError, match=r"token exchange failed \(401\).*Bad credentials"):
        cp.TokenManager("gho_x").get_token()


def test_api_address_by_account_type_and_from_github(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cp.TokenManager("gho_x", "business").api_base_url == "https://api.business.githubcopilot.com"
    assert cp.TokenManager("gho_x", "unknown").api_base_url == "https://api.githubcopilot.com"
    github(monkeypatch, copilot_token(endpoints={"api": "https://copilot-api.acme.ghe.com/"}))
    tm = cp.TokenManager("gho_x")
    assert tm.get_token() == ("copilot-1", "https://copilot-api.acme.ghe.com")
    assert tm.api_base_url == "https://copilot-api.acme.ghe.com"
    assert cp.trusted_api_url("https://user@api.githubcopilot.com") is None
    assert cp.trusted_api_url("https://[bad") is None


def test_copilot_token_is_logged_only_with_show_token(monkeypatch: pytest.MonkeyPatch) -> None:
    github(monkeypatch, copilot_token("secret-copilot-token"))
    with captured_log() as log:
        cp.TokenManager("gho_x").get_token()
        hidden = log.getvalue()
        cp.TokenManager("gho_x", show_token=True).get_token()
    assert "secret-copilot-token" not in hidden
    assert "Copilot token: secret-copilot-token" in log.getvalue()


class ScriptedStop:
    """In place of the manager's stop event: wait() returns the scripted values and keeps the timeouts."""

    def __init__(self, *results: bool):
        self.results = list(results)
        self.timeouts: list[float] = []

    def is_set(self) -> bool:
        return not self.results

    def wait(self, timeout: float) -> bool:
        self.timeouts.append(timeout)
        return self.results.pop(0)


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[threading.Thread]:
    """The threads started during the test."""
    threads: list[threading.Thread] = []

    class Recorded(threading.Thread):
        def start(self) -> None:
            threads.append(self)
            super().start()

    monkeypatch.setattr(threading, "Thread", Recorded)
    return threads


def test_background_refresh_before_expiry_and_after_a_failure(
    monkeypatch: pytest.MonkeyPatch, started: list[threading.Thread]
) -> None:
    fake = github(monkeypatch, copilot_token("c1", lifetime=1000), copilot_token("c2"), (500, {"error": "down"}))
    tm = cp.TokenManager("gho_x")
    # wait 1: refresh (c2); wait 2: refresh fails; wait 3: the pause after a failure; wait 4: stopped
    tm._stop = ScriptedStop(False, False, False, True)
    with captured_log() as log:
        tm.start_background_refresh()
        started[0].join(timeout=5)
    waits = tm._stop.timeouts
    assert len(fake.calls) == 3
    assert 900 < waits[0] <= 910  # 90 seconds before the token expires
    assert waits[2] == 30.0
    assert "Background token refresh failed" in log.getvalue()
    assert tm.get_token()[0] == "c2"  # the token from before the failure is still used


def test_background_refresh_stops(monkeypatch: pytest.MonkeyPatch, started: list[threading.Thread]) -> None:
    github(monkeypatch, copilot_token(lifetime=10))
    tm = cp.TokenManager("gho_x")
    tm.start_background_refresh()
    thread = started[0]
    assert (thread.name, thread.daemon, thread.is_alive()) == ("copilot-token-refresh", True, True)
    tm.stop()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_usage_request_and_copilot_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = github(monkeypatch, (200, {"copilot_plan": "pro"}))
    assert cp.TokenManager("gho_x").fetch_usage() == (200, {"copilot_plan": "pro"})
    assert (fake.calls[0][1], fake.calls[0][2]["Authorization"]) == (
        "https://api.github.com/copilot_internal/user",
        "token gho_x",
    )
    user = cp.TokenManager.copilot_headers("c1")
    agent = cp.TokenManager.copilot_headers("c1", is_agent=True, is_vision=True)
    assert (user["Authorization"], user["X-Initiator"], "Copilot-Vision-Request" in user) == (
        "Bearer c1",
        "user",
        False,
    )
    assert (agent["X-Initiator"], agent["Copilot-Vision-Request"]) == ("agent", "true")
    assert (user["Editor-Version"], user["X-GitHub-Api-Version"]) == (cp.EDITOR_VERSION, cp.COPILOT_API_VERSION)
    assert user["X-Request-Id"] != agent["X-Request-Id"]


def test_damaged_login_is_refused_without_showing_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cp, "GITHUB_API_BASE_URL", "http://127.0.0.1:1")
    with pytest.raises(cp.UpstreamError, match="line break inside; log in again") as error:
        cp.copilot_token_works("gho_first\nsecond")
    assert "gho_" not in str(error.value)
