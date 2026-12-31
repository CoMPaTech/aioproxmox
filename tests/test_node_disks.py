"""Test reading a node's disks."""

import logging
import math
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from aioproxmox.endpoints import NodeEndpoint
from aioproxmox.exceptions import ProxmoxError
from aioproxmox.model.pve import DiskType, NodeDisk, NodeDisks


def _client(answer: Any) -> MagicMock:
    client = MagicMock()
    client.request = AsyncMock(return_value=answer)
    return client


@pytest.mark.asyncio
async def test_real_answer(
    caplog: pytest.LogCaptureFixture, mock_node_disks: list[dict]
):
    """PVE 9's answer for an NVMe, two SATA SSDs and a hard disk reads cleanly."""
    client = _client(mock_node_disks)

    with caplog.at_level(logging.WARNING):
        result = await NodeEndpoint(client, "pvex").disks()

    client.request.assert_called_once_with(
        "GET", "nodes/pvex/disks/list", params={"skipsmart": False}, timeout=None
    )
    assert not caplog.records
    nvme, ssd, hdd, ssd2 = result.disks
    assert nvme == NodeDisk(
        devpath="/dev/nvme0n1",
        type=DiskType.NVME,
        size=2048408248320,
        health="PASSED",
        wearout=95,
        model="Lexar SSD NM790 2TB",
        serial="NVME00000000000001",
        vendor="unknown",
        wwn="eui.00000000000000000000000000000001",
        by_id_link="/dev/disk/by-id/nvme-Lexar_SSD_NM790_2TB_NVME00000000000001_1",
        transport="nvme",
        used="BIOS boot",
        rpm=0,
        gpt=True,
    )
    assert (ssd.type, ssd.wearout, ssd.rpm, ssd.vendor) == (DiskType.SSD, 100, 0, "ATA")
    # A hard disk has no wearout, and its rpm comes as a string
    assert (hdd.type, hdd.wearout, hdd.rpm) == (DiskType.HDD, None, 5400)
    # A bool, not the 0/1 Proxmox sends
    assert hdd.gpt is False
    assert nvme.gpt is True
    assert hdd.used == "LVM"
    assert all(disk.healthy is True for disk in result.disks)
    # Two SSDs of one model share WWN and by-id link; the serial tells them apart
    assert (ssd.wwn, ssd.by_id_link) == (ssd2.wwn, ssd2.by_id_link)
    assert ssd.serial != ssd2.serial


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [None, {"devpath": "/dev/sda"}, "disks"])
async def test_answer_that_is_not_a_list(answer: Any):
    """An answer that isn't a list raises, as the other reads do."""
    with pytest.raises(ProxmoxError):
        await NodeEndpoint(_client(answer), "pvex").disks()


@pytest.mark.parametrize(
    ("value", "wearout", "rpm"),
    [
        (95, 95, 95),
        ("95", 95, 95),
        (" 5400 ", 5400, 5400),
        (0, 0, 0),
        ("N/A", None, None),
        # isdigit() is true for it, but int() can't read it
        ("²", None, None),
        ("", None, None),
        (None, None, None),
        (True, None, None),
        # NVMe/SAS wearout is 100 - Percentage Used, read with decimals
        (97.5, 97.5, None),
        # Past its rated life; for rpm, -1 is Proxmox's "speed unknown"
        (-1, -1, None),
        ("-1", None, None),
        # Python's JSON reader accepts these; they are no reading
        (math.nan, None, None),
        (math.inf, None, None),
        (-math.inf, None, None),
    ],
)
def test_numbers_as_proxmox_sends_them(
    value: Any, wearout: float | None, rpm: int | None
):
    """Wearout and rpm come as a number, a string or N/A."""
    disk = NodeDisk.from_api({"devpath": "/dev/sda", "wearout": value, "rpm": value})

    assert disk.wearout == wearout
    assert disk.rpm == rpm


