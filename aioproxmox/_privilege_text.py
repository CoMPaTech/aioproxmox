"""What Proxmox checks but only describes in text - maintained by hand.

`_privilege_data.py` holds the checks the API schema states. A few routes
this library calls check more than that, or depend on a parameter, and say
so only in their description. The handler does the check in code, so the
schema has nothing a generator could read. Each one is written down here
from the Proxmox source, in the same shape as the generated data, with the
request's parameters deciding which applies.

Each entry gives what Proxmox checks before it accepts the request, as far
as the parameters show it, which is also what the Proxmox web interface
goes by. Where it checks more per guest while the task runs (`suspendall`),
the docstring of the entry says so.

Suspending to disk also needs `Datastore.AllocateSpace` on the storage the
state is written to. A `Check` can't hold that: its alternatives each name
one path, and this is a second path needed on top of the guest's. For one
VM, Proxmox checks it before accepting the request, on `/storage/` and the
`statestorage` parameter or, without it, the state storage from the VM's
config. For `suspendall`, it checks it per guest when the task runs.

The test holds every entry, without parameters, against what the schema
states for the route, so a schema that starts stating a check of its own
shows up as a failing test, not as a stale entry.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import re
from typing import Any

Entry = tuple[tuple[str, tuple[str, ...], bool], ...]

POWER = "VM.PowerMgmt"
DISK = "VM.Config.Disk"


def _is_set(params: Mapping[str, Any], name: str) -> bool:
    """Return whether a boolean parameter is set, as Proxmox reads it.

    An API parameter takes a JSON boolean, 1 or 0, or the strings "1" and
    "0" (pve-common `JSONSchema.pm`); Proxmox refuses anything else, so it
    counts as not set here.
    """
    value = params.get(name)
    return value is True or (type(value) is int and value == 1) or value == "1"


def _lists_guests(params: Mapping[str, Any]) -> bool:
    """Return whether `vms` names at least one guest.

    Read as pve-common's `split_list` reads it: a value with a NUL in it
    is split on NUL alone (Perl's split drops the empty fields at the end,
    so a NUL-only value names none), any other on commas, semicolons and
    whitespace. So an empty or blank value names none and counts as not
    passed. A value that is neither text, a guest ID nor a list of them
    names none either.
    """
    value = params.get("vms")
    if isinstance(value, str):
        if "\x00" in value:
            return any(value.split("\x00"))
        return any(re.split(r"[\s,;]+", value))
    if type(value) is int:
        return True
    if isinstance(value, list | tuple):
        return any(str(item).strip() for item in value if type(item) in (str, int))
    return False


def _start_stop_all(params: Mapping[str, Any]) -> Entry:
    """Start or stop all guests on a node (pve-manager `PVE/API2/Nodes.pm`).

    `VM.PowerMgmt` on `/`. With `vms`, `VM.PowerMgmt` on each guest it
    names will do instead. A role on `/vms` doesn't count as `/`, since
    privileges propagate down the tree, not up.
    """
    if _lists_guests(params):
        return (("/", (POWER,), False), ("/vms/{vmid}", (POWER,), False))
    return (("/", (POWER,), False),)


def _suspend_all(params: Mapping[str, Any]) -> Entry:
    """Suspend all VMs on a node to disk (pve-manager `PVE/API2/Nodes.pm`).

    `VM.PowerMgmt` and `VM.Config.Disk` on `/`. With `vms`, `VM.PowerMgmt`
    on each guest it names will do instead. With or without `vms`, each
    guest is then suspended to disk, which checks `VM.Config.Disk` on it
    and `Datastore.AllocateSpace` on its state storage while the task runs,
    and a guest that fails is skipped, not suspended. That isn't listed:
    the request is accepted without it, and the web interface's bulk
    suspend asks only for `VM.PowerMgmt` as well.
    """
    if _lists_guests(params):
        return (("/", (POWER, DISK), False), ("/vms/{vmid}", (POWER,), False))
    return (("/", (POWER, DISK), False),)


def _suspend(params: Mapping[str, Any]) -> Entry:
    """Suspend one VM (qemu-server `PVE/API2/Qemu.pm`, `vm_suspend`).

    The schema states `VM.PowerMgmt` on the VM. With `todisk` (hibernate),
    Proxmox also checks `VM.Config.Disk` on the VM.
    """
    if _is_set(params, "todisk"):
        return (("/vms/{vmid}", (POWER, DISK), False),)
    return (("/vms/{vmid}", (POWER,), False),)


TEXT_CHECKS: dict[tuple[str, str], Callable[[Mapping[str, Any]], Entry]] = {
    ("POST", "nodes/{node}/startall"): _start_stop_all,
    ("POST", "nodes/{node}/stopall"): _start_stop_all,
    ("POST", "nodes/{node}/suspendall"): _suspend_all,
    ("POST", "nodes/{node}/qemu/{vmid}/status/suspend"): _suspend,
}
