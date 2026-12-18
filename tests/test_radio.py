"""Tests for the Livebox radio diagnostics."""

from typing import Any
from unittest.mock import AsyncMock

import homeassistant.helpers.entity_registry as er
import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State

from custom_components.livebox.const import DOMAIN


@pytest.mark.parametrize("AIOSysbus", ["7.1"], indirect=True)
async def test_radios_disabled_by_default(
    hass: HomeAssistant, config_entry: ConfigEntry, AIOSysbus: AsyncMock
) -> None:
    """Discover radios once when users leave the entities disabled."""
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data
    registry = er.async_get(hass)
    uid = f"{coordinator.unique_id}_rf_rad2g0_Channel"
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, uid)
    assert entity_id
    entry = registry.async_get(entity_id)
    assert entry and entry.disabled
    await coordinator.async_refresh()
    assert (
        sum(
            call.args == ("lan", {"mibs": "wlanradio"})
            for call in AIOSysbus.nemo.async_get_MIBs.await_args_list
        )
        == 1
    )


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
@pytest.mark.parametrize("AIOSysbus", ["5", "7", "7.1", "7.2"], indirect=True)
async def test_radio_sensors(
    hass: HomeAssistant, config_entry: ConfigEntry, AIOSysbus: AsyncMock
) -> None:
    """Read the physical radios, ignore DFS placeholders and handle missing samples."""
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data
    radios = AIOSysbus.api_raw["NeMo.async_get_MIBs::lan"]["status"]["wlanradio"]
    low, high = list(radios)[:2]

    def sensor(key: str) -> State:
        uid = f"{coordinator.unique_id}_rf_{key}"
        entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, uid)
        assert entity_id
        state = hass.states.get(entity_id)
        assert state
        return state

    assert sensor(low + "_Channel").state == str(radios[low]["Channel"])
    assert float(sensor(low + "_width").state) == 20
    assert sensor(high + "_Channel").state == "100"
    assert float(sensor(high + "_width").state) == (80 if high == "wifi0_quan" else 160)
    assert sensor(high + "_Noise").state == str(radios[high]["Noise"])
    assert sensor(high + "_ChannelLoad").state == str(radios[high]["ChannelLoad"])
    assert sensor(high + "_Interference").state == str(radios[high]["Interference"])
    assert not er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{coordinator.unique_id}_rf_{low}_dfs_count"
    )
    if "rad6g0" in radios:
        assert sensor("rad6g0_Channel").state == "5"
        assert sensor(high + "_dfs_count").state == "1"
        assert sensor(high + "_dfs_time").state == "2024-12-07T12:32:42+00:00"
    else:
        assert sensor(high + "_dfs_count").state == "0"
        assert sensor(high + "_dfs_time").state == STATE_UNKNOWN

    mibs = AIOSysbus.nemo.async_get_MIBs
    original = mibs.side_effect
    response: dict[str, Any] = {}

    def reply(name: str, params: dict[str, Any]) -> dict[str, Any]:
        if name == "lan" and params == {"mibs": "wlanradio"}:
            if not response:
                raise TimeoutError
            return response
        return original(name, params)

    mibs.side_effect = reply
    await coordinator.async_refresh()
    assert sensor(high + "_Noise").state == STATE_UNKNOWN
    response["status"] = {
        high: {
            "OperatingFrequencyBand": "5GHz",
            "Channel": 36,
            "Noise": 0,
            "ChannelLoad": 0,
            "Interference": -1,
            "CurrentOperatingChannelBandwidth": "Auto",
            "DFSChannelChangeEventTimestamp": "invalid",
        }
    }
    await coordinator.async_refresh()
    assert sensor(high + "_Channel").state == "36"
    assert sensor(high + "_ChannelLoad").state == "0"
    for key in ("Noise", "width", "Interference", "dfs_time"):
        assert sensor(high + "_" + key).state == STATE_UNKNOWN
