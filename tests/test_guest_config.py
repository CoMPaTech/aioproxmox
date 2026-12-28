"""Tests for reading a guest's network devices out of its config."""

import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from aioproxmox.endpoints import NodeEndpoint
from aioproxmox.exceptions import ProxmoxError
from aioproxmox.model.pve import LXCConfig, LXCNetwork, QemuConfig, QemuNetwork

# Spelled the way PVE writes them; most keys of a real config are left out
VM_CONFIG: dict[str, Any] = {
    "agent": "1",
    "digest": "0123456789abcdef0123456789abcdef01234567",
    "name": "web",
    "net0": "virtio=BC:24:11:2E:55:D1,bridge=vmbr0,firewall=1",
    "net2": "e1000=BC:24:11:0A:0B:0C,bridge=vmbr1,tag=20",
    "scsi0": "local-lvm:vm-101-disk-0,size=32G",
}
CONTAINER_CONFIG: dict[str, Any] = {
    "digest": "0123456789abcdef0123456789abcdef01234567",
    "hostname": "nginx",
    "net0": "name=eth0,bridge=vmbr0,firewall=1,hwaddr=BC:24:11:AB:CD:EF,ip=dhcp,type=veth",
    "net1": "name=eth1,bridge=vmbr1,hwaddr=BC:24:11:12:34:56,ip=10.0.0.5/24,type=veth",
}
MAC = "bc:24:11:01:02:03"


def _client(answer: Any) -> MagicMock:
    client = MagicMock()
    client.request = AsyncMock(return_value=answer)
    return client


@pytest.mark.asyncio
async def test_vm_config():
    """A VM's NICs come with their model and address, in netN order."""
    client = _client(VM_CONFIG)

    config = await NodeEndpoint(client, "pve-01").qemu(101).config()

    client.request.assert_called_once_with(
        "GET", "nodes/pve-01/qemu/101/config", params={"current": 1}
    )
    assert config.networks == [
        QemuNetwork(
            key="net0", model="virtio", macaddr="bc:24:11:2e:55:d1", bridge="vmbr0"
        ),
        QemuNetwork(
            key="net2", model="e1000", macaddr="bc:24:11:0a:0b:0c", bridge="vmbr1"
        ),
    ]
    assert config.macs == ["bc:24:11:2e:55:d1", "bc:24:11:0a:0b:0c"]


@pytest.mark.asyncio
async def test_container_config():
    """A container's interfaces come with their name inside the guest."""
    client = _client(CONTAINER_CONFIG)

    config = await NodeEndpoint(client, "pve-01").lxc(202).config()

    client.request.assert_called_once_with(
        "GET", "nodes/pve-01/lxc/202/config", params={"current": 1}
    )
    assert config.networks == [
        LXCNetwork(key="net0", name="eth0", hwaddr="bc:24:11:ab:cd:ef", bridge="vmbr0"),
        LXCNetwork(key="net1", name="eth1", hwaddr="bc:24:11:12:34:56", bridge="vmbr1"),
    ]
    assert config.macs == ["bc:24:11:ab:cd:ef", "bc:24:11:12:34:56"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["qemu", "lxc"])
@pytest.mark.parametrize("answer", [None, [], "net0"])
async def test_config_answer_that_is_not_a_map(kind: str, answer: Any):
    """An answer that isn't a config raises the library's error."""
    endpoint = getattr(NodeEndpoint(_client(answer), "pve-01"), kind)(101)

    with pytest.raises(ProxmoxError, match="config"):
        await endpoint.config()


