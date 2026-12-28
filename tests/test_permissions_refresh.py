"""Tests for keeping the permissions a caller read current."""

import asyncio
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import aiohttp
import pytest

from aioproxmox import ProxmoxVE
from aioproxmox.exceptions import ProxmoxAuthError, ProxmoxConnectionError, ProxmoxError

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


def _failing_refresh(session: AsyncMock, error: BaseException) -> list[str]:
    """Answer the first permissions read, fail every later one with `error`."""
    paths: list[str] = []

    def request(method: str, url: str, **_: Any) -> AsyncMock:
        path = url.split("/api2/json/", 1)[1]
        paths.append(path)
        first = len(paths) == 1

        async def enter(*_: Any) -> AsyncMock:
            if path == "access/permissions" and not first:
                raise error
            return _response(200, GRANTED if first else [])

        context = AsyncMock()
        context.__aenter__.side_effect = enter
        return context

    session.request.side_effect = request
    return paths


@pytest.mark.asyncio
async def test_a_refresh_that_times_out_does_not_fail_the_request():
    """A slow permissions read keeps the old ones and lets the request run."""
    pve, session = _client(permissions_max_age=60)
    paths = _failing_refresh(session, TimeoutError())
    before = await pve.access.permissions()
    _age(pve, 61)

    await pve.request("GET", "nodes")
    await pve.request("GET", "nodes")

    # Read again once, then left for another `permissions_max_age`
    assert paths == ["access/permissions", "access/permissions", "nodes", "nodes"]
    assert pve.permissions is before


@pytest.mark.asyncio
async def test_a_host_gone_while_refreshing_is_raised():
    """A host that refuses the connection is raised, as the request would be."""
    pve, session = _client(permissions_max_age=60)
    paths = _failing_refresh(session, aiohttp.ServerDisconnectedError())
    await pve.access.permissions()
    _age(pve, 61)

    with pytest.raises(ProxmoxConnectionError):
        await pve.request("GET", "nodes")
    assert "nodes" not in paths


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


@pytest.mark.parametrize("age", [0, -1])
def test_a_max_age_that_is_not_positive_is_refused(age: float):
    """0 would read the permissions before every request, one by one."""
    with pytest.raises(ValueError, match="more than 0"):
        _client(permissions_max_age=age)


@pytest.mark.asyncio
async def test_the_refresh_keeps_to_the_request_timeout():
    """The read takes the request's own timeout, not the client's."""
    pve, session = _client(permissions_max_age=60, timeout=0)
    _answer(
        session, [_response(200, GRANTED), _response(200, REVOKED), _response(200, [])]
    )
    await pve.access.permissions()
    _age(pve, 61)

    await pve.request("GET", "nodes", timeout=5)

    refresh = session.request.call_args_list[1].kwargs
    assert refresh["url"].endswith("/access/permissions")
    assert refresh["timeout"].total == 5


@pytest.mark.asyncio
async def test_a_request_does_not_wait_past_its_timeout_for_a_refresh():
    """Another request still reading the permissions doesn't hold this one."""
    pve, session = _client(permissions_max_age=60)
    hanging = asyncio.Event()
    paths: list[str] = []
    answers = iter(
        [
            _response(200, GRANTED),
            _response(200, REVOKED),  # the refresh that hangs
            _response(200, []),
            _response(200, []),
        ]
    )

    def request(method: str, url: str, **_: Any) -> AsyncMock:
        paths.append(url.split("/api2/json/", 1)[1])
        response = next(answers)
        hangs = len(paths) == 2

        async def enter(*_: Any) -> AsyncMock:
            if hangs:
                await hanging.wait()
            return response

        context = AsyncMock()
        context.__aenter__.side_effect = enter
        return context

    session.request.side_effect = request
    before = await pve.access.permissions()
    _age(pve, 61)
    first = asyncio.create_task(pve.request("GET", "nodes"))
    while len(paths) < 2:
        await asyncio.sleep(0)

    await pve.request("GET", "nodes", timeout=0.01)

    assert paths == ["access/permissions", "access/permissions", "nodes"]
    assert pve.permissions is before
    hanging.set()
    await first


@pytest.mark.asyncio
async def test_an_older_read_that_finishes_last_is_not_kept():
    """Of two overlapping reads, the one that started last wins."""
    pve, session = _client()
    slow_started = asyncio.Event()
    release_slow = asyncio.Event()
    answers = iter([_response(200, GRANTED), _response(200, REVOKED)])

    def request(method: str, url: str, **_: Any) -> AsyncMock:
        response = next(answers)
        first = response.json.return_value["data"] is GRANTED

        async def enter(*_: Any) -> AsyncMock:
            if first:
                slow_started.set()
                await release_slow.wait()
            return response

        context = AsyncMock()
        context.__aenter__.side_effect = enter
        return context

    session.request.side_effect = request

    slow = asyncio.create_task(pve.access.permissions())
    await slow_started.wait()
    newer = await pve.access.permissions()
    release_slow.set()
    await slow

    assert pve.permissions is newer
    assert pve.permissions.has_vm_permission(101, "VM.PowerMgmt") is False


