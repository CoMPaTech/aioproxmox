# Asynchronous Python library for Proxmox products

An asynchronous, type-safe Python client tailored for extracting raw performance telemetry out of Proxmox VE clusters, nodes, and guests.

## Why another Proxmox library

This library was built out of necessity because existing ecosystem integrations and underlying client libraries have structural limitations. Whether they are synchronous bottlenecks, missing granular unnested endpoint layouts, or lacking strict runtime type enforcement. This library serves as our high-performance bridge today while we wait for any other mainstream library to catch up, open up, or accept modern async paradigms. Once they do, this phase can comfortably conclude.

## Features

* **Strict Asynchronous Execution:** Native `aiohttp` implementation designed never to block the event loop.
* **Unified REST Client:** Centralized HTTP architecture managing internal auth tickets, cookie construction, and CSRF token propagation seamlessly.
* **Granular Telemetry Models:** Distinct dataclasses separating cluster maps from deep host (`NodeStatus`), VM (`QemuStatus`), and container (`LXCStatus`) sensor profiles.
* **Smart Reconciliation:** Automated cache pruning to instantly evict vanished or decommissioned resources from tracking tables using fast set operations.
* **Password, Two-Factor or API Token:** Log in with a password (with a TOTP one-time code via `otp=`) or with an API token (`token_name=` / `token_value=`). An expired ticket is renewed, or the password used again, without the caller noticing; a one-time code is never sent twice.
* **Cluster Failover:** The client learns the other nodes of the cluster (`learn_hosts_from_cluster()`) and moves to the next one that answers when its host goes away. See [Falling back to another node](docs/failover.md).
* **Required Privileges:** `aioproxmox.privileges` tells which Proxmox privilege a route checks, generated from Proxmox's own API schema.

## Performance

PVE calls can be intense, the `live_test.py` script adds basic timing, especially storage is expensive. Every call is also logged on its own `Step` line with its duration, failed or not. Example for a one-node cluster with only local storage:

```text
Marker / Total time / Diff. time / Progress
Timing /     0.71 ms /     0.71 ms / Init
Timing /     0.80 ms /     0.03 ms / Setup
Timing /    69.01 ms /    68.19 ms / Connect
Timing /    73.20 ms /     4.12 ms / Learn hosts
Timing /    76.59 ms /     3.30 ms / Failover probe
Timing /    77.10 ms /     0.47 ms / Resource printing done
Timing /    77.16 ms /     0.04 ms / Time
Timing /    85.51 ms /     8.35 ms / Qemu List
Timing /   107.05 ms /    21.45 ms / LXC List
Timing /   107.16 ms /     0.03 ms / Qemu/LXC listing done
Timing /   111.27 ms /     4.10 ms / Node Status
Timing /   118.82 ms /     7.51 ms / VM Status
Timing /   131.34 ms /    12.47 ms / LXC
Timing /   131.45 ms /     0.04 ms / Check existing capabilities
Step   /   134.18 ms /     2.64 ms / Node version
Step   /   136.62 ms /     2.36 ms / Cluster status
Step   /   139.38 ms /     2.68 ms / Permissions (all, cached)
Step   /   140.33 ms /     0.82 ms / Permissions for /nodes/pvex
Step   /   909.66 ms /   769.27 ms / Storage
Step   /   918.41 ms /     8.62 ms / Backups (last vzdump task)
Step   /   924.39 ms /     5.88 ms / APT updates
Timing /   924.72 ms /   793.25 ms / Node and access calls done
Timing /   924.89 ms /     0.14 ms / Offline lookups done
Step   /  1053.75 ms /   128.84 ms / Guest agent ping, started VM 105
Step   /  1059.77 ms /     5.88 ms / Guest agent ping, stopped VM 102
Timing /  1059.86 ms /   134.95 ms / Done
```

## Usage

