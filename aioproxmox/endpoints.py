"""Helper endpoints for compatibility."""

import logging
import time
from typing import Any, cast

from .exceptions import ProxmoxAPIError, ProxmoxError, ResourceNotFoundError
from .helpers import pve_cluster_cache, pve_find_node_in_cache
from .model import PVEPermissions
from .model.pve import (
    ClusterResourcesCollection,
    ClusterStatus,
    ContainerResource,
    LXCConfig,
    LXCStatus,
    NodeAptUpdate,
    NodeAptUpdateProperty,
    NodeDisks,
    NodeDiskSmart,
    NodeRRDData,
    NodeStatus,
    NodeStorageResource,
    NodeStorageResources,
    NodeTask,
    NodeTasks,
    NodeVersion,
    QemuAgentStatus,
    QemuConfig,
    QemuResource,
    QemuStatus,
    RRDConsolidation,
    RRDTimeframe,
)

_LOGGER = logging.getLogger(__name__)


class PostAction:
    """A generic executor that fires a POST request to its configured path when called."""

    def __init__(self, client: Any, path: str) -> None:
        """Initialize POST action."""
        self.client = client
        self.path = path

    def __call__(self, **kwargs: Any) -> Any:
        """Execute action."""
        return self.client.request("POST", self.path, json_data=kwargs)


class NodeActionProperty:
    """Descriptor to dynamically bind a node action endpoint to a PostAction route."""

    def __init__(self, endpoint: str) -> None:
        """Initialize property."""
        self.endpoint = endpoint

    def __get__(self, instance: Any, owner: Any = None) -> PostAction:
        """Call action."""
        if instance is None:
            return self  # type: ignore[return-value]
        return PostAction(instance.client, f"nodes/{instance.node}/{self.endpoint}")


class QemuActionProperty:
    """Descriptor to dynamically bind a QEMU action endpoint to a PostAction route."""

    def __init__(self, endpoint: str) -> None:
        """Initialize property."""
        self.endpoint = endpoint

    def __get__(self, instance: Any, owner: Any = None) -> PostAction:
        """Call action."""
        if instance is None:
            return self  # type: ignore[return-value]
        return PostAction(
            instance.client,
            f"nodes/{instance.node}/qemu/{instance.vmid}/status/{self.endpoint}",
        )


class LXCActionProperty:
    """Descriptor to dynamically bind an LXC action endpoint to a PostAction route."""

    def __init__(self, endpoint: str) -> None:
        """Initialize property."""
        self.endpoint = endpoint

    def __get__(self, instance: Any, owner: Any = None) -> PostAction:
        """Call action."""
        if instance is None:
            return self  # type: ignore[return-value]
        return PostAction(
            instance.client,
            f"nodes/{instance.node}/lxc/{instance.vmid}/status/{self.endpoint}",
        )


class NodeStatusCommand:
    """Descriptor for the node commands that go through `nodes/{node}/status`.

    A node is rebooted or shut down with `POST nodes/{node}/status` and a
    `command` parameter (PVE::API2::Nodes); there is no
    `nodes/{node}/reboot` to post to.
    """

    def __init__(self, command: str) -> None:
        """Initialize property."""
        self.command = command

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        """Call command."""
        if instance is None:
            return self

        async def run() -> Any:
            return await instance.client.request(
                "POST",
                f"nodes/{instance.node}/status",
                json_data={"command": self.command},
            )

        return run


def node_action(endpoint: str) -> NodeActionProperty:
    """Factory helper to declare a Node PostAction endpoint."""
    return NodeActionProperty(endpoint)


def qemu_action(endpoint: str) -> QemuActionProperty:
    """Factory helper to declare a QEMU PostAction endpoint."""
    return QemuActionProperty(endpoint)


def lxc_action(endpoint: str) -> LXCActionProperty:
    """Factory helper to declare an LXC PostAction endpoint."""
    return LXCActionProperty(endpoint)


