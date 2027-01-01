#!/usr/bin/env python3
"""Offline regression tests for PND login cooldown classification."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
CEZ_DIR = ROOT / "custom_components" / "cez"
if str(CEZ_DIR) not in sys.path:
    sys.path.insert(0, str(CEZ_DIR))

from api import CezApiError, CezDistribuceApiClient  # noqa: E402


class FakeResponse:
    def __init__(self, status: int, host: str, html: str) -> None:
        self.status = status
        self.url = SimpleNamespace(scheme="https", host=host, path="/cas/login")
        self._html = html

    async def text(self) -> str:
        return self._html

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


class FakeSession:
    def __init__(self, post_response: FakeResponse) -> None:
        self.post_response = post_response

    def get(self, url: str) -> FakeResponse:
        return FakeResponse(
            200,
            "mepas.cez.cz",
            '<form><input name="execution" value="token">'
            '<input type="password"></form>',
        )

    def post(self, url: object, data: dict[str, str]) -> FakeResponse:
        return self.post_response


async def check_cooldown(post_response: FakeResponse) -> float | None:
    client = CezDistribuceApiClient("user", "password", session=None)  # type: ignore[arg-type]
    try:
        await client._pnd_login(FakeSession(post_response))  # noqa: SLF001
    except CezApiError:
        pass
    return client._pnd_login_failed_at  # noqa: SLF001


async def main() -> None:
    transient = await check_cooldown(
        FakeResponse(503, "mepas.cez.cz", "Service temporarily unavailable")
    )
    assert transient is None, "transient CAS failure must not start cooldown"

    rejected = await check_cooldown(
        FakeResponse(
            200,
            "mepas.cez.cz",
            '<form><input name="execution" value="token">'
            '<input type="password"></form>',
        )
    )
    assert rejected is not None, "rejected credentials must start cooldown"


if __name__ == "__main__":
    asyncio.run(main())
    print("PND login cooldown tests OK")
