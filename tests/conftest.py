"""Fixtures and helpers for the Relative Light Group tests."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    setup_test_component_platform,
)

# Imported before Home Assistant puts its own test config folder on the path, so
# that the loader finds this repository's custom_components.
import custom_components  # noqa: F401
from custom_components.relative_light_group.const import DOMAIN
from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

GROUP = "light.group"

type SetupGroup = Callable[..., Awaitable[MockConfigEntry]]


class FakeLight(LightEntity):
    """In-memory light that records the turn_on calls it receives."""

    _attr_should_poll = False

    def __init__(
        self, name: str, *, on: bool, brightness: int | None, dimmable: bool = True
    ) -> None:
        """Initialize the light."""
        mode = ColorMode.COLOR_TEMP if dimmable else ColorMode.ONOFF
        self._attr_name = name
        self._attr_unique_id = name
        self._attr_is_on = on
        self._attr_brightness = brightness
        self._attr_color_mode = mode
        self._attr_supported_color_modes = {mode}
        self._attr_color_temp_kelvin = 3000 if dimmable else None
        self.turn_on_calls: list[dict[str, Any]] = []

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on, applying the requested brightness and color temperature."""
        self.turn_on_calls.append(kwargs)
        self._attr_is_on = True
        self._attr_brightness = kwargs.get("brightness", self._attr_brightness)
        self._attr_color_temp_kelvin = kwargs.get(
            "color_temp_kelvin", self._attr_color_temp_kelvin
        )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
        self._attr_is_on = False
        self.async_write_ha_state()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load this integration in every test."""


@pytest.fixture
def lights() -> list[FakeLight]:
    """Return two lights on, averaging 100, and one off."""
    return [
        FakeLight("a", on=True, brightness=50),
        FakeLight("b", on=True, brightness=150),
        FakeLight("c", on=False, brightness=80),
    ]


@pytest.fixture
def setup_group(hass: HomeAssistant) -> SetupGroup:
    """Return a function that sets up a group made of the given lights."""

    async def _setup(members: list[FakeLight], **options: Any) -> MockConfigEntry:
        setup_test_component_platform(hass, "light", members)
        assert await async_setup_component(
            hass, "light", {"light": {"platform": "test"}}
        )
        await hass.async_block_till_done()

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="group",
            options={
                "name": "group",
                "entities": [member.entity_id for member in members],
                "all": False,
                "hide_members": False,
                "debounce_time": 0,
                **options,
            },
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _setup
