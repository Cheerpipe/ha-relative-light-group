"""Brightness calculation helpers for Relative Light Group."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from statistics import median

from homeassistant.core import State

from .const import (
    BRIGHTNESS_STRATEGY_AVERAGE,
    BRIGHTNESS_STRATEGY_MAX,
    BRIGHTNESS_STRATEGY_MEDIAN,
    BRIGHTNESS_STRATEGY_MIN,
    DEFAULT_BRIGHTNESS_STRATEGY,
)
from .util import coerce_in

BRIGHTNESS_MAX = 255
BRIGHTNESS_MIN = 1


def brightness_values(states: list[State], attribute: str) -> list[int]:
    """Return normalized brightness values found in the given states."""
    values: list[int] = []
    for state in states:
        value = state.attributes.get(attribute)
        if value is None:
            continue
        values.append(coerce_in(int(value), BRIGHTNESS_MIN, BRIGHTNESS_MAX))
    return values


def representative_brightness(
    states: list[State],
    attribute: str,
    strategy: str = DEFAULT_BRIGHTNESS_STRATEGY,
) -> int | None:
    """Calculate the brightness value reported by the group."""
    return representative_value(brightness_values(states, attribute), strategy)


def representative_value(
    values: list[int],
    strategy: str = DEFAULT_BRIGHTNESS_STRATEGY,
) -> int | None:
    """Reduce brightness values to one group value with the given strategy."""
    if not values:
        return None

    if strategy == BRIGHTNESS_STRATEGY_MEDIAN:
        return int(median(values))
    if strategy == BRIGHTNESS_STRATEGY_MAX:
        return max(values)
    if strategy == BRIGHTNESS_STRATEGY_MIN:
        return min(values)

    return int(sum(values) / len(values))


def relative_brightness_map(
    levels: Mapping[str, int | None],
    current_group_brightness: int,
    target_group_brightness: int,
) -> dict[str, int]:
    """Calculate standard relative brightness targets for member lights.

    levels maps each member to the brightness it is scaled from; a member
    without one goes straight to the target.
    """
    if current_group_brightness <= 0:
        return {}

    brightness_change = target_group_brightness - current_group_brightness
    if brightness_change == 0:
        return {}

    if brightness_change > 0:
        denominator = BRIGHTNESS_MAX - current_group_brightness
    else:
        denominator = current_group_brightness
    if denominator <= 0:
        return {}

    brightness_change_factor = brightness_change / denominator
    brightness_map: dict[str, int] = {}

    for entity_id, light_brightness in levels.items():
        if light_brightness is None:
            brightness_map[entity_id] = target_group_brightness
            continue

        if brightness_change > 0:
            offset = brightness_change_factor * (BRIGHTNESS_MAX - light_brightness)
        else:
            offset = brightness_change_factor * light_brightness
        brightness_map[entity_id] = coerce_in(
            round(light_brightness + offset), BRIGHTNESS_MIN, BRIGHTNESS_MAX
        )

    return brightness_map


def base_relative_brightness_map(
    entity_ids: Iterable[str],
    base_brightness: Mapping[str, int],
    target_group_brightness: int,
    strategy: str = DEFAULT_BRIGHTNESS_STRATEGY,
) -> dict[str, int]:
    """Calculate base-relative brightness targets for member lights.

    Members without a base brightness are left out of the result.
    """
    bases = {
        entity_id: base_brightness[entity_id]
        for entity_id in entity_ids
        if entity_id in base_brightness
    }
    if not bases:
        return {}

    # Measure the base the way the group reports its brightness, or the group
    # would not end up at the requested level.
    base_group: float | None
    if strategy == BRIGHTNESS_STRATEGY_AVERAGE:
        base_group = sum(bases.values()) / len(bases)
    else:
        base_group = representative_value(list(bases.values()), strategy)
    if not base_group:
        return {}

    direction = target_group_brightness - base_group
    if direction >= 0:
        max_headroom = BRIGHTNESS_MAX - base_group
        factor = direction / max_headroom if max_headroom > 0 else 0
    else:
        factor = direction / base_group

    brightness_map: dict[str, int] = {}
    for entity_id, base in bases.items():
        # Up: share the headroom to the max. Down: scale the base down.
        span = BRIGHTNESS_MAX - base if direction >= 0 else base
        brightness_map[entity_id] = coerce_in(
            round(base + factor * span), BRIGHTNESS_MIN, BRIGHTNESS_MAX
        )

    return brightness_map


def group_entity_ids_by_brightness(
    brightness_map: dict[str, int],
) -> dict[int, list[str]]:
    """Group entity_ids by their target brightness value."""
    groups: dict[int, list[str]] = {}
    for entity_id, brightness in brightness_map.items():
        groups.setdefault(brightness, []).append(entity_id)
    return groups
