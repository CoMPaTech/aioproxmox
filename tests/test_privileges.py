"""Tests for what Proxmox requires before it answers a route."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

from aioproxmox._privilege_data import CHECKS
from aioproxmox._privilege_text import TEXT_CHECKS
from aioproxmox.privileges import Check, privileges_for, required_privileges

sys.path.insert(0, str(Path(__file__).parent.parent / "script"))

from generate_privileges import UnsupportedCheck, alternatives, entries
from routes import collect


def test_a_single_privilege_on_a_node() -> None:
    """Test the plain case: one privilege, one path, all of them needed."""
    check = required_privileges("GET", "nodes/{node}/apt/update")

    assert check is not None
    assert [(p.path, p.privileges, p.any_of) for p in check] == [
        ("/nodes/{node}", ("Sys.Modify",), False)
    ]
    assert check.render() == "['perm','/nodes/{node}',['Sys.Modify']]"


def test_either_of_two_privileges() -> None:
    """Test the guest agent, where one of two privileges is enough.

    Worth having from the schema rather than from memory: the
    documentation is usually quoted as `VM.GuestAgent.Audit` alone, and
    `VM.GuestAgent.Unrestricted` satisfies it just as well.
    """
    check = required_privileges("POST", "nodes/{node}/qemu/{vmid}/agent/ping")

    assert check is not None
    privileges = next(iter(check))
    assert privileges.path == "/vms/{vmid}"
    assert privileges.privileges == (
        "VM.GuestAgent.Audit",
        "VM.GuestAgent.Unrestricted",
    )
    assert privileges.any_of
    assert check.render() == (
        "['perm','/vms/{vmid}',"
        "['VM.GuestAgent.Audit','VM.GuestAgent.Unrestricted'],'any',1]"
    )


def test_the_three_shapes_a_check_comes_in() -> None:
    """Test the reader of the schema's own check syntax, including `or`.

    Proxmox writes a leaf check as `["perm", path, [privileges]]`, appends
    `"any", 1` where one privilege of the list is enough, and combines
    leaves with `["or", check, check]`. No route this library calls
    carries the `or` form today, so it is held against the syntax rather
    than against whichever endpoint happens to use it.
    """
    # The generator hands back (path, privileges, any_of) per alternative.
    assert alternatives(["perm", "/nodes/{node}", ["Sys.Audit"]]) == (
        ("/nodes/{node}", ("Sys.Audit",), False),
    )
    assert alternatives(
        ["perm", "/vms/{vmid}", ["VM.GuestAgent.Audit", "VM.X"], "any", 1]
    ) == (("/vms/{vmid}", ("VM.GuestAgent.Audit", "VM.X"), True),)
    assert alternatives(
        [
            "or",
            ["perm", "/", ["Sys.Audit"]],
            ["perm", "/nodes/{node}", ["Sys.Audit"]],
        ]
    ) == (
        ("/", ("Sys.Audit",), False),
        ("/nodes/{node}", ("Sys.Audit",), False),
    )


def test_the_node_commands_need_power_management() -> None:
    """Test a command route, which is where a refused button ends up."""
    check = required_privileges("POST", "nodes/{node}/status")

    assert check is not None
    assert check.render() == "['perm','/nodes/{node}',['Sys.PowerMgmt']]"


@pytest.mark.parametrize(
    "path",
    [
        # Proxmox filters these by what the credentials may see instead.
        "cluster/resources",
        "nodes/{node}/qemu",
        "access/permissions",
        # vzdump describes its requirement in prose, not as a check.
        "nodes/{node}/vzdump",
    ],
)
def test_routes_without_a_stated_check(path: str) -> None:
    """Test a route the schema states no check for says so, rather than guessing.

    Held against the schema as well: if Proxmox starts stating a check for
    one of these, this fails rather than passing because the map happens
    not to hold the route.
    """
    schema = json.loads(
        (Path(__file__).parent.parent / "schema" / "pve_api.json").read_text(
            encoding="utf-8"
        )
    )
    for method, info in schema[f"/{path}"].items():
        assert "check" not in info, f"{method} {path} states {info['check']} now"
    assert required_privileges("GET", path) is None
    assert required_privileges("POST", path) is None


def test_a_path_as_it_is_actually_called() -> None:
    """Test the lookup that takes a real path and fills the ids in."""
    check = privileges_for("POST", "nodes/pve/qemu/101/agent/ping")

    assert check is not None
    assert check.render() == (
        "['perm','/vms/101',"
        "['VM.GuestAgent.Audit','VM.GuestAgent.Unrestricted'],'any',1]"
    )
    assert privileges_for("GET", "nodes/pve/apt/update") is not None
    assert (
        privileges_for("GET", "nodes/pve/apt/update").render()  # type: ignore[union-attr]
        == "['perm','/nodes/pve',['Sys.Modify']]"
    )


def test_a_path_nobody_calls() -> None:
    """Test something outside the library's routes is not answered with a guess."""
    assert privileges_for("GET", "nodes/pve/no/such/thing") is None
    assert privileges_for("DELETE", "nodes/pve/apt/update") is None
    # An empty segment is no node.
    assert privileges_for("GET", "nodes//apt/update") is None


