"""Fixtures for every test: the fake Copilot upstream, and a clean state after each test."""

from __future__ import annotations

import os
import tempfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

import pytest

for _k in [k for k in os.environ if k.lower() in ("http_proxy", "https_proxy", "all_proxy")]:
    del os.environ[_k]  # the fake upstream is local: never through a proxy
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

from tests import helpers  # noqa: E402


@pytest.fixture(scope="session")
def base() -> Iterator[str]:
    """Base URL of the fake Copilot API, one for the whole run."""
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), helpers.Upstream)
    helpers.serve(upstream)
    helpers.SERVERS.remove(upstream)  # lives until the end of the run, not of the test
    yield f"http://127.0.0.1:{upstream.server_address[1]}"
    upstream.shutdown()
    upstream.server_close()


@pytest.fixture
def short_tmp() -> Iterator[Path]:
    """A temporary directory with a short path: a Unix socket path is limited to about 100 bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        yield Path(tmp)


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    """Stops the servers a test started and puts the fake upstream back to its normal answers."""
    helpers.reset_state()
    yield
    helpers.stop_servers()
    helpers.reset_state()


@pytest.fixture
def proxy(base: str) -> Any:
    """A proxy on 127.0.0.1 in front of the fake upstream, with the full model catalog loaded."""
    return helpers.start_proxy(base)
