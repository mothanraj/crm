"""Resolve free-text city/location/address into state, district and area.

Project List cards store structured state/district/area, but CRM-converted
leads and older imports only carry free-text ``city`` / ``location`` /
``address``. This resolver uses the generated ``app/data/location_index.json``
(canonical districts, PIN -> district, and locality names) plus a small alias
table for common city spellings/renames.

It is deliberately best-effort: when nothing matches it returns blanks and the
UI keeps showing the raw city text. It never raises on missing data.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_INDEX_PATH = Path(__file__).resolve().parent.parent / "data" / "location_index.json"

_PIN_RE = re.compile(r"(?<!\d)([1-9]\d{5})(?!\d)")

# Common city names / spellings / renames -> canonical (State, District) as
# used by `india-state-district`. Only entries that differ from the canonical
# district name need to be listed; exact canonical names match automatically.
DISTRICT_ALIASES: dict[str, tuple[str, str]] = {
    # Andhra Pradesh / Telangana
    "rajamundry": ("Andhra Pradesh", "East Godavari"),
    "rajahmundry": ("Andhra Pradesh", "East Godavari"),
    "anantapur": ("Andhra Pradesh", "Anantapur"),
    "ananthapur": ("Andhra Pradesh", "Anantapur"),
    "nellore": ("Andhra Pradesh", "Sri Potti Sriramulu Nellore"),
    "cuddapah": ("Andhra Pradesh", "YSR"),
    "kadapa": ("Andhra Pradesh", "YSR"),
    "vizag": ("Andhra Pradesh", "Visakhapatnam"),
    "vijayawada": ("Andhra Pradesh", "NTR"),
    "ongole": ("Andhra Pradesh", "Prakasam"),
    "secunderabad": ("Telangana", "Hyderabad"),
    "cyberabad": ("Telangana", "Hyderabad"),
    # Karnataka
    "bangalore": ("Karnataka", "Bangalore Urban"),
    "bengaluru": ("Karnataka", "Bangalore Urban"),
    "bengaluruurban": ("Karnataka", "Bangalore Urban"),
    "bangaloreurban": ("Karnataka", "Bangalore Urban"),
    "mysore": ("Karnataka", "Mysore"),
    "mysuru": ("Karnataka", "Mysore"),
    "bellary": ("Karnataka", "Bellary"),
    "belgaum": ("Karnataka", "Belgaum"),
    "gulbarga": ("Karnataka", "Gulbarga"),
    "shimoga": ("Karnataka", "Shimoga"),
    "chikmagalur": ("Karnataka", "Chikmagalur"),
    "davanagere": ("Karnataka", "Davanagere"),
    "koppala": ("Karnataka", "Koppala"),
    "hubli": ("Karnataka", "Dharwad"),
    "hubballi": ("Karnataka", "Dharwad"),
    # Tamil Nadu / Puducherry
    "madras": ("Tamil Nadu", "Chennai"),
    "trichy": ("Tamil Nadu", "Tiruchirappalli"),
    "trichirappalli": ("Tamil Nadu", "Tiruchirappalli"),
    "ooty": ("Tamil Nadu", "Nilgiris"),
    "ootacamund": ("Tamil Nadu", "Nilgiris"),
    "tuticorin": ("Tamil Nadu", "Thoothukudi"),
    "tinnevelly": ("Tamil Nadu", "Tirunelveli"),
    "nagercoil": ("Tamil Nadu", "Kanyakumari"),
    "thiruvannamalai": ("Tamil Nadu", "Tiruvannamalai"),
    "tiruvannamalai": ("Tamil Nadu", "Tiruvannamalai"),
    "pondicherry": ("Puducherry", "Puducherry"),
    "pondichery": ("Puducherry", "Puducherry"),
    "pondy": ("Puducherry", "Puducherry"),
    # Kerala
    "trivandrum": ("Kerala", "Thiruvananthapuram"),
    "kochi": ("Kerala", "Ernakulam"),
    "cochin": ("Kerala", "Ernakulam"),
    "calicut": ("Kerala", "Kozhikode"),
    "trichur": ("Kerala", "Thrissur"),
    "palghat": ("Kerala", "Palakkad"),
    "alleppey": ("Kerala", "Alappuzha"),
    "quilon": ("Kerala", "Kollam"),
    "cannanore": ("Kerala", "Kannur"),
    # Maharashtra / Gujarat
    "bombay": ("Maharashtra", "Mumbai City"),
    "aurangabad": ("Maharashtra", "Chhatrapati Sambhaji Nagar"),
    "ahmednagar": ("Maharashtra", "Ahilyanagar"),
    "baroda": ("Gujarat", "Vadodara"),
    "ahmadabad": ("Gujarat", "Ahmedabad"),
    # Uttar Pradesh / Uttarakhand / Delhi NCR
    "allahabad": ("Uttar Pradesh", "Prayagraj"),
    "faizabad": ("Uttar Pradesh", "Ayodhya"),
    "banaras": ("Uttar Pradesh", "Varanasi"),
    "benares": ("Uttar Pradesh", "Varanasi"),
    "noida": ("Uttar Pradesh", "Gautam Buddha Nagar"),
    "greaternoida": ("Uttar Pradesh", "Gautam Buddha Nagar"),
    "gurgaon": ("Haryana", "Gurugram"),
    "haldwani": ("Uttarakhand", "Nainital"),
    "rudrapur": ("Uttarakhand", "Udham Singh Nagar"),
    "kashipur": ("Uttarakhand", "Udham Singh Nagar"),
    "roorkee": ("Uttarakhand", "Haridwar"),
    # West Bengal / Bihar / Jharkhand / Odisha
    "calcutta": ("West Bengal", "Kolkata"),
    "coochbehar": ("West Bengal", "Cooch Behar"),
    "burdwan": ("West Bengal", "Purba Bardhaman"),
    "bardhaman": ("West Bengal", "Purba Bardhaman"),
    "durgapur": ("West Bengal", "Paschim Bardhaman"),
    "asansol": ("West Bengal", "Paschim Bardhaman"),
    "siliguri": ("West Bengal", "Darjeeling"),
    "kharagpur": ("West Bengal", "Paschim Medinipur"),
    "haldia": ("West Bengal", "Purba Medinipur"),
    "berhampore": ("West Bengal", "Murshidabad"),
    "jamshedpur": ("Jharkhand", "East Singhbhum"),
    "bhubaneswar": ("Odisha", "Khordha"),
    "berhampur": ("Odisha", "Ganjam"),
    "rourkela": ("Odisha", "Sundargarh"),
    # North East
    "guwahati": ("Assam", "Kamrup Metropolitan"),
    "gauhati": ("Assam", "Kamrup Metropolitan"),
    "silchar": ("Assam", "Cachar"),
    "shillong": ("Meghalaya", "East Khasi Hills"),
    "gangtok": ("Sikkim", "East Sikkim"),
    # Rajasthan / MP / Chhattisgarh
    "bhilai": ("Chhattisgarh", "Durg"),
    "jammu": ("Jammu and Kashmir", "Jammu"),
    "leh": ("Ladakh", "Leh"),
    "kargil": ("Ladakh", "Kargil"),
    # Goa
    "panaji": ("Goa", "North Goa"),
    "panjim": ("Goa", "North Goa"),
    "margao": ("Goa", "South Goa"),
    "vascodagama": ("Goa", "South Goa"),
    # Punjab / Chandigarh
    "mohali": ("Punjab", "Sahibzada Ajit Singh Nagar"),
    "chandigarh": ("Chandigarh", "Chandigarh"),
}


def _norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _title(s: str) -> str:
    return " ".join(w[:1].upper() + w[1:] if w and w[0].isalpha() else w for w in str(s).split())


@lru_cache(maxsize=1)
def _index() -> dict:
    try:
        return json.loads(_INDEX_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"districts": [], "pincodes": {}, "areas": []}


@lru_cache(maxsize=1)
def _district_keys() -> list[tuple[str, str, str, str]]:
    """(normalized phrase, display phrase, state, district) for canonical
    names + aliases, longest phrase first so specific names win."""
    idx = _index()
    keys: list[tuple[str, str, str, str]] = []
    for d in idx.get("districts", []):
        keys.append((_norm(d["d"]), d["d"], d["s"], d["d"]))
    for alias, (state, district) in DISTRICT_ALIASES.items():
        keys.append((_norm(alias), alias, state, district))
    keys.sort(key=lambda k: len(k[0]), reverse=True)
    return keys


@lru_cache(maxsize=1)
def _areas_by_district() -> dict[tuple[str, str], list[tuple[str, str]]]:
    out: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for a in _index().get("areas", []):
        out.setdefault((_norm(a["s"]), _norm(a["d"])), []).append((_norm(a["n"]), a["n"]))
    for items in out.values():
        items.sort(key=lambda x: len(x[0]), reverse=True)
    return out


def _phrase_in_text(phrase_norm: str, text_norm: str, text_lower: str, phrase_display: str) -> bool:
    if not phrase_norm:
        return False
    # Word-sequence match on the lowercased text (spaces/punctuation flexible).
    words = re.findall(r"[a-z0-9]+", phrase_display.lower())
    if words:
        pattern = r"(?<![a-z0-9])" + r"[\s\-,.]*".join(re.escape(w) for w in words) + r"(?![a-z0-9])"
        if re.search(pattern, text_lower):
            return True
    # Compact fallback only for longer phrases to avoid short-token false hits.
    return len(phrase_norm) >= 5 and phrase_norm in text_norm


def _find_district(text_norm: str, text_lower: str) -> tuple[str, str, str, str] | None:
    for phrase_norm, display, state, district in _district_keys():
        if _phrase_in_text(phrase_norm, text_norm, text_lower, display):
            return state, district, phrase_norm, display
    return None


def _find_area(
    state: str, district: str, text_norm: str, text_lower: str, exclude_norms: set[str] | None = None,
) -> str:
    exclude = exclude_norms or set()
    for area_norm, area_name in _areas_by_district().get((_norm(state), _norm(district)), []):
        if len(area_norm) < 3 or area_norm in exclude:
            continue
        words = re.findall(r"[a-z0-9]+", area_name.lower())
        pattern = r"(?<![a-z0-9])" + r"[\s\-,.]*".join(re.escape(w) for w in words) + r"(?![a-z0-9])"
        if re.search(pattern, text_lower) or (len(area_norm) >= 5 and area_norm in text_norm):
            return area_name
    return ""


def _district_alias_norms(state: str, district: str) -> set[str]:
    return {
        _norm(alias)
        for alias, (st, dist) in DISTRICT_ALIASES.items()
        if st == state and dist == district
    }


def _area_from_city(city: str, state: str, district: str, matched_phrases: list[str]) -> str:
    """For combined city text like 'CHENNAI Anna Nagar', keep the remainder
    after removing the district/state words."""
    remainder = str(city or "").strip()
    if not remainder:
        return ""
    for phrase in matched_phrases + [district, state]:
        if phrase and len(phrase) >= 3:
            remainder = re.sub(re.escape(phrase), " ", remainder, flags=re.IGNORECASE)
    remainder = re.sub(r"[^A-Za-z0-9 .\-]", " ", remainder)
    remainder = re.sub(r"\s+", " ", remainder).strip(" .,-")
    if len(remainder) < 3:
        return ""
    if _norm(remainder) in {_norm(district), _norm(state), "india"}:
        return ""
    return _title(remainder)


def _canonicalize(state: str, district: str) -> tuple[str, str]:
    """Map postal/alias district spellings to the canonical india-state-district names."""
    n = _norm(district)
    if n in DISTRICT_ALIASES:
        return DISTRICT_ALIASES[n]
    for d in _index().get("districts", []):
        if _norm(d["d"]) == n and (not state or _norm(d["s"]) == _norm(state)):
            return d["s"], d["d"]
    return state, district


def resolve_location(city: str | None = "", location: str | None = "", address: str | None = "") -> dict[str, str]:
    """Return best-effort ``{state, district, area}``; blank strings when unknown."""
    city = str(city or "").strip()
    location = str(location or "").strip()
    address = str(address or "").strip()
    # Address is richest; city is the cleanest locality hint.
    combined = " ".join(part for part in (address, location, city) if part)
    text_lower = combined.lower()
    text_norm = _norm(combined)

    state = district = area = ""
    matched_phrases: list[str] = []
    raw_district_norm = ""

    # 1. PIN code -> state/district.
    pin_match = _PIN_RE.search(combined)
    if pin_match:
        hit = _index().get("pincodes", {}).get(pin_match.group(1))
        if hit:
            state, district = hit[0], hit[1]
            raw_district_norm = _norm(district)
            matched_phrases.extend([state, district])

    # 2. District / alias phrase in free text.
    if not district:
        found = _find_district(text_norm, text_lower)
        if found:
            state, district, _phrase_norm, phrase_display = found
            raw_district_norm = _phrase_norm
            matched_phrases.append(phrase_display)

    if not district:
        return {"state": "", "district": "", "area": ""}

    state, district = _canonicalize(state, district)

    # Don't suggest the district/state name itself as the "area".
    exclude = {_norm(state), _norm(district), raw_district_norm}
    exclude |= _district_alias_norms(state, district)

    # 3. Locality name from the generated area index (address/location/city).
    area = _find_area(state, district, text_norm, text_lower, exclude)

    # 4. Combined city text remainder ("Chennai Velachery" -> "Velachery").
    if not area and city:
        area = _area_from_city(city, state, district, matched_phrases)

    return {"state": state or "", "district": district or "", "area": area or ""}
