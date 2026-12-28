"""Helpers to walk groups that contain other groups."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from homeassistant.const import ATTR_ENTITY_ID, CONF_ENTITIES
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN

if TYPE_CHECKING:
    from .light import RelativeLightGroup

DATA_GROUPS = "groups"


@callback
def loaded_groups(hass: HomeAssistant) -> list[RelativeLightGroup]:
    """Return the live list of loaded Relative Light Group entities."""
    return hass.data.setdefault(DOMAIN, {}).setdefault(DATA_GROUPS, [])


@callback
def loaded_group(hass: HomeAssistant, entity_id: str) -> RelativeLightGroup | None:
    """Return the loaded Relative Light Group with this entity_id, if any."""
    return next(
        (group for group in loaded_groups(hass) if group.entity_id == entity_id), None
    )


@callback
def group_members(hass: HomeAssistant, entity_id: str) -> list[str] | None:
    """Return the direct members of a group, or None if the entity is not a group.

    Covers Relative Light Groups and Home Assistant's own groups. Groups from
    other integrations (Zigbee2MQTT, Hue...) are plain lights here.
    """
    registry = er.async_get(hass)
    reg_entry = registry.async_get(entity_id)
    if reg_entry is not None and reg_entry.config_entry_id is not None:
        config_entry = hass.config_entries.async_get_entry(reg_entry.config_entry_id)
        if config_entry is not None and config_entry.domain in (DOMAIN, "group"):
            # Members may be stored as entity registry ids.
            return [
                er.async_resolve_entity_id(registry, member) or member
                for member in config_entry.options.get(CONF_ENTITIES, [])
            ]

    # Groups set up in YAML have no config entry.
    if (state := hass.states.get(entity_id)) is not None:
        members = state.attributes.get(ATTR_ENTITY_ID)
        if isinstance(members, (list, tuple)):
            return list(members)
    return None


@callback
def expand_groups(
    hass: HomeAssistant, entity_ids: Iterable[str]
) -> tuple[list[str], list[str]]:
    """Return the final lights and the groups found under the given entities.

    Both keep the order in which they are found, without duplicates. A disabled
    group is left as it is, so that it is skipped like any disabled member.
    """
    registry = er.async_get(hass)
    lights: dict[str, None] = {}
    groups: dict[str, None] = {}

    def _walk(ids: Iterable[str]) -> None:
        for entity_id in ids:
            if entity_id in groups or entity_id in lights:
                continue
            reg_entry = registry.async_get(entity_id)
            disabled = reg_entry is not None and reg_entry.disabled_by is not None
            members = None if disabled else group_members(hass, entity_id)
            if members is None:
                lights[entity_id] = None
            else:
                groups[entity_id] = None
                _walk(members)

    _walk(entity_ids)
    return list(lights), list(groups)


@callback
def leads_to(hass: HomeAssistant, entity_id: str, targets: set[str]) -> bool:
    """Return True if following the groups under an entity reaches a target."""
    if not targets:
        return False
    pending = [entity_id]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current in targets:
            return True
        if current in seen:
            continue
        seen.add(current)
        pending.extend(group_members(hass, current) or [])
    return False


@callback
def find_shared_light(hass: HomeAssistant, entity_ids: Iterable[str]) -> str | None:
    """Return a light that two members would both control, if any.

    Only looks at overlaps that involve a Relative Light Group: it would split
    the brightness its own way, so the light would get two different commands.
    """
    registry = er.async_get(hass)

    def _is_relative(entity_id: str) -> bool:
        reg_entry = registry.async_get(entity_id)
        return reg_entry is not None and reg_entry.platform == DOMAIN

    owners: dict[str, bool] = {}
    for entity_id in entity_ids:
        lights, groups = expand_groups(hass, [entity_id])
        relative = any(_is_relative(group) for group in groups)
        for light in lights:
            if light in owners and (relative or owners[light]):
                return light
            owners[light] = owners.get(light, False) or relative
    return None
