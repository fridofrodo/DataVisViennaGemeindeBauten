this small project of mine is an interative map of all of the governmental substituteded flats of vienna. 

feel free to look at how many flats my city provides to its workers

## Economics: who pays for the Gemeindebau?

`economics.html` shows the money side: debt, losses and costs of Wiener Wohnen, the city company that runs the Gemeindebauten, from its audited annual accounts 2010–2025, plus the age and location of the building stock. At the bottom is an interactive map of every Gemeindebau, coloured by year of construction and linked to the district chart. Open it from the button on the map or directly in the browser.

- `data/wiener_wohnen_finanzen.csv`: every figure on the page, with the report it comes from (`source`) and notes on derived values and accounting changes
- `data/sources.csv`: links to the annual accounts, the Court of Audit report and the open-data layer
- `data/gemeindebauten_map.js`: the building outlines for that map, simplified to about 1 m and compactly encoded (0.6 MB instead of the 23 MB of `index.html`). The page loads it, and the map library Leaflet, only when you scroll down to the map
- `economics.py`: rebuilds the data inside `economics.html` and writes `data/gemeindebauten_map.js`. It downloads the Gemeindebau layer from data.wien.gv.at, counts every estate once (the layer repeats an estate's flat count on each of its polygons), and reads the CSV

```
pip install requests
python economics.py
```

To add a year, add its rows to the CSV and run the script. The text and the "2025" charts on the page refer to 2025 and need updating by hand. The map needs an internet connection for Leaflet and the basemap tiles (CARTO).