@pytest.mark.parametrize(
    ("health", "healthy"),
    [
        ("PASSED", True),
        ("OK", True),
        ("FAILED!", False),
        ("FIRMWARE IMPENDING FAILURE TOO MANY BLOCK REASSIGNS", False),
        ("UNKNOWN", None),
        ("SMART Disabled", None),
        (None, None),
        ("", None),
    ],
)
def test_healthy_reads_the_smart_verdict(health: str | None, healthy: bool | None):
    """PASSED or OK is healthy, no verdict is None, anything else is not."""
    disk = NodeDisk.from_api({"devpath": "/dev/sda", "health": health})

    assert disk.healthy is healthy


@pytest.mark.asyncio
async def test_timeout_is_passed_on():
    """A slow SMART read can get its own timeout, for this call only."""
    client = _client([])

    await NodeEndpoint(client, "pvex").disks(timeout=30)

    client.request.assert_called_once_with(
        "GET", "nodes/pvex/disks/list", params={"skipsmart": False}, timeout=30
    )


def test_minimal_entry_gets_defaults():
    """Only devpath is needed; every other field has a default."""
    disk = NodeDisk.from_api({"devpath": "/dev/sdz"})

    assert disk == NodeDisk(devpath="/dev/sdz")
    assert disk.type is DiskType.UNKNOWN
    assert disk.gpt is False


def test_text_is_trimmed_and_empty_is_none():
    """Space-padded text is trimmed; empty or non-text becomes None."""
    disk = NodeDisk.from_api(
        {"devpath": "/dev/sda", "vendor": "ATA     ", "model": "  ", "serial": 1234}
    )

    assert disk.vendor == "ATA"
    assert disk.model is None
    assert disk.serial is None


def test_unknown_type_is_logged_once(caplog: pytest.LogCaptureFixture):
    """A disk type newer than the library becomes UNKNOWN, warned about once."""
    raw = [
        {"devpath": "/dev/sda", "type": "cxl"},
        {"devpath": "/dev/sdb", "type": "cxl"},
    ]

    with caplog.at_level(logging.WARNING):
        result = NodeDisks.from_api(raw, "pvex")

    assert [disk.type for disk in result.disks] == [DiskType.UNKNOWN] * 2
    assert len(caplog.records) == 1
    assert "cxl" in caplog.text


def test_unreadable_entries_are_left_out_and_logged_once(
    caplog: pytest.LogCaptureFixture,
):
    """One bad entry doesn't cost the others; each is logged once, not per poll."""
    raw = [
        "not a disk",
        {"type": "ssd"},
        {"devpath": "/dev/sdb", "size": 1},
    ]

    with caplog.at_level(logging.WARNING):
        first = NodeDisks.from_api(raw, "pvex")
        second = NodeDisks.from_api(raw, "pvex")

    assert [disk.devpath for disk in first.disks] == ["/dev/sdb"]
    assert first == second
    assert len(caplog.records) == 2
    assert "not an object" in caplog.records[0].getMessage()
    assert "Failed to parse disk" in caplog.records[1].getMessage()


@pytest.mark.asyncio
async def test_skipsmart(
    caplog: pytest.LogCaptureFixture, mock_node_disks_skipsmart: list[dict]
):
    """Without SMART, the type is still known, health and wearout aren't.

    The answer is PVE 9's for `skipsmart=1`: every disk says UNKNOWN and
    `N/A`, the hard disk too, so nothing tells the disks apart but `type`.
    """
    client = _client(mock_node_disks_skipsmart)

    with caplog.at_level(logging.WARNING):
        result = await NodeEndpoint(client, "pvex").disks(skipsmart=True)

    client.request.assert_called_once_with(
        "GET", "nodes/pvex/disks/list", params={"skipsmart": True}, timeout=None
    )
    assert not caplog.records
    assert [(disk.devpath, disk.type) for disk in result.disks] == [
        ("/dev/nvme0n1", DiskType.NVME),
        ("/dev/sda", DiskType.SSD),
        ("/dev/sdb", DiskType.HDD),
        ("/dev/sdc", DiskType.SSD),
    ]
    assert all(disk.healthy is None for disk in result.disks)
    assert all(disk.wearout is None for disk in result.disks)
    assert [disk.rpm for disk in result.disks] == [0, 0, 5400, 0]