class QemuAgentEndpoint:
    """Agent endpoint."""

    def __init__(
        self,
        client: Any,
        node: str,
        vmid: int,
    ) -> None:
        """Endpoint initialisation."""
        self.client = client
        self.node = node
        self.vmid = vmid

    async def status(self) -> None:
        """Return generic agent info."""
        raise NotImplementedError

    async def ping(self, timeout: float | None = None) -> QemuAgentStatus:
        """Ping the guest agent and return how it answered.

        Proxmox gives up on an agent that does not answer after 3 seconds.
        Errors other than the agent or VM not running are raised, so a
        refused permission or an unreachable node is never read as a dead agent.
        """
        try:
            await self.client.request(
                "POST",
                f"nodes/{self.node}/qemu/{self.vmid}/agent/ping",
                timeout=timeout,
            )
        except ProxmoxAPIError as err:
            if err.status != 500:
                raise
            if "QEMU guest agent is not running" in err.message:
                return QemuAgentStatus.NOT_RUNNING
            if "No QEMU guest agent configured" in err.message:
                return QemuAgentStatus.NOT_CONFIGURED
            if f"VM {self.vmid} is not running" in err.message:
                return QemuAgentStatus.VM_NOT_RUNNING
            raise
        return QemuAgentStatus.RESPONDING


class QemuStatusEndpoint:
    """Qemu nested status endpoint."""

    def __init__(
        self,
        client: Any,
        node: str,
        vmid: int,
    ) -> None:
        """Endpoint initialisation."""
        self.client = client
        self.node = node
        self.vmid = vmid

    async def status(self) -> None:
        """Return generic Qemu info."""
        raise NotImplementedError

    async def current(self) -> QemuStatus:
        """Fetch deep sensoric metrics for a QEMU VM, dynamically inferring its host node."""
        node = pve_find_node_in_cache(self.client.cluster_resources, self.vmid)

        if not node:
            _LOGGER.debug(
                "VMID %d not found in internal cache. Executing single fallback cluster fetch.",
                self.vmid,
            )
            # A failed fetch is raised as it is: refused credentials or a host
            # that went away are not a guest that doesn't exist.
            await self.client.cluster.resources()
            node = pve_find_node_in_cache(self.client.cluster_resources, self.vmid)

            if not node:
                raise ResourceNotFoundError(
                    f"Target QEMU VMID {self.vmid} could not be located anywhere in the cluster."
                )

        raw = await self.client.request(
            "GET", f"nodes/{node}/qemu/{self.vmid}/status/current"
        )
        if not isinstance(raw, dict):
            raise ProxmoxError(
                f"Expected dict response from qemu VM status, got {type(raw)}"
            )
        return QemuStatus.from_dict(raw)

    async def snapshot(
        self,
        snap_name: str,
        snap_description: str | None = None,
        snap_state: bool = True,
    ) -> str:
        """Create a new Snapshot for a VM."""
        payload = {
            "snapname": snap_name,
            "vmstate": int(snap_state),  # Note, convert bool back to int
        }
        if snap_description:
            payload["description"] = snap_description

        return str(
            await self.client.request(
                "POST",
                f"nodes/{self.node}/qemu/{self.vmid}/snapshot",
                json_data=payload,
            )
        )

    start = qemu_action("start")
    stop = qemu_action("stop")
    reboot = qemu_action("reboot")
    # Proxmox has no `restart` command for a guest; the attribute stays
    # for callers that used it and now reaches the command it meant.
    restart = qemu_action("reboot")
    suspend = qemu_action("suspend")
    resume = qemu_action("resume")
    reset = qemu_action("reset")
    shutdown = qemu_action("shutdown")


class QemuEndpoint:
    """Endpoint for Qemu (VM)."""

    def __init__(self, client: Any, node: str, vmid: int) -> None:
        """Endpoint initialisation."""
        self.client = client
        self.node = node
        self.vmid = vmid
        self.status = QemuStatusEndpoint(client, node, vmid)
        self.agent = QemuAgentEndpoint(client, node, vmid)

    async def config(self) -> QemuConfig:
        """Fetch the VM's NICs from its config.

        The values in effect, not changes still pending a restart.
        """
        raw = await self.client.request(
            "GET", f"nodes/{self.node}/qemu/{self.vmid}/config", params={"current": 1}
        )
        if not isinstance(raw, dict):
            raise ProxmoxError(
                f"Expected dict response from VM config, got {type(raw)}"
            )
        return QemuConfig.from_api(raw, self.vmid)


