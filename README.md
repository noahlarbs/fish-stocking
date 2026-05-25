# findstocked

Find recently stocked trout near any location in New Hampshire and Vermont.

## Install

```bash
pip install requests beautifulsoup4
```

## Usage

```bash
python3 findstocked.py <location> [radius_miles] [--days N] [--nh-only] [--vt-only]
```

| Argument | Default | Description |
|---|---|---|
| `location` | required | Center point, e.g. `Hanover,NH` |
| `radius_miles` | 50 | Search radius in miles |
| `--days N` | 60 | How many days back to look |
| `--nh-only` | — | Skip Vermont data |
| `--vt-only` | — | Skip New Hampshire data |

## Examples

```bash
# 50-mile radius around Hanover, NH (last 60 days)
python3 findstocked.py Hanover,NH

# Tighter radius, shorter window
python3 findstocked.py Hanover,NH 25 --days 30

# VT side of the river only
python3 findstocked.py "White River Junction,VT" 40 --vt-only
```

## Data sources

- **NH**: NH Fish & Game ArcGIS FishStocking service
- **VT**: VT Fish & Wildlife ANR WebForms stocking search

Geocoding via [Nominatim](https://nominatim.openstreetmap.org/) (OpenStreetMap). Results are cached locally in `.geo_cache.json` to stay within the 1 req/sec rate limit.