# Proxmox's parser takes the keys in any order and the long form too; a
# hand-edited config is served back as written
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(
            "bridge=vmbr0,virtio=BC:24:11:01:02:03",
            QemuNetwork(key="net0", model="virtio", macaddr=MAC, bridge="vmbr0"),
            id="model_not_first",
        ),
        pytest.param(
            "firewall=1,rtl8139=BC:24:11:01:02:03",
            QemuNetwork(key="net0", model="rtl8139", macaddr=MAC),
            id="other_option_first",
        ),
        pytest.param(
            "model=virtio,macaddr=BC:24:11:01:02:03,bridge=vmbr0",
            QemuNetwork(key="net0", model="virtio", macaddr=MAC, bridge="vmbr0"),
            id="long_form",
        ),
        pytest.param(
            "virtio,bridge=vmbr0,macaddr=BC:24:11:01:02:03",
            QemuNetwork(key="net0", model="virtio", macaddr=MAC, bridge="vmbr0"),
            id="model_without_address_and_macaddr",
        ),
        pytest.param(
            "bridge=vmbr0,virtio",
            QemuNetwork(key="net0", model="virtio", bridge="vmbr0"),
            id="model_without_address",
        ),
        pytest.param(
            "e1000-82545em=BC:24:11:01:02:03",
            QemuNetwork(key="net0", model="e1000-82545em", macaddr=MAC),
            id="model_with_a_dash",
        ),
        pytest.param(
            "bridge=vmbr0,macaddr=BC:24:11:01:02:03",
            QemuNetwork(key="net0", macaddr=MAC, bridge="vmbr0"),
            id="no_model",
        ),
        pytest.param(
            "model=fancy9000,macaddr=BC:24:11:01:02:03",
            QemuNetwork(key="net0", model="fancy9000", macaddr=MAC),
            id="unknown_model_long_form",
        ),
        pytest.param(
            "bridge=vmbr0,fancy9000=BC:24:11",
            QemuNetwork(key="net0", model="fancy9000", bridge="vmbr0"),
            id="unknown_model_unreadable_address",
        ),
        pytest.param(
            "fancy9000,newer_option=5,bridge=vmbr0",
            QemuNetwork(key="net0", model="fancy9000", bridge="vmbr0"),
            id="unknown_model_alone_with_a_newer_option",
        ),
        pytest.param(
            "fancy9000,bridge=vmbr0",
            QemuNetwork(key="net0", model="fancy9000", bridge="vmbr0"),
            id="unknown_model_alone",
        ),
        pytest.param(
            "bridge=vmbr0,fancy9000=BC:24:11:01:02:03,tag=20",
            QemuNetwork(key="net0", model="fancy9000", macaddr=MAC, bridge="vmbr0"),
            id="unknown_model_carrying_the_address",
        ),
        pytest.param(
            "bridge=vmbr0,fancy9000,macaddr=BC:24:11:01:02:03",
            QemuNetwork(key="net0", model="fancy9000", macaddr=MAC, bridge="vmbr0"),
            id="unknown_model_without_address",
        ),
        pytest.param(
            "virtio=BC:24:11:01:02:03,,bridge=vmbr0,",
            QemuNetwork(key="net0", model="virtio", macaddr=MAC, bridge="vmbr0"),
            id="empty_parts",
        ),
    ],
)
def test_vm_nic_spellings(value: str, expected: QemuNetwork):
    """Each spelling Proxmox accepts gives the model and the address."""
    assert QemuConfig.from_api({"net0": value}, 101).networks == [expected]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(
            "hwaddr=BC:24:11:01:02:03,bridge=vmbr0,name=eth0",
            LXCNetwork(key="net0", name="eth0", hwaddr=MAC, bridge="vmbr0"),
            id="any_order",
        ),
        pytest.param(
            "name=eth0,bridge=vmbr0,ip=dhcp",
            LXCNetwork(key="net0", name="eth0", bridge="vmbr0"),
            id="no_address",
        ),
    ],
)
def test_container_interface_spellings(value: str, expected: LXCNetwork):
    """A container's keys are read by name, whatever their order."""
    assert LXCConfig.from_api({"net0": value}, 202).networks == [expected]


@pytest.mark.parametrize(
    ("parse", "raw", "key"),
    [
        pytest.param(
            LXCConfig.from_api,
            {"net0": "name=eth0,hwaddr=BC:24:11:XX:00:01"},
            "202 net0",
            id="lxc",
        ),
        pytest.param(
            QemuConfig.from_api,
            {"net1": "virtio=BC:24:11,bridge=vmbr0"},
            "202 net1",
            id="qemu",
        ),
        pytest.param(
            QemuConfig.from_api,
            {"net1": "fancy9000=BC:24:11,bridge=vmbr0"},
            "202 net1",
            id="qemu_unknown_model",
        ),
    ],
)
def test_unreadable_address_is_logged_once(
    caplog: pytest.LogCaptureFixture, parse: Any, raw: dict[str, str], key: str
):
    """An address that isn't one is left out with one warning, not one per poll."""
    with caplog.at_level(logging.WARNING, logger="aioproxmox.model.pve"):
        for _ in range(2):
            config = parse(raw, 202)

    assert len(config.networks) == 1
    assert not config.macs
    assert [record.getMessage() for record in caplog.records].count(
        f"Skipping unreadable address of guest {key}"
    ) == 1


def test_entry_that_is_not_text_is_logged_per_guest(caplog: pytest.LogCaptureFixture):
    """The warning names the guest, so a second guest with the problem shows too."""
    raw = {"net1": {"hwaddr": "BC:24:11:00:00:04"}}

    with caplog.at_level(logging.WARNING, logger="aioproxmox.model.pve"):
        assert not LXCConfig.from_api(raw, 202).networks
        assert not LXCConfig.from_api(raw, 203).networks

    assert len(caplog.records) == 2
    assert "202 net1" in caplog.text
    assert "203 net1" in caplog.text