class LXCStatusEndpoint:
    """LXC nested status endpoint."""

    def __init__(
        self,
        client: Any,
        node: str,
        vmid: int,
    ) -> None:
        """Endpoint initialisation."""
        self.client = client
        self.node = node
        self.vmid = vmid

    async def status(self) -> None:
        """Return generic LXC info."""
        raise NotImplementedError

    async def current(self) -> LXCStatus:
        """Fetch deep sensoric metrics for a container, dynamically inferring its host node."""
        node = pve_find_node_in_cache(self.client.cluster_resources, self.vmid)

        if not node:
            _LOGGER.debug(
                "VMID %d not found in internal cache. Executing single fallback cluster fetch.",
                self.vmid,
            )
            # A failed fetch is raised as it is: refused credentials or a host
            # that went away are not a guest that doesn't exist.
            await self.client.cluster.resources()
            node = pve_find_node_in_cache(self.client.cluster_resources, self.vmid)

            if not node:
                raise ResourceNotFoundError(
                    f"Target container VMID {self.vmid} could not be located anywhere in the cluster."
                )

        raw = await self.client.request(
            "GET", f"nodes/{node}/lxc/{self.vmid}/status/current"
        )
        if not isinstance(raw, dict):
            raise ProxmoxError(
                f"Expected dict response from LCX status, got {type(raw)}"
            )
        return LXCStatus.from_dict(raw)

    async def snapshot(
        self,
        snap_name: str,
        snap_description: str | None = None,
    ) -> str:
        """Create a new Snapshot for a VM."""
        payload = {
            "snapname": snap_name,
        }
        if snap_description:
            payload["description"] = snap_description

        return str(
            await self.client.request(
                "POST",
                f"nodes/{self.node}/lxc/{self.vmid}/snapshot",
                json_data=payload,
            )
        )

    start = lxc_action("start")
    reboot = lxc_action("reboot")
    # Proxmox has no `restart` command for a guest; see QemuStatusEndpoint.
    restart = lxc_action("reboot")
    # A clean shutdown, where `stop` cuts the container off at once
    shutdown = lxc_action("shutdown")
    stop = lxc_action("stop")


class LXCEndpoint:
    """LXC Container endpoint."""

    def __init__(self, client: Any, node: str, vmid: int) -> None:
        """Endpoint initialisation."""
        self.client = client
        self.node = node
        self.vmid = vmid
        self.status = LXCStatusEndpoint(client, node, vmid)

    async def config(self) -> LXCConfig:
        """Fetch the container's network interfaces from its config.

        The values in effect, not changes still pending a restart.
        """
        raw = await self.client.request(
            "GET", f"nodes/{self.node}/lxc/{self.vmid}/config", params={"current": 1}
        )
        if not isinstance(raw, dict):
            raise ProxmoxError(
                f"Expected dict response from container config, got {type(raw)}"
            )
        return LXCConfig.from_api(raw, self.vmid)


def _permission_map(raw: Any) -> dict[str, dict[str, int]]:
    """Check that `access/permissions` answered with a map of paths.

    Anything else would surface as a bare `AttributeError` - and the client
    reads the permissions before other requests once they are old, so it
    would surface there too.
    """
    if not isinstance(raw, dict) or not all(
        isinstance(privileges, dict) for privileges in raw.values()
    ):
        raise ProxmoxError(
            f"Expected a map of paths from access/permissions, got {type(raw).__name__}"
        )
    return raw


class AccessEndpoint:
    """Access endpoint."""

    def __init__(self, client: Any) -> None:
        """Endpoint initialisation."""
        self.client = client

    async def permissions(
        self, path: str | None = None, timeout: float | None = None
    ) -> PVEPermissions:
        """Fetch effective ACL permissions for the active session.

        Without ``path`` the whole tree is fetched and cached on the client.
        With ``path`` only that path is resolved, which also reflects a NoAccess
        ACL the whole-tree response cannot show; the result is not cached and
        only answers for that exact path.

        `timeout` limits each attempt, as `request()` takes it. When
        two whole-tree reads overlap, the one that started last is kept,
        whichever finishes first.
        """
        if path is not None:
            raw = await self.client.request(
                "GET", "access/permissions", params={"path": path}, timeout=timeout
            )
            return PVEPermissions.from_api_response(_permission_map(raw), scope=path)

        started = time.monotonic()
        raw = _permission_map(
            await self.client.request("GET", "access/permissions", timeout=timeout)
        )
        taken_at = getattr(self.client, "permissions_taken_at", None)
        if isinstance(taken_at, float) and started < taken_at:
            # A read that started later finished first; keep its answer.
            return cast(PVEPermissions, self.client.permissions)
        self.client.permissions = PVEPermissions.from_api_response(raw)
        # From here on the client reads them again once they are old: counted
        # from when this read finished, so a slow one isn't stale on arrival.
        # Which read wins is still decided by when it started.
        self.client.permissions_read_at = time.monotonic()
        self.client.permissions_taken_at = started

        return cast(PVEPermissions, self.client.permissions)


