"""Test reading a node's statistics from rrddata."""

import itertools
import logging
import math
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from aioproxmox.endpoints import NodeEndpoint
from aioproxmox.exceptions import ProxmoxError
from aioproxmox.model.pve import NodeRRDData, NodeRRDRow, RRDConsolidation, RRDTimeframe


def _client(answer: Any) -> MagicMock:
    client = MagicMock()
    client.request = AsyncMock(return_value=answer)
    return client


@pytest.mark.asyncio
async def test_real_answer(
    caplog: pytest.LogCaptureFixture, mock_node_rrddata_hour: list[dict]
):
    """PVE 9's hour: 60 rows a minute apart, one without network values."""
    client = _client(mock_node_rrddata_hour)

    with caplog.at_level(logging.WARNING):
        result = await NodeEndpoint(client, "pvex").rrddata()

    client.request.assert_called_once_with(
        "GET", "nodes/pvex/rrddata", params={"timeframe": "hour"}
    )
    assert not caplog.records
    assert len(result.rows) == 60
    times = [row.time for row in result.rows]
    assert times == sorted(times)
    assert {b - a for a, b in itertools.pairwise(times)} == {60}
    # The minute the node started has no network values, which isn't zero
    started = next(row for row in result.rows if row.time == 1798482960)
    assert started.netin is None
    assert started.netout is None
    assert started.cpu is not None
    assert sum(row.netin is None for row in result.rows) == 1
    latest = result.latest
    assert latest is not None
    assert latest.time == 1798484400
    assert latest.netin == pytest.approx(3725059.95)
    assert latest.netout == pytest.approx(279821.5)
    assert latest.swaptotal == 8589930496.0
    assert latest.maxcpu == 16.0


@pytest.mark.asyncio
async def test_timeframe_and_consolidation_are_sent():
    """Timeframe and cf go to Proxmox as it spells them."""
    client = _client([])

    result = await NodeEndpoint(client, "pvex").rrddata(
        RRDTimeframe.DAY, RRDConsolidation.MAX
    )

    client.request.assert_called_once_with(
        "GET", "nodes/pvex/rrddata", params={"timeframe": "day", "cf": "MAX"}
    )
    assert not result.rows
    assert result.latest is None


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [None, {"time": 1}, "rows"])
async def test_answer_that_is_not_a_list(answer: Any):
    """An answer that isn't a list raises, as the other reads do."""
    with pytest.raises(ProxmoxError):
        await NodeEndpoint(_client(answer), "pvex").rrddata()


def test_values_are_floats_whether_int_or_float():
    """A field is an int in one row and a float in the next; both read the same."""
    row = NodeRRDRow.from_api(
        {"time": 60, "pressurecpusome": 0, "cpu": 0.5, "netin": "12", "iowait": True}
    )

    assert row.pressurecpusome == 0.0
    assert isinstance(row.pressurecpusome, float)
    assert row.cpu == 0.5
    # Not a number: not guessed at
    assert row.netin is None
    assert row.iowait is None
    assert row.memused is None


def test_rows_are_sorted_and_unreadable_ones_logged_once(
    caplog: pytest.LogCaptureFixture,
):
    """Rows come oldest first; a bad row is left out and logged once, not per poll."""
    raw = [
        {"time": 180, "cpu": 0.3},
        "not a row",
        {"cpu": 0.9},
        {"time": "120", "cpu": 0.2},
        {"time": 60, "cpu": 0.1},
    ]

    with caplog.at_level(logging.WARNING):
        first = NodeRRDData.from_api(raw, "pvex")
        second = NodeRRDData.from_api(raw, "pvex")

    assert [row.time for row in first.rows] == [60, 180]
    assert first == second
    assert first.latest == NodeRRDRow(time=180, cpu=0.3)
    assert len(caplog.records) == 2
    assert "not an object" in caplog.records[0].getMessage()
    assert "without a time" in caplog.records[1].getMessage()


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_values_are_none(value: float):
    """NaN and infinity, which Python's JSON reader accepts, read as missing."""
    row = NodeRRDRow.from_api({"time": 60, "netin": value, "netout": 0})

    assert row.netin is None
    # A real zero stays a zero
    assert row.netout == 0.0