def test_keys_that_only_look_like_a_network():
    """Only netN with a number counts."""
    raw = {
        "net": "name=eth0,hwaddr=BC:24:11:00:00:01",
        "netx": "name=eth0,hwaddr=BC:24:11:00:00:02",
        "network0": "name=eth0,hwaddr=BC:24:11:00:00:03",
        7: "name=eth0,hwaddr=BC:24:11:00:00:05",
    }

    assert not LXCConfig.from_api(raw, 202).networks


def test_the_same_address_twice_is_one_mac():
    """Two NICs set to one address give it once; both NICs stay listed."""
    raw = {
        "net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0",
        "net1": "virtio=BC:24:11:00:00:01,bridge=vmbr1",
    }

    config = QemuConfig.from_api(raw, 101)

    assert len(config.networks) == 2
    assert config.macs == ["bc:24:11:00:00:01"]


@pytest.mark.parametrize(
    ("parse", "entry"),
    [
        (QemuConfig.from_api, "virtio={mac},bridge=vmbr0"),
        (LXCConfig.from_api, "name=eth0,hwaddr={mac},bridge=vmbr0"),
    ],
)
def test_macs_leaves_out_addresses_that_name_no_device(parse: Any, entry: str):
    """All-zero, broadcast and multicast addresses are in all_macs only."""
    addresses = [
        "00:00:00:00:00:00",
        "FF:FF:FF:FF:FF:FF",
        "01:00:5E:00:00:FB",
        "33:33:00:00:00:01",
        "BC:24:11:00:00:01",
        # Bit 1 (locally administered) set, bit 0 not: still one device
        "02:00:00:00:00:01",
    ]
    raw = {f"net{index}": entry.format(mac=mac) for index, mac in enumerate(addresses)}

    config = parse(raw, 101)

    assert len(config.networks) == len(addresses)
    assert config.all_macs == [mac.lower() for mac in addresses]
    assert config.macs == ["bc:24:11:00:00:01", "02:00:00:00:00:01"]


def test_networks_are_in_index_order():
    """net10 comes after net2, not between net1 and net2."""
    raw = {
        f"net{index}": f"name=eth{index},hwaddr=BC:24:11:00:00:{index:02x}"
        for index in (10, 2, 1)
    }

    config = LXCConfig.from_api(raw, 202)

    assert [net.key for net in config.networks] == ["net1", "net2", "net10"]


@pytest.mark.parametrize("parse", [QemuConfig.from_api, LXCConfig.from_api])
@pytest.mark.parametrize("raw", [{"name": "isolated"}, None])
def test_config_without_networks(parse: Any, raw: Any):
    """A guest without network devices has none, not an error."""
    config = parse(raw, 101)

    assert not config.networks
    assert not config.macs
    assert not config.all_macs


def test_unknown_nic_model_is_logged_once(caplog: pytest.LogCaptureFixture):
    """A model newer than the library is kept and warned about once."""
    raw = {
        "net0": "fancy9000=BC:24:11:01:02:03",
        "net1": "fancy9000=BC:24:11:01:02:04",
        "net2": "fancy9000,bridge=vmbr0",
    }

    with caplog.at_level(logging.WARNING, logger="aioproxmox.model.pve"):
        config = QemuConfig.from_api(raw, 101)

    assert [net.model for net in config.networks] == ["fancy9000"] * 3
    assert len(caplog.records) == 1
    assert "fancy9000" in caplog.text


@pytest.mark.asyncio
async def test_real_vm_config(
    caplog: pytest.LogCaptureFixture, mock_qemu_config: dict[str, Any]
):
    """A real PVE 9 answer: four NICs, three on VLANs, keys out of order."""
    client = _client(mock_qemu_config)

    with caplog.at_level(logging.WARNING, logger="aioproxmox.model.pve"):
        config = await NodeEndpoint(client, "pvex").qemu(105).config()

    assert not caplog.records

    assert config.networks == [
        QemuNetwork(
            key="net0", model="virtio", macaddr="02:00:00:00:01:00", bridge="vmbr0"
        ),
        QemuNetwork(
            key="net1", model="virtio", macaddr="bc:24:11:00:01:01", bridge="vmbr0"
        ),
        QemuNetwork(
            key="net2", model="virtio", macaddr="bc:24:11:00:01:02", bridge="vmbr0"
        ),
        QemuNetwork(
            key="net3", model="virtio", macaddr="bc:24:11:00:01:03", bridge="vmbr0"
        ),
    ]


@pytest.mark.asyncio
async def test_real_container_config(
    caplog: pytest.LogCaptureFixture, mock_lxc_config: dict[str, Any]
):
    """A real PVE 9 answer for a container with a static address."""
    client = _client(mock_lxc_config)

    with caplog.at_level(logging.WARNING, logger="aioproxmox.model.pve"):
        config = await NodeEndpoint(client, "pvex").lxc(501).config()

    assert not caplog.records

    assert config.networks == [
        LXCNetwork(key="net0", name="eth0", hwaddr="bc:24:11:00:02:00", bridge="vmbr0")
    ]
