"""Testing."""

import json
from pathlib import Path
from typing import Any

import pytest

from aioproxmox.model import pve

USERDATA = Path(__file__).parent.parent / "userdata"


def mock_pve_fixture(
    file: str = "single_924_cluster_resources.json",
) -> Any:
    """Represents raw data payload from a single-node Proxmox cluster."""
    userdata_file = USERDATA / file
    raw = json.loads(userdata_file.read_text(encoding="utf-8"))
    return raw.get("data", {})


@pytest.fixture(autouse=True)
def reset_logged_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let every test see the warning for an unknown value."""
    monkeypatch.setattr(pve, "_LOGGED_UNKNOWN", set())


@pytest.fixture
def mock_cluster_resources() -> list[dict]:
    """Return fixture cluster resources."""
    return mock_pve_fixture()


@pytest.fixture
def mock_cluster_backup_tasks() -> list[dict]:
    """Return fixture cluster backup tasks."""
    return mock_pve_fixture("single_924_cluster_tasks_vzdump.json")


@pytest.fixture
def mock_cluster_node_status() -> dict:
    """Return fixture cluster node status."""
    return mock_pve_fixture("single_924_cluster_node_status.json")


@pytest.fixture
def mock_cluster_status() -> list[dict]:
    """Return fixture cluster status of a standalone node."""
    return mock_pve_fixture("single_924_cluster_status.json")


@pytest.fixture
def mock_cluster_node_storage() -> list[dict]:
    """Return fixture cluster node storage."""
    return mock_pve_fixture("single_924_cluster_node_storage.json")


@pytest.fixture
def mock_cluster_node_storage_offline() -> list[dict]:
    """Return fixture cluster node storage partially offline."""
    return mock_pve_fixture("single_924_cluster_node_storage_offline.json")


@pytest.fixture
def mock_pve_dual_node_cluster_raw() -> list[dict]:
    """Represents raw data payload from a 2-node cluster with mixed VMs and LXCs."""
    return [
        # --- Physical Nodes ---
        {
            "id": "node/pve-01",
            "node": "pve-01",
            "type": "node",
            "status": "online",
            "cpu": 0.1,
            "maxcpu": 8,
            "mem": 16000,
            "maxmem": 32000,
            "disk": 1000,
            "maxdisk": 2000,
            "uptime": 100,
        },
        {
            "id": "node/pve-02",
            "node": "pve-02",
            "type": "node",
            "status": "online",
            "cpu": 0.1,
            "maxcpu": 8,
            "mem": 16000,
            "maxmem": 32000,
            "disk": 1000,
            "maxdisk": 2000,
            "uptime": 100,
        },
        # --- Virtual Machines (QEMU) ---
        {
            "id": "qemu/101",
            "vmid": 101,
            "name": "prod-app",
            "node": "pve-01",
            "type": "qemu",
            "status": "running",
            "template": 0,
            "maxcpu": 2,
            "maxmem": 4000,
            "maxdisk": 40,
        },
        {
            "id": "qemu/102",
            "vmid": 102,
            "name": "dev-db",
            "node": "pve-02",
            "type": "qemu",
            "status": "running",
            "template": 0,
            "maxcpu": 2,
            "maxmem": 4000,
            "maxdisk": 40,
        },
        # --- Linux Containers (LXC) ---
        {
            "id": "lxc/201",
            "vmid": 201,
            "name": "nginx-proxy",
            "node": "pve-01",
            "type": "lxc",
            "status": "running",
            "template": 0,
            "maxcpu": 1,
            "maxmem": 1000,
            "maxdisk": 10,
        },
        {
            "id": "lxc/202",
            "vmid": 202,
            "name": "mqtt-broker",
            "node": "pve-02",
            "type": "lxc",
            "status": "running",
            "template": 0,
            "maxcpu": 1,
            "maxmem": 1000,
            "maxdisk": 10,
        },
    ]


@pytest.fixture
def mock_qemu_config() -> dict[str, Any]:
    """Return a VM config with four NICs."""
    return mock_pve_fixture("single_924_qemu_config.json")


@pytest.fixture
def mock_lxc_config() -> dict[str, Any]:
    """Return a container config."""
    return mock_pve_fixture("single_924_lxc_config.json")


@pytest.fixture
def mock_node_disks() -> list[dict]:
    """Return fixture disks of a node: NVMe, two SATA SSDs sharing a WWN, an HDD."""
    return mock_pve_fixture("single_924_node_disks.json")


@pytest.fixture
def mock_node_disks_skipsmart() -> list[dict]:
    """Return the same disks as `disks/list?skipsmart=1` sends them: no SMART."""
    return mock_pve_fixture("single_924_node_disks_skipsmart.json")


@pytest.fixture
def mock_node_rrddata_hour() -> list[dict]:
    """Return fixture rrddata of a node over an hour, the node started mid-way."""
    return mock_pve_fixture("single_924_node_rrddata_hour.json")


@pytest.fixture
def mock_disk_smart_ata() -> dict[str, Any]:
    """Return PVE 9's SMART answer for a SATA SSD: the ATA attribute table."""
    return mock_pve_fixture("single_924_node_disk_smart_ata.json")


@pytest.fixture
def mock_disk_smart_nvme() -> dict[str, Any]:
    """Return PVE 9's SMART answer for an NVMe disk: smartctl's text."""
    return mock_pve_fixture("single_924_node_disk_smart_nvme.json")


@pytest.fixture
def mock_disk_smart_healthonly() -> dict[str, Any]:
    """Return PVE 9's SMART answer with `healthonly=1`: the verdict alone."""
    return mock_pve_fixture("single_924_node_disk_smart_healthonly.json")
