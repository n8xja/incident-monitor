# Sources

Every source is public and needs no login. A source is used only if its terms of use allow automated
collection; the date those terms were last checked is recorded with each source on **Admin > Sources**.

## Built-in sources

They arrive **paused**. For each one, on **Admin > Sources**: open it, press **Test now**, look at what it
found, then press **Resume**. Resuming needs a test that passed in the last 24 hours and a recorded terms check.

| Source | What it gives | Checks every | Terms checked |
| --- | --- | --- | --- |
| Boone County 911 active calls (booneema.github.io/CAD) | Every open call in Boone County | 5 min | 2026-10-08: public page, no terms or restrictions shown |
| Metro 911 of Kanawha County live calls | Kanawha traffic calls, open and recently closed. Police, fire and medical calls are published only as totals, so they aren't shown. | 5 min | 2026-10-08; disclaimer re-read 2026-12-04: calls are "as received" and informational only |
| Metro 911 of Kanawha County alerts (RSS) | Road alerts: crashes, closures, disabled vehicles | 5 min | 2026-10-08 |
| WV511 travel delays | Crashes, closures and hazards on state roads; planned work only when a road is closed | 5 min | 2026-10-08; page re-read 2026-12-04: no terms of use shown |
| National Weather Service alerts (api.weather.gov) | Warnings, watches and advisories for WV counties | 5 min | 2026-12-04: "open data, free to use for any purpose"; requires a contact in the User-Agent |
| NWS Local Storm Reports (api.weather.gov) | Damage reports after storms, from the four offices covering WV (RLX, PBZ, LWX, RNK) | 15 min | 2026-12-04, as above |
| FEMA IPAWS archived alerts (OpenFEMA) | AMBER, missing/endangered person and Blue Alerts for WV | 15 min | 2026-10-08: OpenFEMA terms; attribution required |
| WV MetroNews (RSS) | Public-safety news events in the last 24 hours | 30 min | 2026-10-08 |
| Kanawha County Sheriff's Office releases (RSS) | Public-safety releases in the last 24 hours | 60 min | 2026-10-10 |

Required notice: *This product uses the FEMA OpenFEMA API, but is not endorsed by FEMA.* It appears on the
Coverage page.

## What is kept from each source

- **911 call lists:** the call type in plain words, the time, the town, the street as "N00 block of" or an
  intersection, and the responding agencies. Medical, domestic, welfare, juvenile and similar calls keep only a
  generic label and the town. Routine traffic stops and administrative calls are left out.
- **Agency alerts and WV511:** the event type, the road, the county and the town. The alert's own wording is
  not stored, because it can contain street numbers or names.
- **Weather and emergency alerts:** the alert name, the counties and the times. The text of AMBER and missing
  person alerts (names, descriptions, vehicles) is never read into any field.
- **News and press releases:** only items about a specific public-safety event (fire, crash, shooting, hazmat,
  weather damage, closure, missing person) from the last 24 hours. Arrests, court cases, politics and "found"
  or "located" updates are skipped. **The headline and article text are never stored**: the feed shows the
  type, the town or county, the time and a link to the article. Links are shown to signed-in users only,
  because a link's address can contain headline words.

A call type is shown in the source's own words only if every word is a known call-type word (so a cell like
"ATL John Doe" shows as "Police activity"). A town is kept only if it's on the built-in place list; otherwise
the county is used.

Places come from a list of West Virginia towns and county centres built into the app. No address is ever sent
to an outside service, so the best precision is a town centre.

## Sources left out, and why

| Source | Reason |
| --- | --- |
| WOWK, WBOY, WSAZ, WCHS | Their terms of use forbid automated access. Written permission from the station would be the way to include them. |
| Charleston Gazette-Mail, Herald-Dispatch | They rate-limit automated requests. |
| Governor's Office, WV Emergency Management Division, Wheeling Police news pages | No feed; the hosted version had Claude read each page. A fixed parser for each would be needed; they rarely carry incidents. |
| Marion County 911 media log | Found earlier, but its address wasn't recorded. If it lists calls in a table, add it on Admin > Sources as an "HTML table" source (tick "Allow plain http" only if it truly has no https). |
| Broadcastify, PulsePoint, CrimeMapping, CityProtect, scanner audio, social media | Excluded by design. |

## Adding a source

On **Admin > Sources > Add a source** (needs your MFA code). Types you can add without any code change:

- **News or press release feed (RSS/Atom):** same rules as the built-in news feeds above.
- **Agency alerts feed (RSS):** road and incident alerts; stores type, road and town only.
- **HTML table with field mapping:** a page listing calls in a table. Name the column headers that hold the
  call type (required), time, location, town and county.
- **JSON with field mapping:** give the path to the list of items (for example `features`) and the dotted
  path to each field (for example `properties.event`).

Before resuming a new source: read its terms of use, record the terms page and the date, and run a test.
Pages that no column or path mapping can describe need a parser written in code; that arrives as an update
(`bash update.sh`).
