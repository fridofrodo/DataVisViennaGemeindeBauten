"""Rebuild the data inside economics.html and the map data it loads.

Reads the financial figures in data/wiener_wohnen_finanzen.csv (taken by hand
from the audited annual accounts, every value with its source), downloads the
Gemeindebau layer from data.wien.gv.at, counts every estate once, and writes it
all as JSON between the /*DATA:START*/ and /*DATA:END*/ markers in
economics.html. The building outlines for the map, simplified to about 1 m and
compactly encoded, go to data/gemeindebauten_map.js.

Usage:
    python economics.py              # downloads the building layer
    python economics.py layer.json   # uses a saved copy of the layer
"""
import csv
import json
import math
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import requests

HERE = Path(__file__).parent
PAGE = HERE / "economics.html"
FIN = HERE / "data" / "wiener_wohnen_finanzen.csv"
SOURCES = HERE / "data" / "sources.csv"
MAP_JS = HERE / "data" / "gemeindebauten_map.js"
ORIGIN = (1630000, 4820000)  # 16.3°E, 48.2°N in units of 1e-5 degrees
TOLERANCE = 1e-5             # simplification tolerance in degrees, about 1 m
WFS = ("https://data.wien.gv.at/daten/geo?service=WFS&request=GetFeature&version=1.1.0"
       "&typeName=ogdwien:GEMBAUTENFLOGD&srsName=EPSG:4326&outputFormat=json")


def load_finances():
    series = defaultdict(list)
    items2025, lenders, fixed_rate = {}, [], {}
    with FIN.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            year, metric, value = int(row["year"]), row["metric"], float(row["value"])
            if metric.startswith(("cost2025_", "income2025_")):
                items2025[metric] = {"value": value, "label": row["label_de"]}
            elif metric == "lender2025":
                lenders.append([row["label_de"], value])
            elif metric == "fixed_rate_share":
                fixed_rate[str(year)] = value
            else:
                series[metric].append([year, value, row["source"], row["note"]])
    for rows in series.values():
        rows.sort()
    return dict(series), items2025, lenders, fixed_rate


def load_sources():
    with SOURCES.open(encoding="utf-8") as f:
        return [{"id": r["source"], "title": r["title"], "url": r["url"]} for r in csv.DictReader(f)]


def parse_year(raw):
    raw = str(raw or "")
    return int(raw) if raw.isdigit() and int(raw) > 1000 else None


def simplify(points, eps):
    """Douglas-Peucker; longitude scaled by cos(latitude) so eps is the same in both directions."""
    if len(points) < 3:
        return points
    k = math.cos(math.radians(48.2))
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = points[a][0] * k, points[a][1]
        bx, by = points[b][0] * k, points[b][1]
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        best, best_i = -1.0, -1
        for i in range(a + 1, b):
            px, py = points[i][0] * k, points[i][1]
            dist = math.hypot(px - ax, py - ay) if length == 0 else abs(dy * px - dx * py + bx * ay - by * ax) / length
            if dist > best:
                best, best_i = dist, i
        if best > eps:
            keep[best_i] = True
            stack += [(a, best_i), (best_i, b)]
    return [p for p, k_ in zip(points, keep) if k_]


def encode_ring(ring):
    """Integer 1e-5 degree steps: first point relative to ORIGIN, then deltas."""
    q = []
    for x, y in ring:
        p = (round(x * 1e5), round(y * 1e5))
        if not q or p != q[-1]:
            q.append(p)
    flat = [q[0][0] - ORIGIN[0], q[0][1] - ORIGIN[1]]
    for (x0, y0), (x1, y1) in zip(q, q[1:]):
        flat += [x1 - x0, y1 - y0]
    return flat


