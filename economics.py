"""Rebuild the data inside economics.html.

Reads the financial figures in data/wiener_wohnen_finanzen.csv (taken by hand
from the audited annual accounts, every value with its source), downloads the
Gemeindebau layer from data.wien.gv.at, counts every estate once, and writes it
all as JSON between the /*DATA:START*/ and /*DATA:END*/ markers in
economics.html.

Usage:
    python economics.py              # downloads the building layer
    python economics.py layer.json   # uses a saved copy of the layer
"""
import csv
import json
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
        raw = str(r.get("BAUJAHR") or "")
        year = int(raw) if raw.isdigit() and int(raw) > 1000 else None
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


if __name__ == "__main__":
    main()
