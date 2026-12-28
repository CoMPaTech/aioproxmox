"""Proxmox Home Assistant Integration Service."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import fields
from functools import partial
import ipaddress
import logging
import ssl
import time
from typing import Any

import aiohttp

from .const import (
    DEFAULT_PVE_PORT,
    PERMISSIONS_MAX_AGE,
    PERMISSIONS_REFRESH_TIMEOUT,
    PROBE_TIMEOUT,
)
from .endpoints import AccessEndpoint, ClusterEndpoint, NodeEndpoint
from .exceptions import (
    ProxmoxAPIError,
    ProxmoxAuthError,
    ProxmoxConnectionError,
    ProxmoxError,
    ProxmoxNodeUnreachableError,
    ProxmoxResponseError,
    ProxmoxSSLError,
    ProxmoxTimeoutError,
)
from .model import PVECapabilities, PVEPermissions
from .model.pve import ClusterCache, ClusterResourcesCollection, ClusterStatus

_LOGGER = logging.getLogger(__name__)

NODE_UNREACHABLE_STATUSES = frozenset({595, 596})

SERVICES: dict[str, dict[str, Any]] = {
    "PVE": {"default_port": DEFAULT_PVE_PORT, "token_separator": "="}
    # Future PDM, PBS
}


@contextmanager
def _translate_client_errors(url: str) -> Iterator[None]:
    """Raise transport failures as aioproxmox errors instead of aiohttp ones."""
    try:
        yield
    except aiohttp.ClientSSLError as err:
        raise ProxmoxSSLError(f"SSL error connecting to {url}: {err}") from err
    except TimeoutError as err:
        raise ProxmoxTimeoutError(f"Timeout connecting to {url}") from err
    except aiohttp.ClientError as err:
        raise ProxmoxConnectionError(f"Error connecting to {url}: {err}") from err


async def _read_json(response: aiohttp.ClientResponse, endpoint: str) -> Any:
    """Decode a JSON body, raising a response that is not JSON as an API error."""
    try:
        return await response.json()
    except aiohttp.ContentTypeError as err:
        raise ProxmoxResponseError(response.status, err.message, endpoint) from err
    except ValueError as err:
        # JSONDecodeError, or UnicodeDecodeError for a body that isn't text
        raise ProxmoxResponseError(
            response.status, f"Invalid JSON: {err}", endpoint
        ) from err


def _normalize_host(host: str) -> str:
    """Strip a trailing port from the host and bracket IPv6 addresses for URLs."""
    if host.startswith("["):
        # "[2001:db8::1]" or "[2001:db8::1]:8006"
        end = host.find("]")
        return host[: end + 1] if end != -1 else host
    if host.count(":") == 1:
        # "pve.local:8006" or "192.0.2.1:8006"
        return host.split(":", 1)[0]
    if ":" in host:
        # Bare IPv6 address such as "2001:db8::1" or "::1"
        return f"[{host}]"
    return host


_CAPABILITIES = frozenset(f.name for f in fields(PVECapabilities))


def _ticket_data(answer: Any) -> dict[str, Any]:
    """The `data` of an `access/ticket` answer, which must carry a ticket.

    A 200 without one - a proxy's own JSON, or a Proxmox that changed - is
    raised as the answer it is, not as the `KeyError` or `TypeError` that
    reading it would give. The body is left out: it may hold a ticket.
    """
    data = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(data, dict) or not all(
        isinstance(data.get(key), str) for key in ("ticket", "CSRFPreventionToken")
    ):
        raise ProxmoxResponseError(200, "No ticket in the answer", "access/ticket")
    return data


def _capabilities(cap: Any) -> PVECapabilities:
    """The capabilities a login answer lists, those the model knows.

    A category Proxmox adds later is left out rather than failing the login.
    """
    if not isinstance(cap, dict):
        return PVECapabilities()
    return PVECapabilities(
        **{
            key: value
            for key, value in cap.items()
            if key in _CAPABILITIES and isinstance(value, dict)
        }
    )


def _domain_of(host: str) -> str | None:
    """The domain of a host given by name, or None for an address."""
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        return None
    _, dot, domain = host.partition(".")
    return domain.lower() if dot and domain else None


def _repeatable(method: str, err: ProxmoxConnectionError) -> bool:
    """Whether a request that failed may be sent again on another node.

    A read always may. Anything else only where the connection was never
    made: one that broke or timed out afterwards may have delivered the
    command, and a second `shutdown` or `vzdump` is worse than an error.
    """
    return method.upper() == "GET" or isinstance(
        err.__cause__, aiohttp.ClientConnectorError
    )


class ProxmoxHTTPAuthBase:
    """Base class for authentication structures."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        timeout: float = 5.0,
        service: str = "PVE",
        verify_ssl: bool | ssl.SSLContext = False,
    ):
        """Initialize ticket based authentication.

        `verify_ssl` is handed to aiohttp as its `ssl` argument: True verifies
        against the session's trust store, False verifies nothing, and an
        `ssl.SSLContext` verifies against exactly what that context trusts.
        """
        self.session = session
        self.timeout = timeout
        self.service = service
        self.verify_ssl = verify_ssl
        self.capabilities: PVECapabilities
        # Where the API answers; the client points it at another host on failover.
        self.base_url: str = ""

    def get_cookies(self) -> dict[str, str]:
        """Return cookies."""
        return {}

    def get_headers(self) -> dict[str, str]:
        """Return headers."""
        return {}

    async def check_and_refresh(self, method: str) -> bool:
        """Refresh credentials if required before a request.

        Returns whether that took a login with the password - which counts
        as the one login a request may make.
        """
        return False


