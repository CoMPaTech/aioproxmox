# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.0] - 2026-12-31

### Added

- `required_privileges()` and `privileges_for()` take the request's parameters as `params`, and answer for the checks Proxmox describes only in text: `startall` and `stopall` need `VM.PowerMgmt` on `/`, `suspendall` needs `VM.PowerMgmt` and `VM.Config.Disk` on `/`, and with `vms` the same privileges on each guest named will do instead (for `suspendall`, `VM.PowerMgmt` alone; Proxmox then skips a guest without `VM.Config.Disk` on it). A VM's `status/suspend` with `todisk` also needs `VM.Config.Disk` on the VM. Before, the `...all` routes answered `None` and suspend answered without `VM.Config.Disk`. `Datastore.AllocateSpace` on the storage the state is written to isn't listed, since a check can't hold a second path on top of the guest's (#110)
- `nodes(node).disks(skipsmart=True)` lists the disks without running smartctl, so SMART wakes no hard disk that has spun down and there is no smartctl time per disk. Proxmox still runs `pvs`, `lvs` and `zpool list` to fill in `used`, which can read a disk that LVM or ZFS scans. `type` is still known; `health` is `UNKNOWN` and `wearout` `N/A` for every disk, so `healthy` and `wearout` are `None` (#111)
- `nodes(node).disk_smart(disk)` reads one disk's SMART data (`disks/smart`) as `NodeDiskSmart`: `health` and `healthy` as for the disk list, `type` (`SmartFormat`: `ata` or `text`), the ATA attribute table as `SmartAttribute`s (`id`, `name`, `flags`, `normalized`, `worst`, `threshold`, `fail`, `raw`), smartctl's `text` for NVMe and SAS, and `wearout`: the number the disk list gives for an SSD or NVMe disk, worked out for ATA from the attributes the way Proxmox does. `healthonly=True` asks for the verdict alone. It still runs smartctl, so it wakes a hard disk too; with `disks(skipsmart=True)` and this for SSDs and NVMe disks only, SMART leaves the hard disks alone. Leave out NVMe disks over a fabric (`transport` `nvme-fc`, `nvme-tcp` or `nvme-rdma`) too: Proxmox's own list skips SMART for them, since smartctl can stall there. A row that can't be read is left out and a format newer than the library becomes `UNKNOWN`, each logged once. Needs `Sys.Audit` on `/` (#111)

## [0.3.1] - 2026-12-28

### Added

- `qemu(...).config()` and `lxc(...).config()` read a guest's network devices from its config, as a `QemuConfig` with a `QemuNetwork` per `netN` (`model`, `macaddr`, `bridge`) or an `LXCConfig` with an `LXCNetwork` per `netN` (`name`, `hwaddr`, `bridge`). A `netN` value that isn't text is left out, and an address that can't be read becomes `None`; each is logged once per guest and entry. Addresses are lower case. `macs` lists once each address that names the guest, leaving out `00:00:00:00:00:00` and multicast addresses (`ff:ff:ff:ff:ff:ff` included), which can't identify one device; `all_macs` keeps them. A NIC model newer than the library is kept as Proxmox spells it and logged once. It reads the values in effect, answers for stopped guests too, and needs `VM.Audit` (#102)
- `nodes(node).disks()` reads a node's disks (`disks/list`, partitions left out) as `NodeDisks`, a `NodeDisk` each with `devpath`, `type` (`DiskType`), `size`, `health`, `wearout`, `model`, `serial`, `vendor`, `wwn`, `by_id_link`, `transport`, `used`, `rpm` and `gpt`. `healthy` is `True` when SMART's check passed (`PASSED`, or `OK` for SAS), `False` for any other verdict (such as `FAILED!`), and `None` when there is none (`UNKNOWN`, `SMART Disabled`). `wearout` is the percentage of rated life left, possibly with decimals and below 0 past the rated life, and `None` where SMART gives none (`N/A` for a hard disk). `rpm` is read also when Proxmox sends it as a string, and is `None` when the speed isn't known. Two disks can share `wwn` and `by_id_link`, so use `serial`, when there is one, to tell them apart. A disk type newer than the library becomes `UNKNOWN`, and an entry that can't be read is left out; each is logged once. Proxmox runs smartctl on every disk on each call, which wakes a hard disk that has spun down and can take up to 10 seconds per disk that is failing, so poll it on a slow cadence; `timeout` overrides the client's for the call. Needs `Sys.Audit` on the node (#103)
- `nodes(node).rrddata()` reads a node's statistics over a time frame (`RRDTimeframe`, one hour by default; `cf` takes `RRDConsolidation.MAX` for peaks) as `NodeRRDData`, its `rows` oldest first and `latest` the newest. A `NodeRRDRow` holds `time` and, as Proxmox names them, CPU, I/O wait, load, memory, ARC, swap, root disk, network and pressure values. `netin` and `netout` are bytes per second over the row's interval, summed over the node's physical interfaces: the traffic in and out of the node, guests', VLANs' and bonds' included, but not traffic that stays inside it (between guests on one bridge). A rate, not a counter. A value Proxmox leaves out of a row (as it does for the network in the minute a node starts) is `None`, not 0, and so is NaN or infinity. A row that can't be read is left out and logged once. Needs `Sys.Audit` on the node (#104)
- `ClusterStatus.local` is the node that answered, or `None`. `learn_hosts_from_cluster()` can take a `ClusterStatus` the caller has just read, so a caller that needs the local node reads `cluster/status` once (#105)

### Changed

- `learn_hosts_from_cluster()` replaces the hosts it learned before when `cluster/status` names a node, so a node that left is forgotten, and keeps them when the answer names none or can't be read. It returns the hosts besides the configured one, for a caller to store and pass to `learn_hosts()` at its next start. With certificate verification on and the configured host given by name, every node is tried as `<node>.<domain>` before its address (#101)

### Fixed

- A login answer without a ticket raises `ProxmoxResponseError` instead of a bare `KeyError` or `TypeError`, and a capability category Proxmox adds later no longer fails the login (#101)

## [0.3.0] - 2026-12-28

### Added

- `lxc(...).status.shutdown()` shuts a container down cleanly, where `stop()` cuts it off at once (#95)
- Once a caller has read the permissions (`access.permissions()`), the client tries to read them again before the next request when they are older than `permissions_max_age` (default 15 minutes; `None` turns this off, 0 or less is refused). `pve.permissions` is then a new object, so a caller sees a change by comparing it with the one it had. Best effort: a read that fails or times out keeps the old permissions until the next try, and a client without a timeout gives it 30 seconds at most; a refused login or a host that is gone is raised (#95)
- `access.permissions()` takes a `timeout`, and raises a `ProxmoxError` for an answer that isn't a map of paths instead of an `AttributeError` (#95)
- `AGENTS.md`, an agent guide, and `docs/review.md`, a review checklist for changes and pull requests (#91)

### Changed

- `cluster.status()` returns a `ClusterStatus` model instead of a list of dicts: `cluster` holds the cluster entry (`None` on a standalone node) and `nodes` one `ClusterStatusNode` per node, with `local`, `online` and `quorate` as booleans. Entries of an unknown type, or that can't be read, are logged and left out (#92)
- Tooling and test dependencies updated (#89, #90, #97, #98, #99)

### Fixed

- `qemu(...).status.current()` and `lxc(...).status.current()` raise the error of their fallback `cluster/resources` fetch as it is, instead of as `ResourceNotFoundError`: refused credentials (`ProxmoxAuthError`) or a host that went away (`ProxmoxConnectionError`) no longer look like a guest that doesn't exist (#94)
- `qemu(...).status.current()` no longer fails for a VM in a QEMU run state `QmpStatus` didn't list (`io-error`, `inmigrate`, `suspended`, `guest-panicked` and others): `QmpStatus` knows all of QEMU's run states, and one it doesn't know is logged once and read as `QmpStatus.UNKNOWN` (#96)

## [0.2.3] - 2026-12-17

### Added

- `verify_ssl` on `ProxmoxVE` and `ProxmoxHTTPAuthBase` takes an `ssl.SSLContext` as well as a `bool`, so a cluster that signs its own certificates can be verified against its CA; the context is used for the login, every request and the failover probe. See `docs/certificates.md` (#88)

## [0.2.2] - 2026-12-17

### Changed

- The failover probe asks `access/ticket` without credentials instead of `version` with the client's ticket or token, so credentials are no longer sent to an address the client has not heard from yet (#78)
- The failover probe only accepts an answer that looks like Proxmox's: HTTP 200 or 201 with a JSON body. An error status, a `401` or a page that is not JSON now means the host is not there; before, any answer counted. This applies to the current host as well as to candidates. The probe checks what the answer looks like, not which host gave it: with `verify_ssl` off, anything on a reused address that answers with JSON still passes (#78)
- `check_and_refresh()` returns whether it had to log in with the password; `relogin()` takes an optional `stale_ticket` (#75, #76)

### Fixed

- Guests on a node that has been offline for more than about 5 minutes are listed with an empty name and zero for `template`, `maxcpu`, `maxmem` and `maxdisk`, instead of being dropped with a parse error; Proxmox no longer sends those values once the node's stats expire (#85)
- Two-factor login sends the one-time code itself; it sent `totp:True`, so two-factor login never worked (#77)
- A one-time code is never sent twice: with two-factor login a `401` or a refused ticket renewal is raised instead of logging in again (#77)
- A burst of requests after an outage renews the ticket and logs in once between them, instead of once per request (fewer failed logins for fail2ban to count) (#76)
- A ticket renewal that moved to another node or logged in with the password counts as the request's one move and one login (#75)
- A login after a `401` fails over from the host it was made on, not the host the `401` came from (#75)
- A client with `timeout=0` still limits its probes to `PROBE_TIMEOUT` (#75)

### Security

- Redirects are no longer followed for requests or logins, so the password, ticket or one-time code is not sent on to wherever a redirect points; a `3xx` is raised as `ProxmoxAPIError` (#75)

## [0.2.1] - 2026-12-03

### Added

- Storage plugin types `btrfs`, `cifs`, `esxi`, `glusterfs`, `iscsi`, `iscsidirect`, `zfs` and `zfspool` (home-assistant/core#196344) (#81)

### Changed

- Each unknown resource type, status, architecture or storage plugin value is logged once, not on every request (#81)

## [0.2.0] - 2026-11-29

### Added

- `QemuAgentStatus` enum (`responding`, `not_running`, `not_configured`, `vm_not_running`) (#74)
- `request()` takes an optional `timeout` that overrides the client timeout for that request (#74)

### Changed

- **Breaking:** the QEMU guest agent's `ping()` returns a `QemuAgentStatus` instead of a `bool`, and takes an optional `timeout`. Errors other than the agent or VM not running are raised, so a refused permission or an unreachable node is no longer reported as a dead agent (#74)

## [0.1.7] - 2026-11-24

### Added

- Failover to another cluster node: `learn_hosts()` and `learn_hosts_from_cluster()` collect the other nodes (the latter from `cluster/status` through the new `ClusterEndpoint.status()`), and on a connection error the client moves to the next node that answers. `host` and `hosts` say where the client is; a switch is logged as a warning. See `docs/failover.md` (#62)

### Fixed

- A ticket refused after a host was away for more than two hours is renewed by logging in again with the stored password, and a request refused with `401` is repeated once after that login. A `401` for an API token stays final (#62)

## [0.1.6] - 2026-11-22

### Added

- `aioproxmox.privileges`: the privileges Proxmox checks for each API route, generated from Proxmox's own API schema (#44)

### Changed

- Every endpoint is checked against Proxmox's published API schema in the tests (path, method and parameter names). The schema extract and the scripts that maintain it are not part of the package (#44)

## [0.1.5] - 2026-11-14

### Added

- `ProxmoxNodeUnreachableError`, a `ProxmoxAPIError` with the HTTP status and request path, raised when Proxmox answers that the node is unreachable (#59)

## [0.1.4] - 2026-11-05

### Fixed

- Cluster resources of type `pool`, `sdn` and `openvz` are skipped without being reported as unknown (#56)

## [0.1.3] - 2026-11-02

### Added

- `ProxmoxSSLError`, `ProxmoxTimeoutError`, `ProxmoxConnectionError` and `ProxmoxResponseError` for SSL failures, timeouts, connection problems and unreadable responses (#51)
- Cluster resources by type: nodes, QEMU virtual machines, LXC containers and storage (#51)

### Changed

- Hostnames and IPv6 addresses are handled consistently, including a port given with the host (#51)
- Finding a VM's node searches both QEMU and LXC resources (#51)
- Error responses include details from the response body when there are any (#51)

### Fixed

- A `401` raises `ProxmoxAuthError` (#51)

## [0.1.2] - 2026-10-21

### Added

- Permission checks can target a single path without replacing the client's cached permissions; leaving out the path still reads and caches the full map (#48)

### Fixed

- Permission inheritance respects exact-path privileges, propagation, and paths left out of the result at the top level (#48)

## [0.1.0] - 2026-10-12

### Changed

- First stable release, following the `0.0.x` alpha releases (#47)
