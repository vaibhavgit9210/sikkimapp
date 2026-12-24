"""One-off: look up the coordinates of the places a Sikkim trip passes, to name them on screen.

Asks OpenStreetMap's Nominatim for each place name (public names only, one request a second)
and writes pipeline/places.json. The pipeline itself never sends a location anywhere: it
matches a clip's GPS against this file offline.

    .venv/bin/python tools/build_places.py
"""
import json
import math
import pathlib
import time

import requests

OUT = pathlib.Path(__file__).resolve().parent.parent / "pipeline" / "places.json"

# name shown on screen, what to search for, how close a clip must be (km), rough spot to sanity-check against
PLACES = [
    ("MG Marg, Gangtok", "MG Marg, Gangtok, Sikkim", 0.5, (27.329, 88.612)),
    ("Tsomgo Lake", "Tsomgo Lake, Sikkim", 2.0, (27.374, 88.762)),
    ("Nathu La", "Nathu La, Sikkim", 2.0, (27.387, 88.831)),
    ("Rumtek Monastery", "Rumtek Monastery, Sikkim", 1.0, (27.289, 88.561)),
    ("Ganesh Tok", "Ganesh Tok, Gangtok", 0.5, (27.350, 88.630)),
    ("Hanuman Tok", "Hanuman Tok, Gangtok", 0.6, (27.362, 88.633)),
    ("Tashi View Point", "Tashi View Point, Gangtok", 0.5, (27.370, 88.613)),
    ("Banjhakri Falls", "Banjhakri Falls, Gangtok", 0.7, (27.346, 88.599)),
    ("Enchey Monastery", "Enchey Monastery, Gangtok", 0.4, (27.336, 88.619)),
    ("Do Drul Chorten", "Do Drul Chorten, Gangtok", 0.35, (27.316, 88.605)),
    ("Namgyal Institute of Tibetology", "Namgyal Institute of Tibetology, Gangtok", 0.3, (27.316, 88.605)),
    ("Bakthang Waterfall", "Bakthang Waterfall, Gangtok", 0.5, (27.360, 88.619)),
    ("Seven Sisters Waterfall", "Seven Sisters Waterfall, Sikkim", 0.7, (27.396, 88.614)),
    ("Gangtok", "Gangtok, Sikkim", 5.0, (27.331, 88.614)),
    ("Lachung", "Lachung, Sikkim", 3.0, (27.689, 88.743)),
    ("Yumthang Valley", "Yumthang, Sikkim", 5.0, (27.827, 88.696)),
    ("Zero Point", "Yumesamdong, Sikkim", 3.0, (27.930, 88.730)),
    ("Lachen", "Lachen, Sikkim", 3.0, (27.717, 88.558)),
    ("Gurudongmar Lake", "Gurudongmar Lake, Sikkim", 3.0, (28.026, 88.710)),
    ("Thangu", "Thangu, Sikkim", 3.0, (27.889, 88.537)),
    ("Chungthang", "Chungthang, Sikkim", 2.5, (27.603, 88.646)),
    ("Mangan", "Mangan, Sikkim", 3.0, (27.509, 88.533)),
    ("Namchi", "Namchi, Sikkim", 3.0, (27.165, 88.364)),
    ("Char Dham, Namchi", "Siddheshwar Dham, Namchi", 0.8, (27.148, 88.378)),
    ("Samdruptse", "Samdruptse, Namchi", 0.8, (27.183, 88.376)),
    ("Buddha Park, Ravangla", "Buddha Park, Ravangla", 0.8, (27.306, 88.364)),
    ("Ravangla", "Ravangla, Sikkim", 3.0, (27.306, 88.364)),
    ("Temi Tea Garden", "Temi Tea Garden, Sikkim", 2.0, (27.236, 88.428)),
    ("Pelling", "Pelling, Sikkim", 3.0, (27.301, 88.233)),
    ("Pemayangtse Monastery", "Pemayangtse Monastery, Sikkim", 0.6, (27.305, 88.252)),
    ("Rabdentse Ruins", "Rabdentse, Sikkim", 0.7, (27.300, 88.255)),
    ("Khecheopalri Lake", "Khecheopalri Lake, Sikkim", 1.2, (27.352, 88.188)),
    ("Kanchenjunga Falls", "Kanchenjunga Falls, Sikkim", 0.8, (27.335, 88.190)),
    ("Yuksom", "Yuksom, Sikkim", 2.5, (27.373, 88.222)),
    ("Zuluk", "Zuluk, Sikkim", 3.0, (27.251, 88.778)),
    ("Nathang Valley", "Gnathang, Sikkim", 3.0, (27.300, 88.830)),
    ("Kupup", "Kupup, Sikkim", 2.5, (27.350, 88.850)),
    ("Aritar", "Aritar, Sikkim", 2.5, (27.188, 88.674)),
    ("Rangpo", "Rangpo, Sikkim", 2.5, (27.175, 88.530)),
    ("Singtam", "Singtam, Sikkim", 2.5, (27.233, 88.496)),
    ("Ranipool", "Ranipool, Sikkim", 1.5, (27.291, 88.592)),
    ("Pakyong Airport", "Pakyong Airport, Sikkim", 2.0, (27.227, 88.588)),
    ("Bagdogra Airport", "Bagdogra Airport", 2.5, (26.681, 88.329)),
    ("New Jalpaiguri Station", "New Jalpaiguri Junction railway station", 1.5, (26.683, 88.442)),
    ("Siliguri", "Siliguri, West Bengal", 7.0, (26.727, 88.395)),
    ("Coronation Bridge", "Coronation Bridge, Sevoke", 1.2, (26.900, 88.472)),
    ("Teesta Bazaar", "Teesta Bazaar, West Bengal", 2.0, (27.060, 88.425)),
    ("Kalimpong", "Kalimpong, West Bengal", 4.0, (27.066, 88.474)),
    ("Darjeeling", "Darjeeling, West Bengal", 4.0, (27.041, 88.266)),
    ("Tiger Hill", "Tiger Hill, Darjeeling", 1.0, (26.996, 88.294)),
    ("Batasia Loop", "Batasia Loop, Darjeeling", 0.5, (27.017, 88.247)),
    ("Mirik Lake", "Mirik Lake, West Bengal", 1.5, (26.887, 88.187)),
]


def km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


found = []
for name, query, radius, rough in PLACES:
    reply = requests.get("https://nominatim.openstreetmap.org/search", timeout=30,
                         params={"q": query, "format": "json", "limit": 1, "countrycodes": "in"},
                         headers={"User-Agent": "places-lookup/1.0"}).json()
    time.sleep(1.1)
    if not reply:
        print(f"MISSING  {name}")
        continue
    spot = (float(reply[0]["lat"]), float(reply[0]["lon"]))
    off = km(spot, rough)
    flag = "ok     " if off < 4 else "FAR    "
    print(f"{flag} {name:32} {spot[0]:.4f},{spot[1]:.4f}  {off:5.1f} km from my rough spot  [{reply[0].get('display_name', '')[:70]}]")
    if off < 4:
        found.append({"name": name, "lat": round(spot[0], 5), "lon": round(spot[1], 5), "km": radius})
OUT.write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n")
print(f"\n{len(found)} of {len(PLACES)} places written to {OUT.name}")
