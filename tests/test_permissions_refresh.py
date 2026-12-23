"""Tests for keeping the permissions a caller read current."""

import asyncio
import time
from typing import Any
from unittest.mock import AsyncMock

import aiohttp
import pytest

from aioproxmox import ProxmoxVE
from aioproxmox.exceptions import ProxmoxAuthError, ProxmoxError

GRANTED = {"/vms/101": {"VM.Audit": 1, "VM.PowerMgmt": 1}}
REVOKED = {"/vms/101": {"VM.Audit": 1}}


def _response(status: int, payload: object = None) -> AsyncMock:
    response = AsyncMock()
    response.status = status
    response.reason = ""
    response.json.return_value = {"data": payload}
    response.text.return_value = ""
    return response


def _client(**kwargs: Any) -> tuple[ProxmoxVE, AsyncMock]:
    """A token client, so no ticket renewal gets in between."""
    session = AsyncMock(spec=aiohttp.ClientSession)
    pve = ProxmoxVE(
        session=session,
        host="192.0.2.1",
        user="hass@pve",
        token_name="ha",
        token_value="secret",
        **kwargs,
    )
    return pve, session


def _answer(session: AsyncMock, answers: list[AsyncMock]) -> list[str]:
    """Hand out `answers` in order, noting the path each request went to."""
    paths: list[str] = []
    pending = iter(answers)

    def request(method: str, url: str, **_: Any) -> AsyncMock:
        paths.append(url.split("/api2/json/", 1)[1])
        response = next(pending)

        async def enter(*_: Any) -> AsyncMock:
            # Yield, as a real answer does, so requests at once overlap.
            await asyncio.sleep(0)
            return response

        context = AsyncMock()
        context.__aenter__.side_effect = enter
        return context

    session.request.side_effect = request
    return paths


def _age(pve: ProxmoxVE, seconds: float) -> None:
    """Make the permissions read `seconds` ago."""
    pve.permissions_read_at = time.monotonic() - seconds


@pytest.mark.asyncio
async def test_permissions_nobody_read_are_not_read():
    """A caller that never asked for the permissions doesn't get them read."""
    pve, session = _client()
    paths = _answer(session, [_response(200, [])])

    await pve.request("GET", "nodes")

    assert paths == ["nodes"]
    assert pve.permissions_read_at is None


@pytest.mark.asyncio
async def test_fresh_permissions_are_not_read_again():
    """Permissions younger than the maximum age stay as they are."""
    pve, session = _client()
    paths = _answer(session, [_response(200, GRANTED), _response(200, [])])

    await pve.access.permissions()
    await pve.request("GET", "nodes")

    assert paths == ["access/permissions", "nodes"]


@pytest.mark.asyncio
async def test_old_permissions_are_read_again_before_the_request():
    """A privilege revoked in Proxmox is gone once the permissions are old."""
    pve, session = _client(permissions_max_age=60)
    paths = _answer(
        session,
        [_response(200, GRANTED), _response(200, REVOKED), _response(200, [])],
    )
    before = await pve.access.permissions()
    assert before.has_vm_permission(101, "VM.PowerMgmt") is True
    _age(pve, 61)

    await pve.request("GET", "nodes")

    assert paths == ["access/permissions", "access/permissions", "nodes"]
    assert pve.permissions != before
    assert pve.permissions.has_vm_permission(101, "VM.PowerMgmt") is False
    assert pve.permissions_read_at is not None
    assert time.monotonic() - pve.permissions_read_at < 60


@pytest.mark.asyncio
async def test_refreshing_can_be_turned_off():
    """With `permissions_max_age=None` the client never reads them by itself."""
    pve, session = _client(permissions_max_age=None)
    paths = _answer(session, [_response(200, GRANTED), _response(200, [])])
    await pve.access.permissions()
    _age(pve, 10**6)

    await pve.request("GET", "nodes")

    assert paths == ["access/permissions", "nodes"]


@pytest.mark.asyncio
async def test_a_failed_refresh_keeps_the_permissions_and_waits():
    """An API error keeps what there was; the next try waits another max age."""
    pve, session = _client(permissions_max_age=60)
    paths = _answer(
        session,
        [
            _response(200, GRANTED),
            _response(500),
            _response(200, []),
            _response(200, []),
        ],
    )
    before = await pve.access.permissions()
    _age(pve, 61)

    await pve.request("GET", "nodes")
    await pve.request("GET", "nodes")

    assert paths == ["access/permissions", "access/permissions", "nodes", "nodes"]
    assert pve.permissions is before


@pytest.mark.asyncio
async def test_an_answer_that_is_not_a_map_keeps_the_permissions():
    """`{"data": null}` is a Proxmox error to the refresh, not a crash."""
    pve, session = _client(permissions_max_age=60)
    paths = _answer(
        session, [_response(200, GRANTED), _response(200, None), _response(200, [])]
    )
    before = await pve.access.permissions()
    _age(pve, 61)

    await pve.request("GET", "nodes")

    assert paths == ["access/permissions", "access/permissions", "nodes"]
    assert pve.permissions is before


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [None, [], {"/": 1}])
async def test_reading_permissions_that_are_not_a_map_raises(answer: object):
    """A caller asking directly gets a Proxmox error, not an `AttributeError`."""
    pve, session = _client()
    _answer(session, [_response(200, answer)])

    with pytest.raises(ProxmoxError, match="Expected a map of paths"):
        await pve.access.permissions()


@pytest.mark.asyncio
async def test_a_refused_login_while_refreshing_is_raised():
    """A credential Proxmox refuses is the caller's to know, not hidden."""
    pve, session = _client(permissions_max_age=60)
    _answer(session, [_response(200, GRANTED), _response(401)])
    await pve.access.permissions()
    _age(pve, 61)

    with pytest.raises(ProxmoxAuthError):
        await pve.request("GET", "nodes")


@pytest.mark.asyncio
async def test_requests_at_once_read_the_permissions_once():
    """A burst of requests on old permissions reads them a single time."""
    pve, session = _client(permissions_max_age=60)
    paths = _answer(
        session,
        [_response(200, GRANTED), _response(200, REVOKED)]
        + [_response(200, []) for _ in range(3)],
    )
    await pve.access.permissions()
    _age(pve, 61)

    await asyncio.gather(*(pve.request("GET", "nodes") for _ in range(3)))

    assert paths.count("access/permissions") == 2
    assert paths.count("nodes") == 3
