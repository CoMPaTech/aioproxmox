#!/usr/bin/env python
"""Live testing for proxmox."""

import argparse
import asyncio
from collections.abc import Awaitable, Callable
import getpass
import logging
import time
from typing import Any

import aiohttp

import aioproxmox
from aioproxmox.exceptions import ProxmoxError
from aioproxmox.model.pve import DiskType
from aioproxmox.privileges import privileges_for

_LOGGER = logging.getLogger(__name__)


async def read_configs(
    step: Callable[[str, Awaitable[Any]], Awaitable[Any]],
    pve: aioproxmox.ProxmoxVE,
    node_of: dict[int, str],
    vms: tuple[int | None, ...],
    containers: tuple[int | None, ...],
) -> None:
    """Read the config of each guest given, skipping the ones not found."""
    for vmid in filter(None, vms):
        await step(f"Config of VM {vmid}", pve.nodes(node_of[vmid]).qemu(vmid).config())
    for vmid in filter(None, containers):
        await step(
            f"Config of container {vmid}",
            pve.nodes(node_of[vmid]).lxc(vmid).config(),
        )


async def _latest_rrd(node: Any) -> Any:
    """Read the hour of rrddata and keep only its newest row for the log."""
    return (await node.rrddata()).latest


_FABRIC_TRANSPORTS = {"nvme-fc", "nvme-tcp", "nvme-rdma"}


async def _ssd_and_nvme_smart(node: Any) -> dict[str, Any]:
    """List the disks without SMART, then read SMART for the SSD and NVMe ones.

    SMART leaves the hard disks alone; the list itself still runs Proxmox's
    `pvs`, `lvs` and `zpool list`. NVMe disks over a fabric are left out, as
    Proxmox's own list does, since smartctl can stall there.
    """
    listed = await node.disks(skipsmart=True)
    return {
        disk.devpath: await node.disk_smart(disk.devpath)
        for disk in listed.disks
        if disk.type in (DiskType.SSD, DiskType.NVME)
        and disk.transport not in _FABRIC_TRANSPORTS
    }


async def learn_hosts(pve: aioproxmox.ProxmoxVE) -> None:
    """Read cluster/status once for both the local node and the hosts (0.3.1).

    A failed read is logged and the run goes on, as learn_hosts_from_cluster()
    does when it reads cluster/status itself.
    """
    try:
        status = await pve.cluster.status()
    except ProxmoxError as err:
        _LOGGER.warning("Could not read cluster/status: %s", err)
        return
    await pve.learn_hosts_from_cluster(status)
    _LOGGER.warning(
        "Answered by %s", status.local.name if status.local else "no local node"
    )