class NodeAptEndpoint:
    """APT endpoint for a node."""

    def __init__(self, client: Any, node: str) -> None:
        """APT endpoint for a node."""
        self.client = client
        self.node = node

    async def update(self) -> NodeAptUpdate:
        """Fetch apt update list."""
        raw = await self.client.request("GET", f"nodes/{self.node}/apt/update")
        items = [NodeAptUpdateProperty.from_dict(item) for item in raw or []]
        return NodeAptUpdate(items=items)


class NodeEndpoint:
    """Node endpoint."""

    def __init__(self, client: Any, node: str) -> None:
        """Endpoint initialisation."""
        self.client = client
        self.node = node

    def apt(self) -> NodeAptEndpoint:
        """Map APT endpoint."""
        return NodeAptEndpoint(self.client, self.node)

    def qemu(self, vmid: int) -> QemuEndpoint:
        """Map individual Qemu endpoint."""
        return QemuEndpoint(self.client, self.node, vmid)

    def lxc(self, vmid: int) -> LXCEndpoint:
        """Map LXC endpoint."""
        return LXCEndpoint(self.client, self.node, vmid)

    async def qemu_all(self) -> list[QemuResource]:
        """Fetch all Qemu resources."""
        raw = await self.client.request("GET", f"nodes/{self.node}/qemu")
        return [QemuResource.from_dict(item) for item in raw]

    async def lxc_all(self) -> list[ContainerResource]:
        """Fetch all LXC resources."""
        raw = await self.client.request("GET", f"nodes/{self.node}/lxc")
        return [ContainerResource.from_dict(item) for item in raw]

    async def status(self) -> NodeStatus:
        """Fetch deep operational status for this physical node."""
        raw = await self.client.request("GET", f"nodes/{self.node}/status")
        return NodeStatus.from_dict(raw)

    async def tasks(
        self, typefilter: str | None = None, limit: int | None = None
    ) -> NodeTasks:
        """Fetch operational history blocks matching specific filters (e.g., vzdump)."""
        params: dict[str, Any] = {}
        if typefilter:
            params["typefilter"] = typefilter
        if limit is not None:
            params["limit"] = limit

        # The Proxmox API handles query constraints cleanly via standard payload mappings
        raw = await self.client.request(
            "GET",
            f"nodes/{self.node}/tasks",
            params=params or None,
        )
        return NodeTasks(tasks=NodeTask.list_from_api(raw))

    async def storage(self) -> NodeStorageResources:
        """Fetch high-level allocations and health for all storages on this node."""
        raw = await self.client.request("GET", f"nodes/{self.node}/storage")
        return NodeStorageResources(storages=NodeStorageResource.list_from_api(raw))

    async def disks(
        self, timeout: float | None = None, *, skipsmart: bool = False
    ) -> NodeDisks:
        """Fetch the node's disks with their SMART health and wearout.

        Partitions are left out. Needs `Sys.Audit` on the node.

        Poll it on a slow cadence: Proxmox runs smartctl on every disk, one
        after the other, on each call. That wakes a hard disk that has spun
        down, and makes the call slower than most reads (0.1 to 0.25 s more
        for four healthy disks on a test node). Proxmox gives each disk up to
        10 seconds, so a disk that is failing can take longer than the
        client's timeout; `timeout` overrides it for this call only.

        `skipsmart` lists the disks without running smartctl, so SMART
        wakes no disk and there is no smartctl time per disk. Proxmox still
        runs `pvs`, `lvs` and `zpool list` to fill in `used`, which can read
        a disk that LVM or ZFS scans. `type` still comes from the kernel,
        but there is no SMART verdict or wearout: `healthy` and `wearout`
        are None. Read those per disk with `disk_smart()`, for
        instance only for the SSDs and NVMe disks, which don't spin down.
        """
        raw = await self.client.request(
            "GET",
            f"nodes/{self.node}/disks/list",
            params={"skipsmart": skipsmart},
            timeout=timeout,
        )
        if not isinstance(raw, list):
            raise ProxmoxError(f"Expected list response from disks, got {type(raw)}")
        return NodeDisks.from_api(raw, self.node)

    async def disk_smart(
        self,
        disk: str,
        *,
        healthonly: bool = False,
        timeout: float | None = None,
    ) -> NodeDiskSmart:
        """Fetch the SMART data of one disk, `disk` as `devpath` gives it.

        Needs `Sys.Audit` on `/`, where `disks()` makes do with the node.

        Proxmox runs smartctl on the disk for each call, without leaving a
        disk in standby alone, so this wakes a hard disk that has spun
        down, as `disks()` does. An SSD or NVMe disk doesn't spin down, so
        reading SMART for those with this, and the disk list with
        `disks(skipsmart=True)`, leaves the hard disks out of SMART. That
        list still runs `pvs`, `lvs` and `zpool list`, which can read a
        disk LVM or ZFS scans. `healthonly` asks for the verdict alone. A
        failing disk can take up to 10 seconds; `timeout` overrides the
        client's for this call. Proxmox refuses a path that isn't a block
        device on the node, and one that isn't `/dev/` followed by only
        letters, digits and slashes (so not `by_id_link`); either is raised
        as `ProxmoxAPIError`.

        Proxmox's own disk list leaves SMART out for an NVMe disk over a
        fabric (`transport` `nvme-fc`, `nvme-tcp` or `nvme-rdma`), since
        smartctl can stall there while a path recovers. This call doesn't
        skip them, so leave those disks out as well.
        """
        raw = await self.client.request(
            "GET",
            f"nodes/{self.node}/disks/smart",
            params={"disk": disk, "healthonly": healthonly},
            timeout=timeout,
        )
        if not isinstance(raw, dict):
            raise ProxmoxError(
                f"Expected object response from disks/smart, got {type(raw)}"
            )
        return NodeDiskSmart.from_api(raw, disk)

    async def rrddata(
        self,
        timeframe: RRDTimeframe = RRDTimeframe.HOUR,
        cf: RRDConsolidation | None = None,
    ) -> NodeRRDData:
        """Fetch the node's statistics over a time frame, a row per interval.

        `cf` sums up each interval by its average (Proxmox's default) or
        its peak. Needs `Sys.Audit` on the node.
        """
        params: dict[str, Any] = {"timeframe": str(timeframe)}
        if cf is not None:
            params["cf"] = str(cf)
        raw = await self.client.request(
            "GET", f"nodes/{self.node}/rrddata", params=params
        )
        if not isinstance(raw, list):
            raise ProxmoxError(f"Expected list response from rrddata, got {type(raw)}")
        return NodeRRDData.from_api(raw, self.node)

    async def version(self) -> NodeVersion:
        """Fetch PVE version for this physical node."""
        raw = await self.client.request("GET", f"nodes/{self.node}/version")
        return NodeVersion.from_dict(raw)

    reboot = NodeStatusCommand("reboot")
    shutdown = NodeStatusCommand("shutdown")
    suspendall = node_action("suspendall")
    stopall = node_action("stopall")
    startall = node_action("startall")


class ClusterEndpoint:
    """Cluster endpoint."""

    def __init__(self, client: Any) -> None:
        """Endpoint initialisation."""
        self.client = client

    async def status(self) -> ClusterStatus:
        """Fetch `cluster/status`: the cluster entry and one entry per node.

        Each node carries the address it joined the cluster on (`ip`) and
        whether it is the node answering (`local`) - what `learn_hosts()`
        uses to know where else the API answers.
        """
        return ClusterStatus.from_api(
            await self.client.request("GET", "cluster/status")
        )

    async def resources(self) -> ClusterResourcesCollection:
        """A direct, optimized call returning the complete cluster resources block."""
        raw = await self.client.request("GET", "cluster/resources")
        self.client.cluster_resources = ClusterResourcesCollection.from_dict(
            {"resources": raw}
        )

        # Update cache for rogue entries
        self.client.cluster_cache = pve_cluster_cache(self.client.cluster_resources)

        return cast(ClusterResourcesCollection, self.client.cluster_resources)
