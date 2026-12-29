"""Tests for who can use the services that change a group's configuration."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockUser

from custom_components.relative_light_group.const import DOMAIN
from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.setup import async_setup_component

from .conftest import GROUP, FakeLight, SetupGroup

SERVICE_CALLS = [
    ("set_options", {"all": True}),
    ("add_lights", {"entities": ["light.other"]}),
    ("remove_lights", {"entities": ["light.a"]}),
    ("set_lights", {"entities": ["light.b"]}),
]


@pytest.fixture
async def regular_user(hass: HomeAssistant, local_auth: Any) -> MockUser:
    """Return a user that can control every entity but is not an admin."""
    group = await hass.auth.async_get_group(GROUP_ID_USER)
    return MockUser(groups=[group]).add_to_hass(hass)


@pytest.mark.parametrize(("name", "data"), SERVICE_CALLS)
async def test_only_admins_can_call_services(
    hass: HomeAssistant,
    lights: list[FakeLight],
    setup_group: SetupGroup,
    regular_user: MockUser,
    hass_admin_user: MockUser,
    name: str,
    data: dict[str, Any],
) -> None:
    """A regular user is refused and changes nothing; an admin is allowed."""
    hass.states.async_set("light.other", "off")
    entry = await setup_group(lights)
    before = dict(entry.options)
    data = {"entity_id": GROUP, **data}

    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN, name, data, blocking=True, context=Context(user_id=regular_user.id)
        )
    assert dict(entry.options) == before

    await hass.services.async_call(
        DOMAIN, name, data, blocking=True, context=Context(user_id=hass_admin_user.id)
    )
    assert dict(entry.options) != before


async def test_automation_triggered_by_regular_user(
    hass: HomeAssistant,
    lights: list[FakeLight],
    setup_group: SetupGroup,
    regular_user: MockUser,
) -> None:
    """An automation can use the services, whoever caused its trigger."""
    entry = await setup_group(lights)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "triggers": [{"trigger": "event", "event_type": "button"}],
                "actions": [
                    {
                        "action": f"{DOMAIN}.set_options",
                        "target": {"entity_id": GROUP},
                        "data": {"all": True},
                    }
                ],
            }
        },
    )
    await hass.async_block_till_done()

    hass.bus.async_fire("button", context=Context(user_id=regular_user.id))
    await hass.async_block_till_done()

    assert entry.options["all"] is True