async def main() -> None:
    """Quick example script."""
    parser = argparse.ArgumentParser(description="Example")
    parser.add_argument("host", type=str, help="IP or FQDN.")
    parser.add_argument("user", type=str, help="User as user(name)@{realm}.")
    parser.add_argument(
        "password",
        type=str,
        nargs="?",
        help="User password; asked for when left out (keeps it out of shell history)",
    )
    parser.add_argument(
        "--otp", type=str, help="One-time code for two-factor login (TOTP)"
    )
    parser.add_argument(
        "--verify_ssl",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Verify SSL (--verify_ssl / --no-verify_ssl)",
    )
    parser.add_argument(
        "--timeout", type=float, default=5.0, help="Request timeout in seconds"
    )
    parser.add_argument(
        "--debug", action="store_true", help="Show aioproxmox debug logging"
    )
    args = parser.parse_args()
    if args.password is None:
        args.password = getpass.getpass(f"Password for {args.user}: ")
    if args.debug:
        logging.basicConfig(level=logging.WARNING)
        logging.getLogger("aioproxmox").setLevel(logging.DEBUG)

    start_time = time.monotonic()
    diff_time = start_time
    _LOGGER.warning("Marker /  Total time /  Diff. time / Progress")

    def call_time(annotate: str = "Mark") -> None:
        """Call out time lapsed."""
        nonlocal diff_time
        # One reading, so a diff never comes out larger than its total.
        now = time.monotonic()
        _LOGGER.warning(
            "Timing / %8.2f ms / %8.2f ms / %s",
            (now - start_time) * 1000,
            (now - diff_time) * 1000,
            annotate,
        )
        diff_time = now

    async with aiohttp.ClientSession() as session:
        call_time("Init")
        pve = aioproxmox.ProxmoxVE(
            session=session,
            host=args.host,
            user=args.user,
            password=args.password,
            otp=args.otp,
            verify_ssl=args.verify_ssl,
            timeout=args.timeout,
        )

        call_time("Setup")
        test_node: str | None = None
        cluster = await pve.connect()
        call_time("Connect")
        _LOGGER.warning(
            "Successfully connected with %s cluster resources.", len(cluster.resources)
        )

        stopped_vm: int | None = None
        started_vm: int | None = None
        started_lxc: int | None = None

        await learn_hosts(pve)
        call_time("Learn hosts")
        _LOGGER.warning("Hosts known for failover: %s", ", ".join(pve.hosts))
        # The failover probe (access/ticket, without credentials) must
        # accept every node that is up. Asked directly rather than through
        # failover(): that returns False both when the current host answers
        # and when no host does, and it may move the client.
        for host in pve.hosts:
            accepted = await pve._answers(host)  # noqa: SLF001
            call_time(f"Failover probe {host}")
            if accepted:
                _LOGGER.warning("Probe accepted %s", host)
            else:
                _LOGGER.error("Probe did not accept %s", host)

        for resource in cluster.resources:
            _LOGGER.warning(
                "- %s: %s (%s) ",
                resource.resource_type,
                resource.id,
                resource.status,
            )
            if not test_node and resource.resource_type == "node":
                test_node = resource.id.split("/")[-1]
            # Find first stopped QEMU VM
            if (
                not stopped_vm
                and isinstance(resource, aioproxmox.model.pve.ClusterQemuResource)
                and resource.status == aioproxmox.model.pve.OperationalStatus.STOPPED
            ):
                stopped_vm = resource.vmid

            # Find first running QEMU VM
            if (
                not started_vm
                and isinstance(resource, aioproxmox.model.pve.ClusterQemuResource)
                and resource.status == aioproxmox.model.pve.OperationalStatus.RUNNING
            ):
                started_vm = resource.vmid

            # Find first running LXC Container
            if (
                not started_lxc
                and isinstance(resource, aioproxmox.model.pve.ClusterContainerResource)
                and resource.status == aioproxmox.model.pve.OperationalStatus.RUNNING
            ):
                started_lxc = resource.vmid

        call_time("Resource printing done")
        _LOGGER.warning("Using dynamic testing on:")
        _LOGGER.warning("  Stopped VM  = %s", stopped_vm)
        _LOGGER.warning("  Started VM  = %s", started_vm)
        _LOGGER.warning("  Started LXC = %s", started_lxc)
        call_time("Time")

        if not test_node:
            raise ValueError("Test node not found")

        _LOGGER.warning("Fetching Qemu and LXC lists")
        try:
            qemu = await pve.nodes(test_node).qemu_all()
            call_time("Qemu List")
            _LOGGER.warning("Successfully retrieved Qemu resources")
            _LOGGER.warning([vm.name for vm in qemu])
        except Exception:
            _LOGGER.exception("Failed to fetch Qemu resources.")
        try:
            lxc = await pve.nodes(test_node).lxc_all()
            call_time("LXC List")
            _LOGGER.warning("Successfully retrieved LXC resources")
            _LOGGER.warning([container.name for container in lxc])
        except Exception:
            _LOGGER.exception("Failed to fetch LXC resources.")
        call_time("Qemu/LXC listing done")

        _LOGGER.warning("Cached node resource")
        _LOGGER.warning(pve.cluster_cache.nodes)
        try:
            node_status = await pve.nodes(test_node).status()
            call_time("Node Status")
            _LOGGER.warning("Successfully retrieved node resource")
            _LOGGER.warning(node_status)
        except Exception:
            _LOGGER.exception("Failed to fetch nodes.")

        # Ask the node a guest lives on: cluster resources span all nodes.
        node_of = {
            resource.vmid: resource.node
            for resource in cluster.resources
            if isinstance(
                resource,
                (
                    aioproxmox.model.pve.ClusterQemuResource,
                    aioproxmox.model.pve.ClusterContainerResource,
                ),
            )
        }

        if started_vm:
            try:
                vm_status = (
                    await pve.nodes(node_of[started_vm])
                    .qemu(started_vm)
                    .status.current()
                )
                call_time("VM Status")
                _LOGGER.warning("Successfully retrieved qemu resource")
                _LOGGER.warning(vm_status)
            except Exception:
                _LOGGER.exception("Failed to fetch qemu/vm.")

        if started_lxc:
            try:
                lxc_status = (
                    await pve.nodes(node_of[started_lxc])
                    .lxc(started_lxc)
                    .status.current()
                )
                call_time("LXC")
                _LOGGER.warning("Successfully retrieved lxc resource")
                _LOGGER.warning(lxc_status)
            except Exception:
                _LOGGER.exception("Failed to fetch lxc.")

        call_time("Check existing capabilities")
        _LOGGER.warning("Capabilities")
        _LOGGER.warning(pve.auth.capabilities)

        async def step(label: str, call: Awaitable[Any]) -> Any:
            """Await one call and log its own duration, failed or not."""
            began = time.monotonic()
            try:
                result = await call
            except Exception:
                _LOGGER.exception(
                    "Step   / %8.2f ms / %8.2f ms / %s failed",
                    (time.monotonic() - start_time) * 1000,
                    (time.monotonic() - began) * 1000,
                    label,
                )
                return None
            _LOGGER.warning(
                "Step   / %8.2f ms / %8.2f ms / %s",
                (time.monotonic() - start_time) * 1000,
                (time.monotonic() - began) * 1000,
                label,
            )
            _LOGGER.warning(result)
            return result

        node = pve.nodes(test_node)
        await step("Node version", node.version())
        await step("Cluster status", pve.cluster.status())
        await step("Permissions (all, cached)", pve.access.permissions())
        # A path-scoped check leaves the cached map alone (0.1.2).
        await step(
            f"Permissions for /nodes/{test_node}",
            pve.access.permissions(path=f"/nodes/{test_node}"),
        )
        await step("Storage", node.storage())
        # Disks with SMART health and wearout (0.3.1).
        await step("Disks", node.disks())
        # The disks without SMART, then SMART for the disks that don't spin
        # down only (Unreleased).
        await step("SMART of SSDs and NVMe disks", _ssd_and_nvme_smart(node))
        # The node's statistics over the last hour, a row a minute (0.3.1).
        await step("Statistics, latest of the hour", _latest_rrd(node))
        await step(
            "Backups (last vzdump task)", node.tasks(typefilter="vzdump", limit=1)
        )
        await step("APT updates", node.apt().update())
        call_time("Node and access calls done")

        # Read from the resources already fetched - no requests (0.1.3).
        _LOGGER.warning(
            "By type: %s nodes, %s qemu, %s lxc, %s storage",
            len(cluster.nodes),
            len(cluster.qemu),
            len(cluster.lxc),
            len(cluster.storage),
        )
        # What Proxmox checks per route, from the bundled map (0.1.6).
        for method, path in (
            ("GET", f"nodes/{test_node}/apt/update"),
            ("POST", f"nodes/{test_node}/status"),
        ):
            check = privileges_for(method, path)
            _LOGGER.warning(
                "Requires for %s %s: %s",
                method,
                path,
                check.render() if check else "nothing stated",
            )
        call_time("Offline lookups done")

        # ping() returns a QemuAgentStatus and raises anything else; its
        # own timeout overrides the client's for that request (0.2.0).
        for label, vmid in (("Started", started_vm), ("Stopped", stopped_vm)):
            if vmid:
                await step(
                    f"Guest agent ping, {label.lower()} VM {vmid}",
                    pve.nodes(node_of[vmid]).qemu(vmid).agent.ping(timeout=10),
                )
        # The NICs a guest's config gives it, stopped or running (0.3.1).
        await read_configs(step, pve, node_of, (started_vm, stopped_vm), (started_lxc,))
        call_time("Done")


if __name__ == "__main__":
    asyncio.run(main())