def test_a_value_that_contradicts_the_path() -> None:
    """Test a value passed along has to agree with the path it fills."""
    with pytest.raises(ValueError, match="vmid=999"):
        privileges_for("POST", "nodes/pve/qemu/101/agent/ping", vmid=999)
    # Agreeing, or only filling what the path leaves open, is fine.
    check = privileges_for("POST", "nodes/pve/qemu/101/agent/ping", vmid=101)
    assert check is not None
    assert next(iter(check)).path == "/vms/101"
    # A path that is no route's has nothing to contradict.
    assert privileges_for("POST", "nodes/pve/qemu/101/no/such", vmid=999) is None
    # And a value the route has no placeholder for changes nothing.
    assert privileges_for("GET", "nodes/pve/status", storage="local") == (
        privileges_for("GET", "nodes/pve/status")
    )


def test_the_generated_data_is_what_the_schema_says() -> None:
    """Test the committed module is what the generator would write now.

    A refreshed schema that changes a privilege has to be regenerated;
    this is what says so, instead of the library quietly naming the
    privilege of a Proxmox release ago.
    """
    assert entries() == CHECKS


def test_a_check_shape_that_is_not_described_raises() -> None:
    """Test the generator refuses shapes it cannot describe, rather than flattening them."""
    with pytest.raises(UnsupportedCheck):
        alternatives(["and", ["perm", "/", ["Sys.Audit"]]])
    with pytest.raises(UnsupportedCheck):
        alternatives([])
    # The clone routes: a plain requirement without the pool condition
    # would read as less than Proxmox asks for.
    with pytest.raises(UnsupportedCheck):
        alternatives(["perm", "/vms/{vmid}", ["VM.Clone"], "require_param", "pool"])


def _routes(check: Check | None) -> list[tuple[str, tuple[str, ...], bool]]:
    """Return a check's alternatives as plain tuples, for comparing."""
    assert check is not None
    return [(p.path, p.privileges, p.any_of) for p in check]


@pytest.mark.parametrize("action", ["startall", "stopall"])
def test_starting_or_stopping_all_guests_needs_the_root(action: str) -> None:
    """Test the check startall and stopall only describe in text.

    Without `vms`, Proxmox checks `VM.PowerMgmt` on `/` in the handler. A
    role on `/vms` doesn't do, which is what a caller reading the schema
    (no check) would guess wrong.
    """
    route = f"nodes/{{node}}/{action}"

    assert _routes(required_privileges("POST", route)) == [
        ("/", ("VM.PowerMgmt",), False)
    ]
    # An empty or blank list names no guest, so it counts as not passed.
    none: tuple[object, ...] = (
        "",
        " , ",
        "\x00",
        "\x00\x00",
        [],
        None,
        [None],
        True,
        1.5,
    )
    for vms in none:
        assert _routes(required_privileges("POST", route, params={"vms": vms})) == [
            ("/", ("VM.PowerMgmt",), False)
        ]
    some: tuple[str | int | list[int], ...] = (
        "101,102",
        "101 102",
        "101\x00102",
        "\x00101",
        101,
        [101, 102],
    )
    for listed in some:
        assert _routes(required_privileges("POST", route, params={"vms": listed})) == [
            ("/", ("VM.PowerMgmt",), False),
            ("/vms/{vmid}", ("VM.PowerMgmt",), False),
        ]


