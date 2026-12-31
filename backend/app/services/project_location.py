"""Fill missing Project List state / district / area from legacy location text.

CRM converted leads usually only have ``city`` (and sometimes ``location``).
Uploaded projects may have state and district but a blank area even when the
street address names a locality. Blank fields are filled from those texts so
the project card and location search can use state, district, and area.
Existing non-empty values are left unchanged, except an area that only
repeats the district name, which is treated as blank so a real locality
can be filled.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).resolve().parents[1] / "data" / "project_locations.json"

_STATE_ALIASES = {
    "pondicherry": "Puducherry",
    "pondichery": "Puducherry",
    "orissa": "Odisha",
    "uttaranchal": "Uttarakhand",
}
_DISTRICT_ALIASES = {
    "madras": "Chennai",
    "trichy": "Tiruchirappalli",
    "tiruchi": "Tiruchirappalli",
    "pondicherry": "Puducherry",
    "pondichery": "Puducherry",
}
# City spellings that are areas, not district names.
_AREA_ALIASES = {
    "rajamundry": ("Andhra Pradesh", "East Godavari", "Rajahmundry"),
    "rajahmundry": ("Andhra Pradesh", "East Godavari", "Rajahmundry"),
    "rajamahendravaram": ("Andhra Pradesh", "East Godavari", "Rajahmundry"),
}


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _phrase(value: str) -> str:
    """Lowercase words, keeping boundaries so 'Bus Stand' is not 'Busstand'."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (value or "").lower())).strip()


def _phrase_contains(hay: str, needle: str) -> bool:
    return bool(needle) and f" {needle} " in f" {hay} "


@lru_cache(maxsize=1)
def _index():
    raw = json.loads(_DATA.read_text(encoding="utf-8"))
    states = []
    district_owners: dict[str, list[tuple[str, str]]] = {}
    for state in raw.get("states") or []:
        state_name = state["name"]
        districts = []
        for district in state.get("districts") or []:
            district_name = district["name"]
            areas = []
            for area in district.get("areas") or []:
                key = _phrase(area)
                if len(_norm(area)) >= 4:
                    areas.append((key, area))
            areas.sort(key=lambda item: len(item[0]), reverse=True)
            districts.append({
                "name": district_name,
                "key": _norm(district_name),
                "areas": areas,
            })
            district_owners.setdefault(_norm(district_name), []).append((state_name, district_name))
        districts.sort(key=lambda item: len(item["key"]), reverse=True)
        states.append({
            "name": state_name,
            "key": _norm(state_name),
            "districts": districts,
        })
    states.sort(key=lambda item: len(item["key"]), reverse=True)
    area_owners: dict[str, list[tuple[str, str, str]]] = {}
    for state in states:
        for district in state["districts"]:
            for area_key, area_name in district["areas"]:
                area_owners.setdefault(area_key, []).append((state["name"], district["name"], area_name))
    return states, district_owners, area_owners


def _contains(hay: str, needle: str) -> bool:
    return bool(needle) and needle in hay


def _find_state(hay: str) -> str:
    if not hay:
        return ""
    states, _owners, _areas = _index()
    for alias, name in _STATE_ALIASES.items():
        if _contains(hay, _norm(alias)):
            return name
    for state in states:
        if len(state["key"]) >= 4 and _contains(hay, state["key"]):
            return state["name"]
    return ""


def _state_entry(state_name: str):
    states, _owners, _areas = _index()
    want = _norm(state_name)
    for state in states:
        if state["key"] == want or _norm(state["name"]) == want:
            return state
    return None


def _find_district(hay: str, state_name: str) -> tuple[str, str]:
    """Return (state, district) inferred from hay. Empty strings if unknown."""
    if not hay:
        return "", ""
    _states, owners, _areas = _index()
    for alias, district_name in _DISTRICT_ALIASES.items():
        if _contains(hay, _norm(alias)):
            found = owners.get(_norm(district_name)) or []
            if state_name:
                for owner_state, owner_district in found:
                    if _norm(owner_state) == _norm(state_name):
                        return owner_state, owner_district
            elif len(found) == 1:
                return found[0]
    state = _state_entry(state_name) if state_name else None
    if state:
        for district in state["districts"]:
            if len(district["key"]) >= 4 and _contains(hay, district["key"]):
                return state["name"], district["name"]
        return state["name"], ""
    # No state yet: accept a district name only when it belongs to one state.
    best = ("", "")
    best_len = 0
    for key, found in owners.items():
        if len(key) < 4 or len(found) != 1 or not _contains(hay, key):
            continue
        if len(key) > best_len:
            best = found[0]
            best_len = len(key)
    return best