The library provides a modern, fluent interface built on asyncio and aiohttp, designed to mirror the structure of the Proxmox VE API while maintaining strict type safety via dataclasses.

Instead of passing endpoints via string formatting or multi-level item lookups, aioproxmox exposes clean, chainable endpoint paths. All data responses are fully validated dataclass objects rather than raw nested dictionaries.

```python
import asyncio
import aiohttp
import aioproxmox


async def main():
    async with aiohttp.ClientSession() as session:
        # Initialize the type-safe client backend
        pve = aioproxmox.ProxmoxVE(
            session=session,
            host="192.168.1.100",
            user="root@pam",
            password="your_secure_password",
            verify_ssl=False,
        )

        cluster = await pve.connect()
        print(f"Connected to cluster with: {len(cluster.resources)} resources")

        lxc_status = await pve.nodes("pvex").lxc(501).status.current()
        print(f"Container Memory: {lxc_status.mem} bytes")

        cluster_resources = await pve.cluster.resources()
        print(f"Total cluster resources tracked: {len(cluster_resources.resources)}")

        node_status = await pve.nodes("pvex").status()
        print(f"Node CPU usage: {node_status.cpu * 100}%")

        vm_status = await pve.nodes("pvex").qemu(102).status.current()
        print(f"VM {vm_status.name} Status: {vm_status.status}")


if __name__ == "__main__":
    asyncio.run(main())
```

### Contrast from Proxmoxer

| Feature | `proxmoxer` (Generic String Wrapper) | `aioproxmox` (Type-Safe Telemetry Client) |
| :--- | :--- | :--- |
| **I/O Strategy** | Synchronous (blocks the event loop) | Native Asynchronous (`aiohttp`) |
| **Path Navigation** | Verbatim endpoint strings / properties | Fluid, chainable endpoint paths |
| **Terminal Calls** | Explicit method tags required (`.get()`) | Direct execution or explicit telemetry targets |
| **Data Format** | Untyped primitives (`dict` / `list`) | Validated `Mashumaro` Dataclasses |

```python
"""Example implementation, see script/live_test.py for more examples."""

from proxmoxer import ProxmoxAPI

# Initialize synchronous client
proxmox = ProxmoxAPI(
    "192.168.1.100", user="root@pam", password="your_secure_password", verify_ssl=False
)

# 1. Fetch cluster resources (returns raw lists of dicts)
resources = proxmox.cluster.resources.get()
print(f"Total cluster resources tracked: {len(resources)}")

# 2. Fetch specific physical node status
node_status = proxmox.nodes("pvex").status.get()
print(f"Node CPU usage: {node_status.get('cpu', 0) * 100}%")

# 3. Fetch QEMU VM status
vm_status = proxmox.nodes("pvex").qemu(102).status.current.get()
print(f"VM Status: {vm_status.get('status')}")

# 4. Fetch LXC container status
lxc_status = proxmox.nodes("pvex").lxc(501).status.current.get()
print(f"Container Memory: {lxc_status.get('mem')} bytes")
```

## Documentation

* [Falling back to another node](docs/failover.md) — how the client learns the cluster's other hosts, and when it moves.
* [The Proxmox API schema](docs/schema.md) — where `schema/pve_api.json` comes from, and how the endpoints are held against it.
* [Changelog](CHANGELOG.md) — what changed in each release.

## Development Diagnostics

The repository provides a diagnostic CLI utility to verify authentication mechanics, cookie/ticket attachment, and data serialization against live systems.

### Running the Live Test Script

Execute the script from the root directory by providing your targeted cluster parameters:

```bash
script/live_test.py <host-ip-or-fqdn> "<user@realm>" ["<password>"] [--otp <code>] [--verify_ssl] [--timeout <seconds>] [--debug]
```

Leave out the password to be asked for it, which keeps it out of your shell history. The script only reads: it starts, stops or snapshots nothing. It checks that the failover probe accepts the host it connected to, and runs every other call on the node, guest and container it finds first.
