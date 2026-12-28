"""Tests for groups used both inside another group and on their own."""

from __future__ import annotations

import asyncio
import itertools
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    setup_test_component_platform,
)

from custom_components.relative_light_group.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component

from .conftest import FakeLight

REMEMBER = {"remember_on_state": True, "restore_individual_brightness": True}
LEVELS = {"l1": 200, "l2": 90, "l3": 150, "l4": 50}
START = [200, "off", 150, 50]

both_modes = pytest.mark.parametrize("nested", ["cascade", "absorb"])


class Home:
    """Four lights (l2 is off) and the groups made of them."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Create the lights."""
        self.hass = hass
        self.lights = [
            FakeLight(name, on=name != "l2", brightness=level)
            for name, level in LEVELS.items()
        ]
        self.entries: dict[str, MockConfigEntry] = {}

    async def setup(self) -> None:
        """Add the lights to Home Assistant."""
        setup_test_component_platform(self.hass, "light", self.lights)
        assert await async_setup_component(
            self.hass, "light", {"light": {"platform": "test"}}
        )
        await self.hass.async_block_till_done()

    async def group(
        self, name: str, *members: str, domain: str = DOMAIN, **options: Any
    ) -> None:
        """Set up a group."""
        entry = MockConfigEntry(
            domain=domain,
            title=name,
            options={
                "name": name,
                "entities": [f"light.{member}" for member in members],
                "all": False,
                "hide_members": False,
                **({"group_type": "light"} if domain == "group" else {}),
                **({"debounce_time": 0} if domain == DOMAIN else {}),
                **options,
            },
        )
        entry.add_to_hass(self.hass)
        assert await self.hass.config_entries.async_setup(entry.entry_id)
        await self.settle()
        self.entries[name] = entry

    async def nested(self, nested: str, **options: Any) -> None:
        """Set up a (l1, l2) and b (l3, l4) inside c."""
        await self.group("a", "l1", "l2", **options)
        await self.group("b", "l3", "l4", **options)
        await self.group("c", "a", "b", nested_groups=nested, **options)

    async def settle(self) -> None:
        """Let events reach every level: each one takes a turn of the loop."""
        for _ in range(4):
            await self.hass.async_block_till_done()

    async def on(self, name: str, **data: Any) -> None:
        """Turn on a light or group."""
        await self.call("light", "turn_on", name, **data)

    async def off(self, name: str) -> None:
        """Turn off a light or group."""
        await self.call("light", "turn_off", name)

    async def call(self, domain: str, service: str, name: str, **data: Any) -> None:
        """Call a service on a light or group."""
        await self.hass.services.async_call(
            domain, service, {"entity_id": f"light.{name}", **data}, blocking=True
        )
        await self.settle()

    async def report_late(self) -> None:
        """Write every light again, as a device does outside any command."""
        for light in self.lights:
            light._context = None
            light._context_set = None
            light.async_write_ha_state()
            await self.settle()

    @property
    def levels(self) -> list[int | str | None]:
        """Return each light's brightness, or "off"."""
        return [light.brightness if light.is_on else "off" for light in self.lights]

    def reported(self, name: str) -> int:
        """Return the brightness a group reports."""
        return self.hass.states.get(f"light.{name}").attributes["brightness"]


@pytest.fixture
async def home(hass: HomeAssistant) -> Home:
    """Return the test home."""
    result = Home(hass)
    await result.setup()
    return result


def assert_ratio(first: Any, second: Any, expected: float) -> None:
    """Check a ratio, allowing for the rounding of brightness steps."""
    assert first / second == pytest.approx(expected, rel=0.08)


# --- A group on its own


async def test_turning_off_twice_keeps_the_memory(home: Home) -> None:
    """The second turn_off finds nothing on and must not erase what was."""
    await home.group("a", "l1", "l2", **REMEMBER)
    await home.off("a")
    await home.off("a")
    await home.on("a")
    assert home.levels[:2] == [200, "off"]


@pytest.mark.parametrize("strategy", ["average", "median", "max", "min"])
@both_modes
async def test_group_ends_up_at_the_requested_level(
    home: Home, nested: str, strategy: str
) -> None:
    """Keeping ratios works with every way of reporting the brightness."""
    await home.nested(nested, remember_brightness=True, brightness_strategy=strategy)
    await home.on("c", brightness=60)
    assert home.reported("c") == pytest.approx(60, abs=2)


async def test_manual_change_after_dimming(home: Home) -> None:
    """A light changed by hand is compared with what the others show now."""
    await home.group("b", "l3", "l4", remember_brightness=True)
    await home.on("b", brightness=50)
    assert home.levels[2:] == [75, 25]
    await home.on("l3", brightness=50)
    await home.on("b", brightness=30)
    assert_ratio(home.levels[2], home.levels[3], 2)


# --- Memory


@both_modes
async def test_each_group_restores_its_own_lights(home: Home, nested: str) -> None:
    """Alternate the outer and the inner groups; none loses its memory."""
    await home.nested(nested, remember_brightness=True, **REMEMBER)
    for _ in range(2):
        await home.off("c")
        await home.on("a")
        assert home.levels == [200, "off", "off", "off"]
        await home.on("b")
        assert home.levels == START
        await home.off("b")
        assert home.levels == [200, "off", "off", "off"]
        await home.on("b")
        await home.off("c")
        await home.on("c")
        assert home.levels == START