def _find_area(hay: str, state_name: str, district_name: str) -> str:
    state = _state_entry(state_name)
    if not state or not hay:
        return ""
    district_key = _norm(district_name)
    for district in state["districts"]:
        if district["key"] != district_key:
            continue
        for area_key, area_name in district["areas"]:
            if _norm(area_name) == district_key:
                continue
            if _phrase_contains(hay, area_key):
                return area_name
        return ""
    return ""


def infer_location_parts(
    *,
    city: str = "",
    location: str = "",
    address: str = "",
    state: str = "",
    district: str = "",
    area: str = "",
) -> tuple[str, str, str]:
    """Fill blank state/district/area. Non-empty inputs are preserved."""
    state = (state or "").strip()
    district = (district or "").strip()
    area = (area or "").strip()
    blobs = [_norm(city), _norm(location), _norm(address)]
    phrases = [_phrase(city), _phrase(location), _phrase(address)]
    combined_phrase = " ".join(part for part in phrases if part)

    if not state:
        for blob in blobs:
            state = _find_state(blob)
            if state:
                break
    if not district:
        for blob in blobs:
            found_state, found_district = _find_district(blob, state)
            if found_district:
                district = found_district
                if not state:
                    state = found_state
                break
        if district and not state:
            found_state, _found_district = _find_district(_norm(district), "")
            state = found_state
    if area and district and _norm(area) == _norm(district):
        area = ""
    if not area and state and district:
        for blob in (*phrases, combined_phrase):
            area = _find_area(blob, state, district)
            if area:
                break
    if not district or not area:
        for blob in phrases:
            # Street addresses contain generic words (Colony, Bus Stand).
            # Unique-area lookup is only for a short city or locality.
            if not blob or len(blob.split()) > 4:
                continue
            for found_state, found_district, found_area in _unique_area_matches(blob):
                if state and _norm(state) != _norm(found_state):
                    continue
                if district and _norm(district) != _norm(found_district):
                    continue
                state = state or found_state
                district = district or found_district
                area = area or found_area
                break
            if area:
                break
    return state, district, area


def _unique_area_matches(hay: str) -> list[tuple[str, str, str]]:
    """City/locality matches that belong to exactly one district, longest first."""
    if not hay:
        return []
    matches: list[tuple[int, tuple[str, str, str]]] = []
    for alias, place in _AREA_ALIASES.items():
        if _phrase_contains(hay, _phrase(alias)) or _contains(_norm(hay), _norm(alias)):
            matches.append((len(_norm(alias)), place))
    _states, _owners, area_owners = _index()
    for key, found in area_owners.items():
        if len(_norm(key)) < 5 or len(found) != 1 or not _phrase_contains(hay, key):
            continue
        state_name, district_name, area_name = found[0]
        if _norm(area_name) == _norm(district_name):
            continue
        matches.append((len(key), found[0]))
    matches.sort(key=lambda item: item[0], reverse=True)
    ordered: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for _length, place in matches:
        if place not in seen:
            seen.add(place)
            ordered.append(place)
    return ordered


def fill_lead_location(lead) -> bool:
    """Write inferred blanks onto a lead. Returns True when anything changed."""
    current_area = (getattr(lead, "area", "") or "").strip()
    current_district = (getattr(lead, "district", "") or "").strip()
    state, district, area = infer_location_parts(
        city=getattr(lead, "city", "") or "",
        location=getattr(lead, "location", "") or "",
        address=getattr(lead, "address", "") or "",
        state=getattr(lead, "state", "") or "",
        district=current_district,
        area=current_area,
    )
    area_repeats_district = bool(
        current_area and (district or current_district)
        and _norm(current_area) == _norm(district or current_district)
    )
    changed = False
    if state and not (getattr(lead, "state", "") or "").strip():
        lead.state = state
        changed = True
    if district and not current_district:
        lead.district = district
        changed = True
    if area_repeats_district:
        if (lead.area or "") != area:
            lead.area = area
            changed = True
    elif area and not current_area:
        lead.area = area
        changed = True
    return changed