@pytest.mark.asyncio
async def test_the_refresh_as_a_whole_keeps_to_the_request_timeout():
    """A refresh read that runs past the request's timeout is cut off, and the request still runs."""
    pve, session = _client(permissions_max_age=60, timeout=0.05)
    paths: list[str] = []

    def request(method: str, url: str, **_: Any) -> AsyncMock:
        path = url.split("/api2/json/", 1)[1]
        paths.append(path)
        first = len(paths) == 1

        async def enter(*_: Any) -> AsyncMock:
            if path == "access/permissions" and not first:
                # Longer than the request may take, whatever one attempt allows
                await asyncio.sleep(1)
            return _response(200, GRANTED if first else [])

        context = AsyncMock()
        context.__aenter__.side_effect = enter
        return context

    session.request.side_effect = request
    before = await pve.access.permissions()
    _age(pve, 61)

    started = time.monotonic()
    await pve.request("GET", "nodes")

    assert time.monotonic() - started < 0.5
    assert pve.permissions is before

    # Not read again before another `permissions_max_age`
    await pve.request("GET", "nodes")
    assert paths == ["access/permissions", "access/permissions", "nodes", "nodes"]


@pytest.mark.asyncio
async def test_a_wait_for_the_refresh_counts_towards_the_request_timeout():
    """A request that reads after waiting for a failed read gets the time left."""
    pve, session = _client(permissions_max_age=60, timeout=0.4)
    reads = 0

    def request(method: str, url: str, **_: Any) -> AsyncMock:
        nonlocal reads
        path = url.split("/api2/json/", 1)[1]
        read = reads = reads + (path == "access/permissions")

        async def enter(*_: Any) -> AsyncMock:
            if path == "access/permissions" and read == 2:
                # The first request's read: the host drops it late
                await asyncio.sleep(0.3)
                raise aiohttp.ServerDisconnectedError
            if path == "access/permissions" and read == 3:
                # The waiting request's read: longer than any timeout
                await asyncio.sleep(1)
            return _response(200, GRANTED if read == 1 else [])

        context = AsyncMock()
        context.__aenter__.side_effect = enter
        return context

    session.request.side_effect = request
    await pve.access.permissions()
    _age(pve, 61)

    async def waiting() -> float:
        await asyncio.sleep(0.05)
        started = time.monotonic()
        await pve.request("GET", "nodes")
        return time.monotonic() - started

    first, waited = await asyncio.gather(
        pve.request("GET", "nodes"), waiting(), return_exceptions=True
    )

    assert isinstance(first, ProxmoxConnectionError)
    # About 0.25 s waiting and 0.15 s reading, not another 0.4 s on top
    assert isinstance(waited, float)
    assert waited < 0.55


@pytest.mark.asyncio
async def test_a_refresh_without_any_timeout_still_ends(
    monkeypatch: pytest.MonkeyPatch,
):
    """A stalled read on a client without a timeout doesn't hold every request."""
    monkeypatch.setattr("aioproxmox.PERMISSIONS_REFRESH_TIMEOUT", 0.1)
    pve, session = _client(permissions_max_age=60, timeout=0)
    paths: list[str] = []

    def request(method: str, url: str, **_: Any) -> AsyncMock:
        path = url.split("/api2/json/", 1)[1]
        paths.append(path)
        first = len(paths) == 1

        async def enter(*_: Any) -> AsyncMock:
            if path == "access/permissions" and not first:
                await asyncio.Event().wait()  # Never answers
            return _response(200, GRANTED if first else [])

        context = AsyncMock()
        context.__aenter__.side_effect = enter
        return context

    session.request.side_effect = request
    before = await pve.access.permissions()
    _age(pve, 61)

    await asyncio.wait_for(
        asyncio.gather(pve.request("GET", "nodes"), pve.request("GET", "nodes")),
        timeout=1,
    )

    assert pve.permissions is before
    assert paths.count("nodes") == 2


@pytest.mark.asyncio
async def test_permissions_count_as_read_when_the_read_finishes(
    monkeypatch: pytest.MonkeyPatch,
):
    """A slow read doesn't leave permissions that are stale on arrival."""
    pve, session = _client(permissions_max_age=60)
    _answer(session, [_response(200, GRANTED)])
    clock = iter([100.0, 190.0])
    # Only the endpoint's clock; the event loop keeps its own
    monkeypatch.setattr(
        "aioproxmox.endpoints.time", SimpleNamespace(monotonic=lambda: next(clock))
    )

    await pve.access.permissions()

    # Read from 100 to 190: fresh until 250, ordered by when it started
    assert pve.permissions_read_at == 190.0
    assert pve.permissions_taken_at == 100.0