@both_modes
async def test_inner_group_already_off(home: Home, nested: str) -> None:
    """Turning everything off keeps the memory of a group that was off."""
    await home.nested(nested, **REMEMBER)
    await home.off("a")
    await home.off("c")
    await home.on("c")
    assert home.levels == ["off", "off", 150, 50]
    await home.off("c")
    await home.on("a")
    assert home.levels[:2] == [200, "off"]


@pytest.mark.parametrize("strategy", ["average", "max"])
@pytest.mark.parametrize("keep_ratios", [False, True])
@pytest.mark.parametrize("mode", ["relative", "absolute"])
@pytest.mark.parametrize("debounce_time", [0, 2000])
@pytest.mark.parametrize("shared", [False, True])
@both_modes
async def test_every_combination_of_lights_on(
    home: Home,
    nested: str,
    shared: bool,
    debounce_time: int,
    mode: str,
    keep_ratios: bool,
    strategy: str,
) -> None:
    """Whatever was on comes back, from the outer group or from an inner one."""
    options = {
        "brightness_mode": mode,
        "remember_brightness": keep_ratios,
        "debounce_time": debounce_time,
        "brightness_strategy": strategy,
        **REMEMBER,
    }
    groups = {"a": ("l1", "l2"), "b": ("l2" if shared else "l3", "l4")}
    for name, members in groups.items():
        await home.group(name, *members, **options)
    await home.group("c", "a", "b", nested_groups=nested, **options)
    lights = sorted(set(itertools.chain(*groups.values())))

    def current() -> dict[str, Any]:
        return {
            name: level
            for name, level in zip(LEVELS, home.levels, strict=True)
            if level != "off" and name in lights
        }

    for size in range(1, len(lights) + 1):
        for on in itertools.combinations(lights, size):
            expected = {name: LEVELS[name] for name in on}

            async def prepare() -> None:
                for name in lights:
                    if name in expected:
                        await home.on(name, brightness=LEVELS[name])
                    else:
                        await home.off(name)
                assert current() == expected

            for name, members in groups.items():
                await prepare()
                await home.off("c")
                assert current() == {}
                if own := {k: v for k, v in expected.items() if k in members}:
                    await home.on(name)
                    assert current() == own
                    await home.off(name)
            await prepare()
            await home.off("c")
            await home.on("c")
            assert current() == expected


# --- Brightness


@pytest.mark.parametrize("limit", [1, 255])
@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("strategy", ["average", "max"])
@both_modes
async def test_ratios_survive_a_limit_set_by_the_outer_group(
    home: Home, nested: str, strategy: str, late: bool, limit: int
) -> None:
    """Neither the outer nor the inner groups lose their ratios at a limit."""
    await home.nested(nested, remember_brightness=True, brightness_strategy=strategy)
    await home.on("c", brightness=limit)
    if late:
        await home.report_late()
    await home.on("c", brightness=100)
    assert home.levels[1] == "off"
    assert_ratio(home.levels[0], home.levels[2], 200 / 150)
    assert_ratio(home.levels[2], home.levels[3], 3)

    await home.on("c", brightness=limit)
    if late:
        await home.report_late()
    await home.on("b", brightness=60)
    assert_ratio(home.levels[2], home.levels[3], 3)


@both_modes
async def test_inner_change_becomes_the_new_proportion(home: Home, nested: str) -> None:
    """Adjusting an inner group on its own is respected by the outer one."""
    await home.nested(nested, remember_brightness=True)
    await home.on("c", brightness=80)
    await home.on("b", brightness=30)
    before = home.levels
    await home.on("c", brightness=40)
    assert_ratio(home.levels[0], home.levels[2], before[0] / before[2])
    assert_ratio(home.levels[2], home.levels[3], 3)


async def test_weight_of_an_inner_group(home: Home) -> None:
    """Cascade counts a group as one light; absorb counts its lights."""
    await home.nested("cascade")
    await home.group("d", "a", "b", nested_groups="absorb")
    assert home.reported("c") == (200 + 100) // 2
    assert home.reported("d") == (200 + 150 + 50) // 3


@pytest.mark.parametrize(
    ("nested", "expected"), [("cascade", [150, 50]), ("absorb", [100, 100])]
)
async def test_absolute_outer_group(home: Home, nested: str, expected: list) -> None:
    """Absorb ignores the relative mode of the inner group; cascade does not."""
    await home.group("b", "l3", "l4")
    await home.group("c", "l1", "b", nested_groups=nested, brightness_mode="absolute")
    await home.on("c", brightness=100)
    assert [home.levels[0], *home.levels[2:]] == [100, *expected]


