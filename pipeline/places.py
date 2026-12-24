"""Name where a clip was shot, offline, from a short list of the trip's stops (places.json,
built once by tools/build_places.py). A clip's coordinates never leave the job. The place's name
and the height are what the AI editor is told, and what goes on screen."""
import json
import math
import pathlib

PLACES = json.loads((pathlib.Path(__file__).parent / "places.json").read_text())


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def name(lat: float | None, lon: float | None) -> str | None:
    """The most specific listed place this spot falls inside, or None."""
    if lat is None or lon is None:
        return None
    inside = [p for p in PLACES if km((lat, lon), (p["lat"], p["lon"])) <= p["km"]]
    return min(inside, key=lambda p: p["km"])["name"] if inside else None


def line(place: str | None, alt: float | None) -> str:
    """What goes on screen: 'Tsomgo Lake · 3,750 m'. Height only once it is worth saying."""
    height = f"{round(alt, -1):,.0f} m" if alt and alt >= 1000 else ""
    return " · ".join(part for part in (place, height) if part)