class ProxmoxHTTPAuth(ProxmoxHTTPAuthBase):
    """Ticket and Cookie based Authentication supporting TFA."""

    renew_age = 3600

    def __init__(
        self,
        username: str,
        password: str,
        otp: str | None = None,
        base_url: str = "",
        otptype: str = "totp",
        **kwargs: Any,
    ) -> None:
        """Initialize ticket based authentication."""
        super().__init__(**kwargs)
        self.base_url = base_url
        self.username = username
        self.password = password
        self.otp = otp
        self.otptype = otptype
        self.pve_auth_ticket = ""
        self.csrf_prevention_token = ""
        self.birth_time = 0.0
        # One renewal or login at a time. After an outage every request of
        # a burst found the same old ticket, and each renewed it - or, past
        # two hours, had it refused and sent the password: as many failed
        # authentications in the node's log as there were requests, which
        # is what fail2ban counts.
        self._login_lock = asyncio.Lock()

    async def async_init(self) -> Any:
        """Initial token acquisition loop."""
        with _translate_client_errors(self.base_url):
            await self._get_new_tokens(
                password=self.password, otp=self.otp, otptype=self.otptype
            )
        return self

    async def _get_new_tokens(
        self,
        password: str | None = None,
        otp: str | None = None,
        otptype: str | None = None,
    ) -> None:
        """Retrieve new tokens for session."""
        target_password = password or self.pve_auth_ticket
        data = {"username": self.username, "password": target_password}
        timeout = aiohttp.ClientTimeout(total=self.timeout)

        # The body carries the password or the ticket: a 307 or 308 would
        # send it on to wherever the redirect points.
        async with self.session.post(
            f"{self.base_url}/access/ticket",
            data=data,
            timeout=timeout,
            ssl=self.verify_ssl,
            allow_redirects=False,
        ) as response:
            if response.status == 401:
                raise ProxmoxAuthError(
                    f"Couldn't authenticate user {self.username} to {self.base_url}/access/ticket: Code {response.status}"
                )
            if response.status != 200:
                raise ProxmoxAPIError(
                    response.status, await response.text(), "access/ticket"
                )
            response_data = _ticket_data(await _read_json(response, "access/ticket"))

            self.birth_time = time.monotonic()
            self.pve_auth_ticket = response_data["ticket"]
            self.csrf_prevention_token = response_data["CSRFPreventionToken"]

            if "cap" in response_data:
                self.capabilities = _capabilities(response_data["cap"])

            # Secondary step if Two Factor Challenge is detected
            if response_data.get("NeedTFA") is not None:
                otpdata = {
                    "username": self.username,
                    "tfa-challenge": self.pve_auth_ticket,
                    "password": f"{otptype}:{otp}",
                }
                async with self.session.post(
                    f"{self.base_url}/access/ticket",
                    data=otpdata,
                    timeout=timeout,
                    ssl=self.verify_ssl,
                    allow_redirects=False,
                ) as otpresp:
                    if otpresp.status == 401:
                        raise ProxmoxAuthError(
                            f"Couldn't authenticate user {self.username} to {self.base_url}/access/ticket: Code {otpresp.status}"
                        )
                    if otpresp.status != 200:
                        raise ProxmoxAPIError(
                            otpresp.status, await otpresp.text(), "access/ticket"
                        )
                    otp_json = await _read_json(otpresp, "access/ticket")
                    otpresp_data = (
                        otp_json.get("data") if isinstance(otp_json, dict) else None
                    )
                if not otpresp_data:
                    raise ProxmoxAuthError(
                        "Couldn't authenticate user: missing Two Factor Authentication (TFA)"
                    )
                otpresp_data = _ticket_data({"data": otpresp_data})

                self.birth_time = time.monotonic()
                self.pve_auth_ticket = otpresp_data["ticket"]
                self.csrf_prevention_token = otpresp_data["CSRFPreventionToken"]

    def get_cookies(self) -> dict[str, str]:
        """Return cookies."""
        return {f"{self.service}AuthCookie": self.pve_auth_ticket}

    def get_headers(self) -> dict[str, str]:
        """Return headers."""
        # Return CSRF prevention tokens strictly for mutation traffic
        return {"CSRFPreventionToken": self.csrf_prevention_token}

    async def check_and_refresh(self, method: str) -> bool:
        """Asynchronously refresh credentials if required before a request.

        A ticket renews itself for as long as it is valid - two hours. After
        a host has been unreachable longer than that, the renewal is refused
        exactly like a wrong password would be; the password is still here,
        so log in again with it before giving up. Returns whether it did: a
        request that follows makes no second login on a 401.
        """
        if time.monotonic() - self.birth_time < self.renew_age:
            return False
        async with self._login_lock:
            # Asked again: the request that held the lock may have renewed.
            time_diff = time.monotonic() - self.birth_time
            if time_diff < self.renew_age:
                return False
            _LOGGER.debug("Refreshing ticket (age %s)", time_diff)
            try:
                await self._get_new_tokens()
            except ProxmoxAuthError:
                if self.otp:
                    # The code was good for one login; the refusal stands.
                    raise
                _LOGGER.debug("Ticket renewal refused, logging in again")
                await self._log_in_with_password()
                return True
            return False

    async def relogin(self, stale_ticket: str | None = None) -> None:
        """Log in again with the stored password, replacing ticket and CSRF token.

        `stale_ticket` is the ticket a refused request carried. Where the
        client holds another one by the time this login gets its turn,
        another request has logged in meanwhile, and the refused one only
        has to be sent again.

        With two-factor login there is nothing to log in again with: the
        one-time code was good for one login, and sending it again only
        adds a failed authentication to the node's log. That is raised.
        """
        if self.otp:
            raise ProxmoxAuthError(
                f"Couldn't log in again as {self.username}: "
                "a one-time code cannot be used twice"
            )
        async with self._login_lock:
            if stale_ticket is not None and self.pve_auth_ticket != stale_ticket:
                _LOGGER.debug("Another request logged in meanwhile")
                return
            await self._log_in_with_password()

    async def _log_in_with_password(self) -> None:
        await self._get_new_tokens(
            password=self.password, otp=self.otp, otptype=self.otptype
        )


