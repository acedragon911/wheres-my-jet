# Where's My Jet? ✈️

A static board of special-livery airliners: which are in the air, where they are on a map,
and where the rest were last seen. Vanilla HTML/CSS/JS, hosted on GitHub Pages, data refreshed
by a GitHub Action. No API keys, no paid services.

## Add a jet

Add one line to `jets.json`:

```json
{"name": "My Jet", "airline": "ANA", "iata": "NH", "icao": "ANA", "type": "Boeing 787-9", "registration": "JA000A", "color": "#3366cc", "emoji": "🛩️", "theme": "Pokémon", "home": "Where it usually flies"},
```

`icao` is the callsign prefix (used to recognise the airline's own flights), `iata` turns
`ANA765` into `NH765`, and `theme` creates the filter buttons. To retire a jet, delete its line.

## What the statuses mean

| Card says | Rule |
|---|---|
| Airborne | Heard within 10 minutes, not on the ground |
| On ground at … since … | Reported on the ground (or nearly stopped) at an airport. "Since" is when **we** first saw it there |
| On ground … (inferred) | Signal lost while low, slow and not climbing within 15 km of an airport |
| Last seen near … | Silent otherwise, including at cruise or passing high over an airport |
| No signal | Never heard since this board started |

Silence alone never means "landed". The thresholds are at the top of `scripts/update.py`.
The page also stops calling a jet airborne (and drops it from the map) once its last report
is over 45 minutes old, and marks anything over an hour old as stale.

**Routes** come from the callsign's *usual* route, not today's schedule. They are shown only for a
single-leg route that fits the jet's position and heading; otherwise the card says "Route unknown".
Arrival times are estimates from distance and ground speed, not schedules.

## Data and limits

- Positions: [adsb.lol](https://www.adsb.lol/) (ODbL 1.0; 500 keyless requests per day per IP),
  with [adsb.fi](https://adsb.fi/) ([terms](https://github.com/adsbfi/opendata): personal,
  non-commercial use, cite and link; 1 request per second) for any jet the first did not return
  with a position. Keep this project non-commercial, or remove adsb.fi from `SOURCES`.
- One request lists every registration (not one per jet), so a run costs at most one call per source
  and stays inside adsb.lol's daily limit. Each request is retried once.
- airplanes.live is not used: it now requires an API key.
- Routes: [Virtual Radar Server standing data](https://github.com/vradarserver/standing-data) (CC0),
  via `vrs-standing-data.adsb.lol`.
- Airports: `data/airports.json`, a subset of [OurAirports](https://ourairports.com/data/) (public domain).
- Map: [Leaflet](https://leafletjs.com/) with [OpenStreetMap](https://www.openstreetmap.org/copyright)
  tiles, under the [tile usage policy](https://operations.osmfoundation.org/policies/tiles/).

Coverage comes from volunteer receivers and is patchy over oceans and some countries.

## How the Action works

`.github/workflows/update.yml` runs at :07, :27 and :47, on demand, and on pushes to `main`.

1. `scripts/update.py` fetches data and rewrites `data/status.json`.
2. It commits that file (as `github-actions[bot]`) **only if aircraft data changed**.
3. It deploys the site to Pages with the just-written file, every run.

So the live site always shows a true "last check" without commits that only move a clock.
`observed.time` is when the aircraft was last heard; `checkedAt` is when we last asked.
The copy of `status.json` in git may carry an older `checkedAt` than the live one. In practice
some jet is usually flying, so expect a data commit on most runs.

If a lookup fails on every source, the old data is kept and the card says since when it has been failing.

**GitHub cron caveats** ([docs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)):
runs can be late or dropped, and scheduled workflows in a public repository are disabled after
60 days without repository activity (re-enable on the Actions tab).

## GitHub setup

1. Create a **public** repository and push `main` (Pages on the Free plan needs a public repo).
2. **Settings → Pages → Build and deployment → Source: GitHub Actions**.
   Do not use "Deploy from a branch": commits made with the workflow token do not rebuild it.
3. **Settings → Actions → General → Actions permissions**: allow actions (the default).
   The workflow asks for its own write permission; if the commit step is ever refused with a 403,
   choose **Workflow permissions → Read and write permissions** on the same page.
4. **Actions → Update and deploy → Run workflow**. The site URL appears on the `deploy` job.

The run started by your first push will fail at `deploy` if Pages was not yet switched; step 4 fixes that.

## Local development

```sh
python3 scripts/update.py                  # live fetch, rewrites data/status.json
python3 -m unittest discover -s tests      # offline tests
python3 -m http.server 8000 --bind 127.0.0.1  # open http://127.0.0.1:8000/
```

Python 3.9+ standard library only.

## Card photos

Public images are Wikimedia Commons thumbnails stored in `photos/`. Each card links to
the photographer’s source page and license. [The manifest](photos/credits.json) records
the original title, registration, year and license. The layout crops each image to fit
and shades the text area. An **Earlier livery** label marks photos taken before the
featured paint scheme. To replace a photo, verify the registration and permission to
republish, then update both the tracked image and its manifest entry.

For a private override, create `photos-local/` next to `index.html` and save a JPEG
under its exact registration, for example `photos-local/JA894A.jpg`. Run the loopback
server above and reload the board. Only localhost, IPv4 loopback and IPv6 loopback
check this folder. A missing or unreadable override falls back to the public photo.
Without either photo the card offers **See photos** on JetPhotos.

Keep the server bound to loopback. Anyone who can reach a server serving the checkout
can request files directly. Git ignores `photos-local/` and Pages only copies tracked
public photos.

Unofficial fan project; not affiliated with any airline, The Pokémon Company, Sanrio or other
brand owner. Icons are plain emoji.