def map_data(features):
    """Every polygon of the layer for the map.

    estates: [address, flats, district, oldest year, parts], grouped as in
    building_stock(). parts: [estate index or -1, name, address (only for parts
    without an estate), district, year, fact-sheet code, polygons of encoded rings].
    """
    estates, index, parts = [], {}, []
    for f in features:
        p = f["properties"]
        flats, address = p.get("WOHNUNGSANZAHL"), p.get("ADRESSE") or ""
        year, district = parse_year(p.get("BAUJAHR")), p.get("BEZIRK")
        estate = -1
        if flats:
            key = (p.get("ADRESSE"), flats)
            if key not in index:
                index[key] = len(estates)
                estates.append([address, int(flats), district, year, 0])
            estate = index[key]
            e = estates[estate]
            e[4] += 1
            if year and (e[3] is None or year < e[3]):
                e[3] = year
        geom = f["geometry"]
        polygons = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        encoded = []
        for polygon in polygons:
            rings = [encode_ring(simplify(r, TOLERANCE)) for r in polygon]
            rings = [r for r in rings if len(r) >= 6]
            if rings:
                encoded.append(rings)
        if not encoded:
            continue
        name = (p.get("HOFNAME") or "").strip()
        if name == name.upper():  # all-caps entries are street names, not estate names
            name = ""
        pdf = re.search(r"object_pdf/(\d+)/", p.get("PDFLINK") or "")
        parts.append([estate, name, "" if estate >= 0 else address, district, year,
                      pdf.group(1) if pdf else "", encoded])
    return {"origin": ORIGIN, "estates": estates, "parts": parts}


def building_stock(features):
    """Aggregate the Gemeindebau layer, counting every estate once.

    Large estates are split into several polygons and every polygon repeats the
    estate's total flat count, so polygons with the same address and the same
    flat count are one estate. Its construction year is that of its oldest part.
    """
    rows = [f["properties"] for f in features]
    naive = sum(r.get("WOHNUNGSANZAHL") or 0 for r in rows)
    estates = {}
    for r in rows:
        flats = r.get("WOHNUNGSANZAHL")
        if not flats:
            continue
        key = (r.get("ADRESSE"), flats)
        year = parse_year(r.get("BAUJAHR"))
        e = estates.setdefault(key, {"flats": int(flats), "district": r.get("BEZIRK"), "year": year})
        if year and (e["year"] is None or year < e["year"]):
            e["year"] = year

    flats = sum(e["flats"] for e in estates.values())
    dated = sorted((e["year"], e["flats"]) for e in estates.values() if e["year"])
    dated_flats = sum(n for _, n in dated)

    by_period = defaultdict(int)
    for year, n in dated:
        by_period[1915 if year < 1920 else year // 5 * 5] += n

    by_district = defaultdict(lambda: [0, 0])
    for e in estates.values():
        by_district[e["district"]][0] += e["flats"]
        by_district[e["district"]][1] += 1

    running, median = 0, None
    for year, n in dated:
        running += n
        if running >= dated_flats / 2:
            median = year
            break

    return {
        "estates": len(estates),
        "flats": flats,
        "naiveFlats": int(naive),
        "undatedFlats": flats - dated_flats,
        "builtBy1975Share": round(sum(n for y, n in dated if y <= 1975) / dated_flats, 4),
        "redViennaShare": round(sum(n for y, n in dated if 1919 <= y <= 1934) / dated_flats, 4),
        "medianYear": median,
        "maxYear": max(y for y, _ in dated),
        "byPeriod": sorted([start, n] for start, n in by_period.items()),
        "byDistrict": sorted([d, v[0], v[1]] for d, v in by_district.items()),
    }


def main():
    if len(sys.argv) > 1:
        layer = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    else:
        response = requests.get(WFS, timeout=120)
        response.raise_for_status()
        layer = response.json()

    series, items2025, lenders, fixed_rate = load_finances()
    data = {
        "built": date.today().isoformat(),
        "series": series,
        "items2025": items2025,
        "lenders": lenders,
        "fixedRate": fixed_rate,
        "sources": load_sources(),
        "stock": building_stock(layer["features"]),
    }
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    page = PAGE.read_text(encoding="utf-8")
    page, n = re.subn(r"/\*DATA:START\*/.*?/\*DATA:END\*/",
                      lambda _: "/*DATA:START*/" + blob + "/*DATA:END*/", page, flags=re.S)
    if n != 1:
        sys.exit("economics.html: DATA markers not found")
    PAGE.write_text(page, encoding="utf-8")
    s = data["stock"]
    print(f"economics.html updated: {len(series)} series, {s['estates']} estates, {s['flats']} flats")

    shapes = map_data(layer["features"])
    MAP_JS.write_text("window.GEMEINDEBAUTEN_MAP = "
                      + json.dumps(shapes, ensure_ascii=False, separators=(",", ":")) + ";\n", encoding="utf-8")
    print(f"{MAP_JS.relative_to(HERE)} written: {len(shapes['parts'])} outlines, "
          f"{MAP_JS.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