class ProxmoxHTTPApiTokenAuth(ProxmoxHTTPAuthBase):
    """Stateless API Token based Authentication."""

    def __init__(
        self,
        username: str,
        token_name: str,
        token_value: str,
        **kwargs: Any,
    ) -> None:
        """Initialize token based authentication."""
        super().__init__(**kwargs)
        self.username = username
        self.token_name = token_name
        self.token_value = token_value

    def get_headers(self) -> dict[str, str]:
        """Return headers."""
        sep = SERVICES[self.service]["token_separator"]
        auth_string = f"{self.service}APIToken={self.username}!{self.token_name}{sep}{self.token_value}"
        return {"Authorization": auth_string}


class ProxmoxVE:
    """Backend Engine coordinating configuration endpoints and session mapping."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        *,
        user: str | None = None,
        password: str | None = None,
        otp: str | None = None,
        port: int | None = None,
        verify_ssl: bool | ssl.SSLContext = True,
        timeout: float = 5.0,
        token_name: str | None = None,
        token_value: str | None = None,
        service: str = "PVE",
        permissions_max_age: float | None = PERMISSIONS_MAX_AGE,
    ) -> None:
        """HTTPS Backend for Proxmox Virtualisation Engine.

        `verify_ssl` may be an `ssl.SSLContext` instead of a bool, for a
        Proxmox that presents a certificate from a private CA: load that CA
        into the context and the login, every request and the probe of
        another node verify against it. See docs/certificates.md.

        Once the caller has read the permissions (`access.permissions()`),
        the client tries to read them again before the next request when
        they are older than `permissions_max_age` seconds. A privilege revoked
        in Proxmox is gone from `pve.permissions` after the next read that
        succeeds. It is best effort: a read that fails keeps the old
        permissions until the next try, and an object the caller already
        holds never changes - `pve.permissions` becomes a new one, so read it
        again and compare the two to see whether anything changed. `None`
        turns this off; anything else must be more than 0.
        """
        if permissions_max_age is not None and permissions_max_age <= 0:
            raise ValueError("permissions_max_age must be more than 0, or None")
        host = _normalize_host(host)

        if not port:
            port = int(SERVICES[service]["default_port"])

        self.auth: ProxmoxHTTPAuthBase
        self.base_url = f"https://{host}:{port}/api2/json"
        # The configured host first, then whatever the cluster says its other
        # nodes answer on. Only the first is ever written anywhere.
        self._hosts: list[str] = [host]
        self._host_index = 0
        self._port = port
        self._switch_lock = asyncio.Lock()
        self.verify_ssl = verify_ssl
        self.timeout = timeout
        self.permissions = PVEPermissions()
        self.permissions_max_age = permissions_max_age
        # When the last whole-tree read finished, or a refresh failed; None until a caller
        # reads them, and only then does the client keep them current.
        self.permissions_read_at: float | None = None
        # When the read behind `permissions` started: an older read that
        # finishes later must not replace a newer one.
        self.permissions_taken_at: float | None = None
        self._permissions_lock = asyncio.Lock()
        self.cluster_resources = ClusterResourcesCollection()
        self.cluster_cache = ClusterCache()

        auth_kwargs: dict[str, Any] = {
            "session": session,
            "verify_ssl": verify_ssl,
            "timeout": timeout,
            "service": service,
        }

        if token_name is not None:
            self.auth = ProxmoxHTTPApiTokenAuth(
                str(user), token_name, str(token_value), **auth_kwargs
            )
        elif password is not None:
            # The code itself: Proxmox checks it in the second step of the
            # login. Passing bool(otp) sent "totp:True" there, which no
            # second factor accepts.
            self.auth = ProxmoxHTTPAuth(
                str(user), password, otp, base_url=self.base_url, **auth_kwargs
            )
        else:
            raise ProxmoxAuthError("No valid authentication credentials were supplied")

    async def connect(self) -> ClusterResourcesCollection:
        """Authenticate and gather cluster resources.

        Where other hosts are known already - `learn_hosts()` with a list
        kept from an earlier session - a configured host that does not
        answer the login is left for one of them, the way `request()`
        leaves it.
        """
        if hasattr(self.auth, "async_init"):
            try:
                await self.auth.async_init()
            except ProxmoxConnectionError as err:
                # The login goes to the host itself, so there is nothing
                # to ask it again.
                if not await self._moved_on(err, verify_current=False):
                    raise
                await self.auth.async_init()
        return await self.cluster.resources()

    def learn_hosts(self, hosts: list[str], *, replace: bool = False) -> None:
        """Remember other nodes of the cluster as places to fall back to.

        `cluster/status` says what address every node answers on. That is
        the corosync address, which on a cluster with a separate cluster
        network is not reachable from outside - so these are tried, not
        relied on. The configured host stays first and is used again after
        a reconnect.

        `replace` is for a caller holding a fresh membership list: a cluster
        that was reduced, or split into standalone servers, otherwise leaves
        its former peers in the list for good - and an address that once
        belonged to a peer can by then answer for a machine of its own. The
        configured host is kept, and so is the host in use, even when the
        cluster does not name it. A host that was known and is named again
        keeps its place.
        """
        current = self.host
        named: list[str] = []
        for host in hosts:
            if not isinstance(host, str) or not host:
                continue
            # Spelled the way the configured host is, or a bare IPv6
            # address and its bracketed self count as two.
            host = _normalize_host(host)
            if host not in named:
                named.append(host)
        # The cluster names its nodes in a different order every time it is
        # asked, and the order here is the order they are tried in.
        kept = [
            host
            for index, host in enumerate(self._hosts)
            if index == 0 or not replace or host in named
        ]
        kept += [host for host in named if host not in kept]
        if current not in kept:
            kept.append(current)
        self._hosts, self._host_index = kept, kept.index(current)

    async def learn_hosts_from_cluster(
        self, status: ClusterStatus | None = None
    ) -> list[str] | None:
        """Ask the cluster where else the API answers and remember it.

        Pass `status` when you have just read `cluster.status()` yourself,
        say for `status.local`, the node that answered: the hosts are then
        learned from that answer, without reading `cluster/status` again.
        Pass it straight on, with nothing awaited in between: the node it
        leaves out is the one that answered then, and if the client moved
        hosts since, that node drops from the list until the next learn.

        The nodes `cluster/status` names, other than the one that answered,
        replace the hosts learned before, as `learn_hosts(replace=True)`
        does: a node that left the cluster is forgotten. That includes hosts
        a caller added with `learn_hosts()`; one it wants kept is added
        again after this. An answer that names no node, or a read that
        fails, is no sign that one left, and leaves the list as it is.

        With certificate verification on and the configured host given by
        name, every node is tried by its name in that domain first -
        `pve2.example.com` next to `pve1.example.com` - and by its address
        after that: a certificate rarely names an address, so a node asked
        by its address would be refused before it could answer. Each node
        is then two hosts to probe, so a failover round can take up to
        twice as long.

        Returns the hosts besides the configured one, for a caller to keep
        and hand to `learn_hosts()` at its next start, when the configured
        host may be the one that is down; None when the answer named no
        node or could not be read, and the list was left as it is.
        """
        if status is None:
            try:
                status = await self.cluster.status()
            except ProxmoxError as err:
                _LOGGER.debug("Could not read cluster/status to learn hosts: %s", err)
                return None
        if not status.nodes:
            _LOGGER.debug("cluster/status named no nodes; keeping the hosts known")
            return None
        verifying = self.verify_ssl is not False and not (
            isinstance(self.verify_ssl, ssl.SSLContext)
            and self.verify_ssl.verify_mode == ssl.CERT_NONE
        )
        domain = _domain_of(self._hosts[0]) if verifying else None
        hosts: list[str] = []
        for node in status.nodes:
            if node.local:
                continue
            if domain and node.name:
                hosts.append(f"{node.name}.{domain}")
            if node.ip:
                hosts.append(node.ip)
        self.learn_hosts(hosts, replace=True)
        return list(self.hosts[1:])

    @property
    def host(self) -> str:
        """The host currently in use."""
        return self._hosts[self._host_index]

    @property
    def hosts(self) -> tuple[str, ...]:
        """Every host this client may use, the configured one first."""
        return tuple(self._hosts)

    def _base_url_of(self, host: str) -> str:
        return f"https://{_normalize_host(host)}:{self._port}/api2/json"

    def _use_host(self, index: int) -> None:
        self._host_index = index
        self.base_url = self._base_url_of(self._hosts[index])
        self.auth.base_url = self.base_url

    async def _answers(self, host: str) -> bool:
        """Whether `host` is a Proxmox API that answers within the probe timeout.

        The host is asked `access/ticket`, which Proxmox answers to anyone,
        without credentials: the token or the ticket is not sent to an
        address nobody has heard from yet - with `verify_ssl` off, whatever
        sits on a reused or stale address would have received it. Asked
        without credentials, `version` would have done as well, but Proxmox
        holds every 401 back for about three seconds, and a probe ends
        sooner than that; `access/ticket` answers at once.

        Only a Proxmox answer counts: 200 or 201 with a JSON body. A web page,
        another status or no answer at all is a host the client does not
        move to. The host is asked by its own
        address and the client left where it is, so the requests running
        meanwhile are not sent to a host nobody has heard from yet.
        """
        try:
            await self._request_once(
                "GET",
                "access/ticket",
                # Never longer than a request itself waits - and never
                # without a limit: a client with no timeout of its own
                # would otherwise hold the switch lock for as long as a
                # host that accepted the connection keeps silent.
                timeout=(
                    min(PROBE_TIMEOUT, self.timeout)
                    if self.timeout > 0
                    else PROBE_TIMEOUT
                ),
                base_url=self._base_url_of(host),
                credentials=False,
            )
        except ProxmoxError as err:
            _LOGGER.debug("Host %s did not answer as Proxmox does: %s", host, err)
            return False
        return True

    async def _moved_on(
        self,
        err: ProxmoxConnectionError,
        *,
        from_host: str | None = None,
        verify_current: bool = True,
    ) -> bool:
        """Whether a connection error was answered by moving to another node.

        A certificate that does not verify is not a host that is gone, and
        the node next to it is no answer to it: that one is reported.
        """
        if isinstance(err, ProxmoxSSLError) or len(self._hosts) < 2:
            return False
        return await self.failover(from_host=from_host, verify_current=verify_current)

    async def failover(
        self, *, from_host: str | None = None, verify_current: bool = True
    ) -> bool:
        """Move to the next node that answers, once the current one stopped.

        The host is asked first whether it is really gone, because a failed
        request is not proof that it is: a path names a node, and the host
        forwards what is not its own - so a guest or a storage on a node
        that is down fails the connection while the host answering is
        perfectly well. Switching on that walks the whole cluster and, on a
        cluster of two, lands on the node that is actually down.

        Several requests may hit a dead host at once; the lock lets the
        first one switch, and the rest then find a host that answers and
        leave it alone. A candidate has to answer `version` before it
        counts, and is asked by its own address: the client moves once,
        to the first that answered, and not at all where none did.
        Returns whether this call moved to a working host.

        `from_host` is the host the caller was on when its request
        failed. Where that is no longer the host in use, another request
        has already moved the client and this one only has to be repeated
        - which is what keeps a burst of requests from each taking another
        step around the cluster.

        `verify_current` is for the callers that already have their proof:
        the ticket renewal is answered by the host itself and never
        forwarded, so a connection error there leaves nothing to check.
        """
        async with self._switch_lock:
            if from_host is not None and from_host != self.host:
                _LOGGER.debug(
                    "Another request already moved to %s; repeating this one there",
                    self.host,
                )
                return True
            left = self.host
            if verify_current and await self._answers(left):
                _LOGGER.debug(
                    "%s still answers; leaving the request to fail on its own",
                    left,
                )
                return False
            start = self._host_index
            for host in self._hosts[start + 1 :] + self._hosts[:start]:
                # The list may have been replaced while the host was asked.
                if not await self._answers(host) or host not in self._hosts:
                    continue
                self._use_host(self._hosts.index(host))
                _LOGGER.warning(
                    "Proxmox at %s stopped answering; using %s until it is back",
                    left,
                    host,
                )
                return True
            return False

    def _permissions_stale(self) -> bool:
        """Whether permissions a caller read are older than allowed."""
        return (
            self.permissions_max_age is not None
            and self.permissions_read_at is not None
            and time.monotonic() - self.permissions_read_at >= self.permissions_max_age
        )

    async def _refresh_stale_permissions(self, timeout: float | None) -> None:
        """Read the permissions again once they are older than allowed.

        `timeout` is the request's own: the wait for another request that is
        reading them and the read - with its retry on another node, if it
        moves - take no longer together. Without one, on the request or the
        client, they get `PERMISSIONS_REFRESH_TIMEOUT`: every request waits
        for the lock, so a read that stalls must not hold them all. A wait
        that leaves no time leaves the permissions as they are for this
        request.

        A login that is refused or a host that is gone is raised: the
        request that triggered this would run into it as well. A read that
        times out, or runs past `timeout` while moving to another node,
        keeps the permissions there were, as does any other error: the
        request that follows meets a host that is gone on its own, and the
        next try waits another `permissions_max_age`.
        """
        if not self._permissions_stale():
            return
        limit = timeout or self.timeout or PERMISSIONS_REFRESH_TIMEOUT
        # One deadline for the wait and the read: `timeout` bounds one
        # attempt, and a move to another node with the retry there would
        # add to it, as would a read started after a long wait.
        deadline = asyncio.get_running_loop().time() + limit
        try:
            async with asyncio.timeout_at(deadline):
                await self._permissions_lock.acquire()
        except TimeoutError:
            _LOGGER.debug("Permissions are being read already; not waiting longer")
            return
        try:
            # Asked again: a request that held the lock may have read them.
            if not self._permissions_stale():
                return
            async with asyncio.timeout_at(deadline):
                await self.access.permissions(timeout=timeout)
        except (ProxmoxTimeoutError, TimeoutError) as err:
            # Before the connection errors it belongs to: raising it failed
            # every request until a read finished in time, and the request
            # itself may well get its answer.
            _LOGGER.debug("Reading the permissions again timed out: %r", err)
            self.permissions_read_at = time.monotonic()
        except ProxmoxAuthError, ProxmoxConnectionError:
            raise
        except ProxmoxError as err:
            _LOGGER.debug("Could not read the permissions again: %s", err)
            self.permissions_read_at = time.monotonic()
        finally:
            self._permissions_lock.release()

    async def request(
        self,
        method: str,
        path: str,
        json_data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Unified request pipeline managing tickets, CSRF tokens and cookies.

        `timeout` overrides the client timeout for this request only.

        A 401 with password authentication means the ticket died while the
        host was away: log in again and repeat once. A host that does not
        answer at all is left for another node of the cluster when one is
        known, and the request repeated there - the ticket renewal that
        comes first included, since that is where a dead host is met once
        the ticket is an hour old.

        Repeated there is a read, always. A command is repeated only where
        the connection was never made; one that broke after it may have
        reached Proxmox, so the client moves and the error is raised.

        The two can meet in one request - the ticket is refused on the node
        the client has just moved to, or the login finds the host gone -
        and each is answered once, in whichever order they come.

        Permissions that have grown older than `permissions_max_age` are
        read again first.
        """
        if path != "access/permissions":
            await self._refresh_stale_permissions(timeout)
        host_before = self.host
        # One login and one move at most: every turn uses up one of them,
        # the renewal's included.
        moved = False
        try:
            with _translate_client_errors(self.base_url):
                logged_in = await self.auth.check_and_refresh(method=method)
        except ProxmoxConnectionError as err:
            # The renewal goes to the host itself, so its failure is proof
            # enough and there is nothing to ask the host again.
            if not await self._moved_on(
                err, from_host=host_before, verify_current=False
            ):
                raise
            moved = True
            with _translate_client_errors(self.base_url):
                logged_in = await self.auth.check_and_refresh(method=method)
        while True:
            host_before = self.host
            ticket = getattr(self.auth, "pve_auth_ticket", None)
            try:
                return await self._request_once(
                    method, path, json_data, params, timeout
                )
            except ProxmoxAuthError:
                relogin = getattr(self.auth, "relogin", None)
                # A one-time code is spent, so a 401 is final as for a token.
                if relogin is None or logged_in or getattr(self.auth, "otp", None):
                    raise
                if ticket is not None:
                    # A burst of requests refused together logs in once.
                    relogin = partial(relogin, stale_ticket=ticket)
                _LOGGER.debug("Request to %s refused with 401, logging in again", path)
                logged_in = True
                if await self._logged_in_again(relogin, may_move=not moved):
                    moved = True
            except ProxmoxConnectionError as err:
                if moved or not await self._moved_on(err, from_host=host_before):
                    raise
                moved = True
                if not _repeatable(method, err):
                    # The client has moved, but Proxmox may hold this
                    # command already.
                    raise

    async def _logged_in_again(
        self,
        relogin: Callable[[], Awaitable[None]],
        *,
        may_move: bool,
    ) -> bool:
        """Log in with the stored password; return whether that took a move.

        The login goes to the host itself, like the renewal: where it finds
        nobody there is nothing to ask the host again, and the login is
        made on the next node instead. What it follows was refused, not
        run, so the request goes there whatever it is.

        The login is made wherever the client is by then - another request
        may have moved it since the 401 came back. That host is the one
        whose failure counts; the 401's would make the failover take the
        earlier move for this one and send the login to the same host again.
        """
        login_host = self.host
        try:
            with _translate_client_errors(self.base_url):
                await relogin()
        except ProxmoxConnectionError as err:
            if not may_move or not await self._moved_on(
                err, from_host=login_host, verify_current=False
            ):
                raise
            with _translate_client_errors(self.base_url):
                await relogin()
            return True
        return False

    async def _request_once(
        self,
        method: str,
        path: str,
        json_data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
        *,
        base_url: str | None = None,
        credentials: bool = True,
    ) -> Any:
        """One attempt in `timeout` at most, against the current host.

        `base_url` is for asking another host without moving to it, and
        `credentials=False` for asking it without the ticket or the token.
        """

        headers: dict[str, str] = {
            "Accept": "application/json",
            "Connection": "keep-alive",
        }
        if credentials:
            headers.update(self.auth.get_headers())
            # Only attach the Cookie header if cookies are present (e.g., Ticket Auth)
            if cookies := self.auth.get_cookies():
                headers["Cookie"] = "; ".join([f"{k}={v}" for k, v in cookies.items()])

        request_kwargs: dict[str, Any] = {}

        if method.upper() in ("GET", "DELETE"):
            query_params = {**(params or {}), **(json_data or {})}
            if query_params:
                request_kwargs["params"] = {
                    k: (int(v) if isinstance(v, bool) else str(v))
                    for k, v in query_params.items()
                }
        elif json_data:
            request_kwargs["json"] = json_data

        url = f"{(base_url or self.base_url).rstrip('/')}/{path.lstrip('/')}"
        client_timeout = aiohttp.ClientTimeout(total=timeout or self.timeout)

        with _translate_client_errors(url):
            async with self.auth.session.request(
                method=method,
                url=url,
                headers=headers,
                timeout=client_timeout,
                ssl=self.verify_ssl,
                # Proxmox does not redirect. Following one would mean the
                # request went out before the connection that failed, and
                # a command repeated on another node would run twice.
                allow_redirects=False,
                **request_kwargs,
            ) as response:
                if response.status == 401:
                    # A rejected API token or an expired ticket - the
                    # credentials are the problem, not the request
                    raise ProxmoxAuthError(
                        f"Couldn't authenticate to {url}: Code {response.status}"
                    )
                if response.status not in (200, 201):
                    # Proxmox puts what went wrong into the HTTP reason phrase -
                    # "Permission check failed (/nodes/pve, Sys.PowerMgmt)" - and
                    # answers with a body of `{"data":null}`. Keeping the body
                    # alone left the caller with nothing to report, so keep the
                    # reason, and the body where it says more.
                    text = (await response.text()).strip()
                    reason = response.reason if isinstance(response.reason, str) else ""
                    message = text
                    if not text or text.replace(" ", "") == '{"data":null}':
                        message = reason
                    elif reason and reason not in text:
                        message = f"{reason}: {text}"
                    if response.status in NODE_UNREACHABLE_STATUSES:
                        raise ProxmoxNodeUnreachableError(
                            response.status, message, path
                        )
                    raise ProxmoxAPIError(response.status, message, path)

                payload = await _read_json(response, path)
                # A read answers with an object or a list; a command answers
                # with the task id it queued, which is a string. Turning
                # anything else into `{}` dropped exactly that - every
                # `start`, `stop` or `vzdump` came back as if it had said
                # nothing. Hand back what Proxmox said.
                return payload.get("data") if isinstance(payload, dict) else payload

    @property
    def cluster(self) -> ClusterEndpoint:
        """Add cluster endpoint."""
        return ClusterEndpoint(self)

    @property
    def access(self) -> AccessEndpoint:
        """Add access endpoint."""
        return AccessEndpoint(self)

    def nodes(self, node: str) -> NodeEndpoint:
        """Add nodes endpoint."""
        return NodeEndpoint(self, node)
