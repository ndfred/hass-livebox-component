"""Tests for the Livebox Ethernet diagnostics."""

from typing import Any
from unittest.mock import AsyncMock

import homeassistant.helpers.entity_registry as er
import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State

from custom_components.livebox.const import DOMAIN


@pytest.mark.parametrize("AIOSysbus", ["7.1"], indirect=True)
async def test_port_counters_are_opt_in(
    hass: HomeAssistant, config_entry: ConfigEntry, AIOSysbus: AsyncMock
) -> None:
    """Disabled Ethernet counters cause no extra per-port requests."""
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await config_entry.runtime_data.async_refresh()
    registry = er.async_get(hass)
    uid = config_entry.runtime_data.unique_id
    for key in ("speed", "TxDropped", "RxErrors"):
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{uid}_port_ETH3_{key}"
        )
        assert entity_id
        entry = registry.async_get(entity_id)
        assert entry and entry.disabled
    assert all(
        call.args[0] == "veip0"
        for call in AIOSysbus.nemo.async_get_net_dev_stats.await_args_list
    )


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize(
    ("AIOSysbus", "port", "down"),
    [("5", "eth0", "eth1"), ("7.1", "ETH3", "ETH4")],
    indirect=["AIOSysbus"],
)
async def test_ethernet_link_and_counters(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    AIOSysbus: AsyncMock,
    port: str,
    down: str,
) -> None:
    """Separate errors and discards, tolerate missing data and follow a link down."""
    stats = AIOSysbus.nemo.async_get_net_dev_stats
    original = stats.side_effect
    status = {
        "TxPackets": 331830906,
        "TxDropped": 4516992,
        "TxErrors": 0,
        "RxErrors": -1,
    }

    def reply(name: str) -> dict[str, Any]:
        if name == port:
            return {"status": status}
        return original(name)

    stats.side_effect = reply
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data
    stats.reset_mock()
    await coordinator.async_refresh()

    def sensor(key: str) -> State:
        uid = f"{coordinator.unique_id}_port_{key}"
        entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, uid)
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state
        return state

    calls = [call.args[0] for call in stats.await_args_list]
    assert calls.count(port) == 1
    assert down not in calls
    assert float(sensor(port + "_speed").state) == 1000
    assert sensor(port + "_speed").attributes["port_state"] == "forwarding"
    assert float(sensor(down + "_speed").state) == 0
    assert sensor(port + "_TxDropped").state == "4516992"
    assert sensor(port + "_TxErrors").state == "0"
    assert sensor(port + "_RxErrors").state == STATE_UNKNOWN
    assert sensor(port + "_RxPackets").state == STATE_UNKNOWN
    assert sensor(down + "_TxPackets").state == STATE_UNKNOWN

    def failed(name: str) -> dict[str, Any]:
        if name == port:
            raise TimeoutError
        return original(name)

    stats.side_effect = failed
    await coordinator.async_refresh()
    assert sensor(port + "_TxPackets").state == STATE_UNKNOWN
    assert float(sensor(port + "_speed").state) == 1000
    for device in AIOSysbus.__devices["status"]:
        if device.get("Name") == port:
            device.update(CurrentBitRate=0, PortState="disabled")
    stats.reset_mock()
    await coordinator.async_refresh()
    assert float(sensor(port + "_speed").state) == 0
    assert all(call.args[0] != port for call in stats.await_args_list)