def test_suspending_all_guests_also_needs_disk_config() -> None:
    """Test suspendall, which suspends to disk and so needs VM.Config.Disk."""
    route = "nodes/{node}/suspendall"

    assert _routes(required_privileges("POST", route)) == [
        ("/", ("VM.PowerMgmt", "VM.Config.Disk"), False)
    ]
    assert _routes(required_privileges("POST", route, params={"vms": "101"})) == [
        ("/", ("VM.PowerMgmt", "VM.Config.Disk"), False),
        ("/vms/{vmid}", ("VM.PowerMgmt",), False),
    ]
    check = required_privileges("POST", route)
    assert check is not None
    assert check.render() == "['perm','/',['VM.PowerMgmt','VM.Config.Disk']]"


@pytest.mark.parametrize(
    ("todisk", "disk"),
    [
        (None, False),
        (0, False),
        (False, False),
        ("0", False),
        (1, True),
        (True, True),
        ("1", True),
        # Proxmox refuses these, so they don't count as set.
        ("yes", False),
        ("true", False),
        (2, False),
    ],
)
def test_suspending_a_vm_to_disk(todisk: object, disk: bool) -> None:
    """Test `todisk` on a VM's suspend, which Proxmox checks in the handler."""
    privileges = ("VM.PowerMgmt", "VM.Config.Disk") if disk else ("VM.PowerMgmt",)

    check = privileges_for(
        "POST", "nodes/pve/qemu/101/status/suspend", params={"todisk": todisk}
    )

    assert _routes(check) == [("/vms/101", privileges, False)]


def test_a_route_written_by_hand_found_by_its_path() -> None:
    """Test a route the schema has no check for is found by its real path."""
    check = privileges_for("POST", "nodes/pve/startall", params={"vms": "101"})

    assert check is not None
    assert check.render() == (
        "['perm','/',['VM.PowerMgmt']] or ['perm','/vms/{vmid}',['VM.PowerMgmt']]"
    )
    # Filled in for one guest of the list at a time.
    filled = "['perm','/',['VM.PowerMgmt']] or ['perm','/vms/101',['VM.PowerMgmt']]"
    assert check.substitute(vmid=101).render() == filled
    check = privileges_for(
        "POST", "nodes/pve/startall", params={"vms": "101"}, vmid=101
    )
    assert check is not None
    assert check.render() == filled


def test_params_leave_other_routes_alone() -> None:
    """Test a parameter only matters to the routes written down by hand."""
    assert required_privileges(
        "POST", "nodes/{node}/status", params={"todisk": 1}
    ) == required_privileges("POST", "nodes/{node}/status")


def test_routes_written_by_hand_still_match_the_schema() -> None:
    """Test every hand-written route against the library and the schema.

    The route has to be one the library calls. Without parameters, an
    entry has to keep whatever the schema states for the route, so a
    refreshed schema that starts stating a check of its own fails here,
    and the entry gets looked at again instead of going stale.
    """
    routes, _ = collect()
    called = {(route.method, route.path) for route in routes}
    stated = entries()

    for route, text in TEXT_CHECKS.items():
        assert route in called, f"{route} is not a route the library calls"
        assert text({}) == stated.get(route, text({})), (
            f"{route}: the schema states {stated[route]} now"
        )
    # The ...all routes state no check at all; suspend states VM.PowerMgmt.
    assert {route for route in TEXT_CHECKS if route in stated} == {
        ("POST", "nodes/{node}/qemu/{vmid}/status/suspend")
    }
