"""Tests for the relative and absolute brightness modes."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol

from custom_components.relative_light_group.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import GROUP, FakeLight, SetupGroup


async def _call(hass: HomeAssistant, service: str, **data: Any) -> None:
    """Call a light service on the group."""
    await hass.services.async_call(
        "light", service, {"entity_id": GROUP, **data}, blocking=True
    )
    await hass.async_block_till_done()


def _levels(lights: list[FakeLight]) -> list[int | str | None]:
    """Return each light's brightness, or "off"."""
    return [light.brightness if light.is_on else "off" for light in lights]


@pytest.mark.parametrize("debounce_time", [0, 2000])
@pytest.mark.parametrize("remember_brightness", [False, True])
async def test_absolute_sets_on_lights_to_same_brightness(
    hass: HomeAssistant,
    lights: list[FakeLight],
    setup_group: SetupGroup,
    remember_brightness: bool,
    debounce_time: int,
) -> None:
    """Every on light gets the group brightness; off lights are never called."""
    await setup_group(
        lights,
        brightness_mode="absolute",
        remember_brightness=remember_brightness,
        debounce_time=debounce_time,
    )

    await _call(
        hass, "turn_on", brightness=200, color_temp_kelvin=4000, transition=1
    )

    assert _levels(lights) == [200, 200, "off"]
    assert [light.color_temp_kelvin for light in lights[:2]] == [4000, 4000]
    assert lights[2].turn_on_calls == []


async def test_absolute_applies_brightness_the_group_already_reports(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """Asking for the current average still evens out the lights."""
    await setup_group(lights, brightness_mode="absolute")
    assert hass.states.get(GROUP).attributes["brightness"] == 100

    await _call(hass, "turn_on", brightness=100)

    assert _levels(lights) == [100, 100, "off"]


async def test_absolute_color_change_keeps_brightness(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """A change without brightness leaves the levels alone."""
    await setup_group(lights, brightness_mode="absolute")

    await _call(hass, "turn_on", color_temp_kelvin=5000)

    assert _levels(lights) == [50, 150, "off"]
    assert lights[0].color_temp_kelvin == 5000


async def test_absolute_with_on_off_member(
    hass: HomeAssistant, setup_group: SetupGroup
) -> None:
    """A member that cannot be dimmed stays on."""
    lights = [
        FakeLight("a", on=True, brightness=50),
        FakeLight("b", on=True, brightness=None, dimmable=False),
    ]
    await setup_group(lights, brightness_mode="absolute")

    await _call(hass, "turn_on", brightness=90)

    assert _levels(lights) == [90, None]


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({"brightness_mode": "absolute"}, [120, 120, 120]),
        (
            {"brightness_mode": "absolute", "remember_on_state": True},
            [120, 120, "off"],
        ),
    ],
)
async def test_absolute_from_zero(
    hass: HomeAssistant,
    lights: list[FakeLight],
    setup_group: SetupGroup,
    options: dict[str, Any],
    expected: list[int | str],
) -> None:
    """Coming back from 0% turns on all members, or only the remembered ones."""
    await setup_group(lights, **options)

    await _call(hass, "turn_on", brightness=0)
    assert hass.states.is_state(GROUP, "off")

    await _call(hass, "turn_on", brightness=120)
    assert _levels(lights) == expected


async def test_absolute_restores_individual_brightness(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """Turning on without a brightness brings back each light's own level."""
    await setup_group(
        lights,
        brightness_mode="absolute",
        remember_on_state=True,
        restore_individual_brightness=True,
    )

    await _call(hass, "turn_off")
    await _call(hass, "turn_on")

    assert _levels(lights) == [50, 150, "off"]


async def test_absolute_when_all_members_must_be_on(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """The group counts as off with a member off, so it turns every member on."""
    await setup_group(lights, brightness_mode="absolute", all=True)
    assert hass.states.is_state(GROUP, "off")

    await _call(hass, "turn_on", brightness=120)

    assert _levels(lights) == [120, 120, 120]


@pytest.mark.parametrize("options", [{}, {"brightness_mode": "relative"}])
@pytest.mark.parametrize(
    ("remember_brightness", "after_maximum"),
    [(False, [50, 50, "off"]), (True, [25, 75, "off"])],
)
async def test_relative_is_default_and_keeps_ratios(
    hass: HomeAssistant,
    lights: list[FakeLight],
    setup_group: SetupGroup,
    options: dict[str, Any],
    remember_brightness: bool,
    after_maximum: list[int | str],
) -> None:
    """Relative mode scales the lights; ratios survive 100% only if asked to."""
    await setup_group(lights, remember_brightness=remember_brightness, **options)

    await _call(hass, "turn_on", brightness=50)
    assert _levels(lights) == [25, 75, "off"]

    await _call(hass, "turn_on", brightness=255)
    assert _levels(lights) == [255, 255, "off"]

    await _call(hass, "turn_on", brightness=50)
    assert _levels(lights) == after_maximum


@pytest.mark.parametrize("remember_brightness", [False, True])
async def test_relative_from_zero_keeps_ratios(
    hass: HomeAssistant,
    lights: list[FakeLight],
    setup_group: SetupGroup,
    remember_brightness: bool,
) -> None:
    """Coming back from 0% scales each light from its last level."""
    await setup_group(
        lights, remember_on_state=True, remember_brightness=remember_brightness
    )

    await _call(hass, "turn_on", brightness=0)
    await _call(hass, "turn_on", brightness=50)

    assert _levels(lights) == [25, 75, "off"]


async def test_set_options_changes_mode(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """The service switches the mode and rejects unknown ones."""
    entry = await setup_group(lights, member_diagnostics=True)
    assert hass.states.get(GROUP).attributes["brightness_mode"] == "relative"

    await hass.services.async_call(
        DOMAIN,
        "set_options",
        {"entity_id": GROUP, "brightness_mode": "absolute"},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert entry.options["brightness_mode"] == "absolute"
    assert hass.states.get(GROUP).attributes["brightness_mode"] == "absolute"

    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            "set_options",
            {"entity_id": GROUP, "brightness_mode": "other"},
            blocking=True,
        )


async def test_config_flow_stores_mode(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """A group can be created in absolute mode from the UI."""
    await setup_group(lights)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "name": "other",
            "entities": [lights[0].entity_id],
            "brightness_mode": "absolute",
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["brightness_mode"] == "absolute"


async def test_options_flow_defaults_existing_group_to_relative(
    hass: HomeAssistant, lights: list[FakeLight], setup_group: SetupGroup
) -> None:
    """A group created before the option existed is saved as relative."""
    entry = await setup_group(lights)
    assert "brightness_mode" not in entry.options

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {key: value for key, value in entry.options.items() if key != "name"},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["brightness_mode"] == "relative"
