"""Tests for groups that contain other groups."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.relative_light_group.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from .conftest import GROUP, FakeLight, SetupGroup

OUTER = "light.outer"


async def _add_group(
    hass: HomeAssistant, name: str, members: list[str], domain: str = DOMAIN
) -> MockConfigEntry:
    """Set up one more group next to the one of the fixture."""
    options: dict[str, Any] = {
        "name": name,
        "entities": members,
        "all": False,
        "hide_members": False,
    }
    if domain == DOMAIN:
        options["debounce_time"] = 0
    else:
        options["group_type"] = "light"
    entry = MockConfigEntry(domain=domain, title=name, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _set_lights(hass: HomeAssistant, group: str, members: list[str]) -> None:
    """Replace the members of a group."""
    await hass.services.async_call(
        DOMAIN, "set_lights", {"entity_id": group, "entities": members}, blocking=True
    )
    await hass.async_block_till_done()


async def test_config_flow_accepts_a_relative_group_as_member(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """A group made of another relative group can be created from the UI."""
    await setup_group(lights)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "outer", "entities": [GROUP]}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.states.get(OUTER).state == "on"


async def test_commands_reach_the_lights_of_the_inner_group(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """Brightness keeps the ratios of the inner group; off and on reach every light."""
    await setup_group(lights)
    await _add_group(hass, "outer", [GROUP])

    async def call(service: str, **data: Any) -> None:
        await hass.services.async_call(
            "light", service, {"entity_id": OUTER, **data}, blocking=True
        )
        await hass.async_block_till_done()

    await call("turn_on", brightness=50)
    assert [light.brightness for light in lights[:2]] == [25, 75]
    assert not lights[2].is_on
    assert hass.states.get(OUTER).attributes["brightness"] == 50

    await call("turn_off")
    assert not any(light.is_on for light in lights)
    assert hass.states.get(OUTER).state == "off"

    await call("turn_on")
    assert all(light.is_on for light in lights)


@pytest.mark.parametrize("middle", [DOMAIN, "group"])
async def test_circular_references_are_rejected(
    hass: HomeAssistant,
    lights: list[FakeLight],
    setup_group: SetupGroup,
    middle: str,
) -> None:
    """A group cannot contain a group that leads back to it."""
    entry = await setup_group(lights)
    await _add_group(hass, "middle", [GROUP], middle)
    await _add_group(hass, "outer", ["light.middle"])
    before = list(entry.options["entities"])

    for member in ("light.middle", OUTER):
        with pytest.raises(ServiceValidationError) as err:
            await _set_lights(hass, GROUP, [*before, member])
        assert err.value.translation_key == "circular_reference"

        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"], {"entities": [*before, member]}
        )
        assert flow["errors"] == {"base": "circular_reference"}

    assert entry.options["entities"] == before


async def test_two_groups_may_share_an_inner_group(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """Sharing members is not a circle, and is fine when they are absorbed."""
    await setup_group(lights)
    await _add_group(hass, "middle", [GROUP])
    outer = await _add_group(hass, "outer", ["light.a"])

    with pytest.raises(ServiceValidationError) as err:
        await _set_lights(hass, OUTER, ["light.middle", GROUP])
    assert err.value.translation_key == "shared_light"

    await hass.services.async_call(
        DOMAIN,
        "set_options",
        {"entity_id": OUTER, "nested_groups": "absorb"},
        blocking=True,
    )
    await _set_lights(hass, OUTER, ["light.middle", GROUP])

    assert outer.options["entities"] == ["light.middle", GROUP]
