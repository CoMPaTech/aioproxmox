"""Test reading one disk's SMART data."""

import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from aioproxmox.endpoints import NodeEndpoint
from aioproxmox.exceptions import ProxmoxError
from aioproxmox.model.pve import NodeDiskSmart, SmartAttribute, SmartFormat


def _client(answer: Any) -> MagicMock:
    client = MagicMock()
    client.request = AsyncMock(return_value=answer)
    return client


@pytest.mark.asyncio
async def test_ata_answer(
    caplog: pytest.LogCaptureFixture, mock_disk_smart_ata: dict[str, Any]
):
    """A SATA SSD's attribute table reads cleanly, and gives its wearout.

    The wearout is what `disks/list` gives for the same disk (100, from
    Wear_Leveling_Count), worked out the way Proxmox does.
    """
    client = _client(mock_disk_smart_ata)

    with caplog.at_level(logging.WARNING):
        smart = await NodeEndpoint(client, "pvex").disk_smart("/dev/sda")

    client.request.assert_called_once_with(
        "GET",
        "nodes/pvex/disks/smart",
        params={"disk": "/dev/sda", "healthonly": False},
        timeout=None,
    )
    assert not caplog.records
    assert smart.devpath == "/dev/sda"
    assert smart.health == "PASSED"
    assert smart.healthy is True
    assert smart.type is SmartFormat.ATA
    assert smart.text is None
    assert smart.wearout == 100
    assert len(smart.attributes) == 30
    assert smart.attributes[0] == SmartAttribute(
        id=1,
        name="Raw_Read_Error_Rate",
        flags="-O--CK",
        normalized=100,
        worst=100,
        threshold=50,
        fail="-",
        raw="0",
    )
    temperature = next(a for a in smart.attributes if a.id == 194)
    assert (temperature.name, temperature.raw) == ("Temperature_Celsius", "40")


@pytest.mark.asyncio
async def test_nvme_answer(mock_disk_smart_nvme: dict[str, Any]):
    """An NVMe disk comes as smartctl's text, with the wearout Proxmox read."""
    smart = await NodeEndpoint(_client(mock_disk_smart_nvme), "pvex").disk_smart(
        "/dev/nvme0n1"
    )

    assert smart.healthy is True
    assert smart.type is SmartFormat.TEXT
    assert smart.attributes == []
    assert smart.wearout == 95
    assert smart.text is not None
    assert "Percentage Used:                    5%" in smart.text


@pytest.mark.asyncio
async def test_health_only(mock_disk_smart_healthonly: dict[str, Any]):
    """`healthonly` sends the parameter and reads the verdict alone."""
    client = _client(mock_disk_smart_healthonly)

    smart = await NodeEndpoint(client, "pvex").disk_smart(
        "/dev/sda", healthonly=True, timeout=30
    )

    client.request.assert_called_once_with(
        "GET",
        "nodes/pvex/disks/smart",
        params={"disk": "/dev/sda", "healthonly": True},
        timeout=30,
    )
    assert smart == NodeDiskSmart(devpath="/dev/sda", health="PASSED")
    assert smart.healthy is True


@pytest.mark.parametrize(
    ("health", "healthy"),
    [("PASSED", True), ("OK", True), ("FAILED!", False), ("UNKNOWN", None)],
)
def test_verdict(health: str, healthy: bool | None):
    """The verdict reads as it does for the disk list; UNKNOWN when smartctl failed."""
    assert NodeDiskSmart.from_api({"health": health}, "/dev/sda").healthy is healthy


@pytest.mark.parametrize(
    ("names", "wearout"),
    [
        # Proxmox's order wins over the table's
        (["Wear_Leveling_Count", "SSD_Life_Left"], 2),
        # A name that only contains one of Proxmox's names still matches
        (["Unknown_Attribute", "Perc_Rated_Life_Remain_Pct"], 2),
        (["Reallocated_Sector_Ct"], None),
    ],
)
def test_ata_wearout_as_proxmox_reads_it(names: list[str], wearout: int | None):
    """The wearout of an ATA disk comes from the first known attribute."""
    rows = [
        {"id": str(index), "name": name, "normalized": index}
        for index, name in enumerate(names, start=1)
    ]

    smart = NodeDiskSmart.from_api(
        {"health": "PASSED", "type": "ata", "attributes": rows}, "/dev/sda"
    )

    assert smart.wearout == wearout


def test_ata_wearout_skips_a_known_attribute_without_value():
    """Proxmox moves on to the next known name when the first has no value."""
    rows = [
        {"id": "202", "name": "Media_Wearout_Indicator"},
        {"id": "231", "name": "SSD_Life_Left", "normalized": 87},
    ]

    smart = NodeDiskSmart.from_api({"type": "ata", "attributes": rows}, "/dev/sda")

    assert smart.wearout == 87


def test_unreadable_rows_and_unknown_format(caplog: pytest.LogCaptureFixture):
    """A row that can't be read is left out and an unknown format logged, once."""
    raw = {
        "health": "PASSED",
        "type": "json",
        "attributes": [{"id": "1"}, "row", {"id": " 9", "name": "Power_On_Hours"}],
        "text": "  ",
    }

    with caplog.at_level(logging.WARNING):
        smart = NodeDiskSmart.from_api(raw, "/dev/sdx")
        NodeDiskSmart.from_api(raw, "/dev/sdx")

    assert smart.type is SmartFormat.UNKNOWN
    assert [(a.id, a.name) for a in smart.attributes] == [(9, "Power_On_Hours")]
    assert smart.text is None
    assert smart.wearout is None
    assert len(caplog.records) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [None, [], "smart"])
async def test_answer_that_is_not_an_object(answer: Any):
    """Anything but an object is raised as a library error."""
    with pytest.raises(ProxmoxError, match="disks/smart"):
        await NodeEndpoint(_client(answer), "pvex").disk_smart("/dev/sda")


def test_attribute_with_only_value():
    """A row with `value` and no `normalized` (as before PVE 7) still reads."""
    smart = NodeDiskSmart.from_api(
        {
            "type": "ata",
            "attributes": [{"id": "231", "name": "SSD_Life_Left", "value": 76}],
        },
        "/dev/sda",
    )

    assert smart.attributes[0].normalized == 76
    assert smart.wearout == 76


@pytest.mark.parametrize("smart_type", ["text", None])
def test_wearout_from_attributes_only_for_ata(smart_type: str | None):
    """Only an ATA answer has its wearout worked out from the attributes."""
    rows = [{"id": "231", "name": "SSD_Life_Left", "normalized": 76}]

    smart = NodeDiskSmart.from_api({"type": smart_type, "attributes": rows}, "/dev/sda")

    assert smart.wearout is None