async def test_shared_light_gets_one_command(home: Home) -> None:
    """A light held by two absorbed groups is commanded once."""
    await home.on("l2", brightness=100)
    await home.group("a", "l1", "l2")
    await home.group("b", "l2", "l4")
    await home.group("c", "a", "b", nested_groups="absorb")
    home.lights[1].turn_on_calls.clear()
    await home.on("c", brightness=60)
    assert len(home.lights[1].turn_on_calls) == 1
    assert_ratio(home.levels[0], home.levels[1], 2)
    assert_ratio(home.levels[1], home.levels[3], 2)


# --- Levels and kinds of groups


@both_modes
async def test_three_levels(home: Home, nested: str) -> None:
    """The rules hold with one more group on top."""
    options = {"remember_brightness": True, **REMEMBER}
    await home.nested("cascade", **options)
    await home.group("d", "c", nested_groups=nested, **options)
    await home.off("d")
    await home.on("d")
    assert home.levels == START

    await home.on("d", brightness=1)
    await home.report_late()
    await home.on("c", brightness=100)
    assert_ratio(home.levels[0], home.levels[2], 200 / 150)
    assert_ratio(home.levels[2], home.levels[3], 3)

    await home.off("d")
    await home.on("a")
    assert home.levels[0] != "off"
    assert home.levels[1:] == ["off", "off", "off"]


async def test_absorb_goes_through_native_groups(home: Home) -> None:
    """The lights of Home Assistant's own groups keep their ratios too."""
    await home.group("b", "l3", "l4", **REMEMBER)
    await home.group("native", "b", "l2", domain="group")
    await home.group("c", "l1", "native", nested_groups="absorb", **REMEMBER)
    await home.on("c", brightness=60)
    assert home.levels[1] == "off"
    assert_ratio(home.levels[2], home.levels[3], 3)

    before = home.levels
    await home.off("c")
    await home.on("b")
    assert home.levels == ["off", "off", *before[2:]]


@pytest.mark.parametrize("domain", [DOMAIN, "group"])
async def test_absorb_follows_changes_in_an_inner_group(
    hass: HomeAssistant, home: Home, domain: str
) -> None:
    """Lights added to or removed from an inner group are picked up."""
    await home.group("b", "l3", domain=domain)
    await home.group("c", "l1", "b", nested_groups="absorb", **REMEMBER)
    assert home.reported("c") == (200 + 150) // 2

    entry = home.entries["b"]
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "entities": ["light.l4"]}
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await home.settle()
    assert home.reported("c") == (200 + 50) // 2

    await home.on("l4", brightness=100)
    assert home.reported("c") == (200 + 100) // 2
    await home.off("c")
    assert home.levels == ["off", "off", 150, "off"]
    await home.on("c")
    assert home.levels == [200, "off", 150, 100]


async def test_absorbed_group_loaded_later(hass: HomeAssistant, home: Home) -> None:
    """At startup an inner group may be set up after the outer one."""
    await home.nested("absorb", remember_brightness=True, **REMEMBER)
    for name in "abc":
        await hass.config_entries.async_unload(home.entries[name].entry_id)
    for name in "cba":
        assert await hass.config_entries.async_setup(home.entries[name].entry_id)
        await home.settle()
    assert home.reported("c") == (200 + 150 + 50) // 3
    await home.off("c")
    await home.on("a")
    assert home.levels == [200, "off", "off", "off"]


# --- Configuration


@both_modes
async def test_entity_id_attribute_lists_the_configured_members(
    hass: HomeAssistant, home: Home, nested: str
) -> None:
    """Templates and cards read this attribute; absorbing does not change it."""
    await home.nested(nested)
    assert hass.states.get("light.c").attributes["entity_id"] == ["light.a", "light.b"]


async def test_existing_shared_lights_do_not_block_editing(
    hass: HomeAssistant, home: Home
) -> None:
    """A cascade group that already shares lights can be edited, not worsened."""
    await home.nested("cascade")
    await home.group("d", "l1", "a")
    entry = home.entries["d"]
    assert "nested_groups" not in entry.options

    async def edit(**changes: Any) -> Any:
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        options = {k: v for k, v in entry.options.items() if k != "name"}
        return await hass.config_entries.options.async_configure(
            flow["flow_id"], {**options, **changes}
        )

    assert (await edit(all=True))["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["nested_groups"] == "cascade"
    result = await edit(entities=["light.l1", "light.a", "light.b"])
    assert result["errors"] == {"base": "shared_light"}

    await home.call(DOMAIN, "set_options", "d", nested_groups="absorb")
    with pytest.raises(ServiceValidationError) as err:
        await home.call(DOMAIN, "set_options", "d", nested_groups="cascade")
    assert err.value.translation_key == "shared_light"


@pytest.mark.parametrize("turns", range(4))
async def test_outdated_event_does_not_undo_a_command(
    hass: HomeAssistant, home: Home, turns: int
) -> None:
    """An inner report from before the command arrives right after it."""
    await home.nested("cascade", debounce_time=2000, **REMEMBER)
    await home.on("c", brightness=150)
    await hass.services.async_call(
        "light", "turn_off", {"entity_id": "light.l1"}, blocking=True
    )
    # The report of l1 goes up one level per turn of the loop.
    for _ in range(turns):
        await asyncio.sleep(0)
    await home.off("c")
    assert home.levels == ["off"] * 4
    assert hass.states.get("light.c").state == "off"
