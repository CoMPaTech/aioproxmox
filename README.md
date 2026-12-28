# Asynchronous Python library for Proxmox products

An asynchronous, type-safe Python client for Proxmox products, starting with Proxmox VE: clusters, nodes, guests and storage.

## Why another Proxmox library

Most Proxmox clients, [proxmoxer](https://github.com/proxmoxer/proxmoxer) first among them, are thin wrappers: you name a path and get back whatever JSON Proxmox sent. That keeps them small and lets them reach the whole API, but it leaves every caller to work out what the answer means.

aioproxmox takes the other route, and models what it fetches:

* **Reads return typed models.** Endpoints return dataclasses, not dicts. The models are written from Proxmox's API documentation and then checked against what clusters actually send, so they also accept what the documentation leaves out: guests on an offline node arrive without a name, and storage that is offline reports no capacity at all.
* **Every route the endpoints call is checked against Proxmox's own API schema.** A route the schema doesn't know fails the tests, and where the schema states which privilege a route checks, `aioproxmox.privileges` tells you (see [The Proxmox API schema](docs/schema.md)).
* **The client handles a cluster.** It renews tickets, logs in again where it may, and moves to another node when its host goes away (see [Falling back to another node](docs/failover.md)).
* **Releases are built and published from CI**, so each version on PyPI can be traced to its source.

aioproxmox started as the client for Home Assistant's Proxmox VE integration, which used proxmoxer from 2019 and moved to aioproxmox in November 2026. Home Assistant was the reason, not the only audience: projects such as [proxmox-sdk](https://github.com/emersonfelipesp/proxmox-sdk) show there is a wider need for async Proxmox clients, and aioproxmox is meant for any async Python caller.

So far the work has gone into a properly released async client for Proxmox VE. The aim is to cover Proxmox as a whole, more of VE and later Backup Server and Datacenter Manager, modelled the same way. The trade-off is pace: aioproxmox only covers what it has modelled, and grows one endpoint at a time.

## Maintenance

aioproxmox is maintained by [CoMPaTech](https://github.com/CoMPaTech), [erwindouna](https://github.com/erwindouna) and [mZ738](https://github.com/mZ738). It lives under a personal account for now; we intend to move it to a GitHub organization, so it doesn't depend on one account and more maintainers can join. If you'd like to help, open an issue.

## Features

* **Strict Asynchronous Execution:** Native `aiohttp` implementation designed never to block the event loop.
* **Unified REST Client:** Centralized HTTP architecture managing internal auth tickets, cookie construction, and CSRF token propagation seamlessly.
* **Granular Telemetry Models:** Distinct dataclasses separating cluster maps from deep host (`NodeStatus`), VM (`QemuStatus`), and container (`LXCStatus`) sensor profiles.
* **Smart Reconciliation:** Automated cache pruning to instantly evict vanished or decommissioned resources from tracking tables using fast set operations.
* **Password, Two-Factor or API Token:** Log in with a password (with a TOTP one-time code via `otp=`) or with an API token (`token_name=` / `token_value=`). An expired ticket is renewed, and with a password a refused renewal logs in again, without the caller noticing. A one-time code is never sent twice: after a two-factor login, a ticket that can no longer be renewed (an outage of more than two hours) raises `ProxmoxAuthError`, and the caller has to log in again with a fresh code.
* **Cluster Failover:** The client learns the other nodes of the cluster (`learn_hosts_from_cluster()`) and moves to the next one that answers when its host goes away. See [Falling back to another node](docs/failover.md).
* **Guest Network Devices:** `qemu(vmid).config()` and `lxc(vmid).config()` list the NICs Proxmox gives a guest, with their addresses, also for a stopped guest. `macs` holds the addresses that name the guest on the network, for linking it to what a router or scanner sees; `all_macs` also keeps the all-zero, broadcast and multicast ones.
* **Required Privileges:** `aioproxmox.privileges` tells which Proxmox privilege a route checks, generated from Proxmox's own API schema.
* **Current Permissions:** once read, `pve.permissions` is read again before the next request when it is older than `permissions_max_age` (15 minutes by default). A privilege revoked in Proxmox is gone from `pve.permissions` after the next read that succeeds. Best effort: a read that fails keeps the old permissions until the next try, and a permissions object you kept doesn't change, so read `pve.permissions` again.

## Performance

PVE calls can be intense, the `live_test.py` script adds basic timing, especially storage is expensive. Every call is also logged on its own `Step` line with its duration, failed or not. Example for a one-node cluster with only local storage:

```text
Marker /  Total time /  Diff. time / Progress
Timing /     0.73 ms /     0.74 ms / Init
Timing /     0.80 ms /     0.02 ms / Setup
Timing /    67.85 ms /    67.04 ms / Connect
Timing /    71.76 ms /     3.82 ms / Learn hosts
Timing /    74.83 ms /     3.04 ms / Failover probe 192.0.2.10
Timing /    75.15 ms /     0.30 ms / Resource printing done
Timing /    75.21 ms /     0.04 ms / Time
Timing /    84.90 ms /     9.69 ms / Qemu List
Timing /   103.46 ms /    18.51 ms / LXC List
Timing /   103.56 ms /     0.03 ms / Qemu/LXC listing done
Timing /   107.49 ms /     3.92 ms / Node Status
Timing /   114.98 ms /     7.44 ms / VM Status
Timing /   126.80 ms /    11.76 ms / LXC
Timing /   126.90 ms /     0.05 ms / Check existing capabilities
Step   /   129.66 ms /     2.66 ms / Node version
Step   /   132.12 ms /     2.36 ms / Cluster status
Step   /   134.91 ms /     2.70 ms / Permissions (all, cached)
Step   /   135.86 ms /     0.77 ms / Permissions for /nodes/pvex
Step   /  3309.05 ms /  3173.12 ms / Storage
Step   /  3316.90 ms /     7.68 ms / Backups (last vzdump task)
Step   /  3322.48 ms /     5.47 ms / APT updates
Timing /  3322.79 ms /  3195.87 ms / Node and access calls done
Timing /  3322.96 ms /     0.14 ms / Offline lookups done
Step   /  3511.70 ms /   188.70 ms / Guest agent ping, started VM 105
Step   /  3517.82 ms /     6.00 ms / Guest agent ping, stopped VM 102
Timing /  3517.89 ms /   194.90 ms / Done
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

* [Certificates](docs/certificates.md) — what `verify_ssl` takes, and how to verify a cluster that signs its own.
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

Leave out the password to be asked for it, which keeps it out of your shell history. The script only reads: it starts, stops or snapshots nothing. It checks that the failover probe accepts every host it knows of, and runs every other call on the node, guest and container it finds first.
