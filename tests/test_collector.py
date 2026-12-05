"""Collector tests with made-up pages. No real incident data is used anywhere."""
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from conftest import ORIGIN, TEST_ACTOR, admin_client, client, code_for, csrf_of

from app import config, settings
from app.settings_schema import BY_KEY
from app import sources as sources_mod
from app.collector import fetch, main as collector, parsers, pipeline, privacy
from app.collector.parsers import ET

NOW = datetime(2026, 12, 4, 21, 15, tzinfo=ET)

BOONE = """<html><body><h1>Active Calls for Service</h1><table><thead><tr><th>Time Reported</th><th>Incident</th>
<th>Street Name</th><th>Community</th><th>Cross Streets</th><th>Responding Agencies</th></tr></thead><tbody>
<tr><td>08:57 PM</td><td>Chest Pain</td><td>123 FAKE HOLLOW RD</td><td>LOW GAP</td><td>TEST ST (227.7 feet)</td><td>Boone County Ambulance Authority</td></tr>
<tr><td>09:01 PM</td><td>MVC w/ Injuries</td><td>4567 EXAMPLE BLVD</td><td>CITY OF MADISON</td><td></td><td>Madison Fire</td></tr>
<tr><td>09:05 PM</td><td>Traffic Stop</td><td>MAIN ST</td><td>CITY OF MADISON</td><td></td><td>Boone Sheriff</td></tr>
<tr><td>09:10 PM</td><td>Domestic</td><td>88 PRIVATE LN</td><td>DANVILLE</td><td></td><td>Boone Sheriff</td></tr>
</tbody></table></body></html>"""

METRO = """<html><body><h3>Active Traffic Calls</h3><table><tr><th></th><th>Time</th><th>Complaint</th><th>Address</th><th>Area</th></tr>
<tr><td>1</td><td>Dec 4, 2026 - 9:09pm</td><td>ACCIDENT w/INJURIES</td><td>54 I64W</td><td>CHARLESTON</td></tr></table>
<h3>Recent Alerts</h3><table><tr><th></th><th>Message</th><th>Date</th></tr>
<tr><td>1</td><td>Disabled vehicle on I64 East</td><td>Dec 4, 2026 - 7:05pm</td></tr></table>
<h3>Closed Traffic Calls</h3><table><tr><th></th><th>Time</th><th>Complaint</th><th>Address</th><th>Area</th></tr>
<tr><td>1</td><td>Dec 4, 2026 - 9:01pm</td><td>ACCIDENT</td><td>-1-2-3- EXAMPLE DR</td><td>CHARLESTON</td></tr></table>
<p>Call data last updated on Dec 4, 2026 at 9:15pm.</p></body></html>"""

WV511 = """<html><body><div class="ev"><b>WV-95 Vehicle Crash</b><br>Last Updated: 12/04/2026 07:03:51 PM<br>
County: Wood County<br>Description: Vehicle Crash on WV-95 (415 Example St).</div>
<div class="ev"><b>I-64 Roadway Construction</b><br>Last Updated: 12/04/2026 06:00:00 PM<br>County: Cabell County<br>
Description: Lane closures for paving.</div>
<div class="ev"><b>I-77 Vehicle Crash</b><br>Last Updated: 12/04/2026 08:30:00 PM<br>County: Kanawha County<br>
Description: Vehicle Crash at Mile Marker 98, call 304-555-0100 for info.</div></body></html>"""

NWS = json.dumps({"features": [
    {"properties": {"id": "urn:test:1", "event": "Flood Warning", "sent": "2026-12-04T20:00:00-05:00",
                    "ends": "2026-12-05T08:00:00-05:00", "senderName": "NWS Charleston WV",
                    "geocode": {"SAME": ["054039", "054005", "039167"]}}},
    {"properties": {"id": "urn:test:2", "event": "Hazardous Weather Outlook", "sent": "2026-12-04T20:00:00-05:00",
                    "geocode": {"SAME": ["054039"]}}},
    {"properties": {"id": "urn:test:3", "event": "Wind Advisory", "sent": "2026-12-04T20:00:00-05:00",
                    "geocode": {"SAME": ["042003"]}}}]})

LSR_LIST = json.dumps({"@graph": [{"id": "abcdef0123456789-test", "issuanceTime": "2026-12-04T20:30:00-05:00"}]})
LSR_TEXT = """PRELIMINARY LOCAL STORM REPORT
..TIME...   ...EVENT...      ...CITY LOCATION...     ...LAT.LON...
..DATE...   ....MAG....      ..COUNTY LOCATION..ST.. ...SOURCE....
            ..REMARKS..

0730 PM     Flash Flood      1 SW War                37.29N 81.69W
12/04/2026                   McDowell           WV   Emergency Mngr

            Creek out of banks covering an access road.

0745 PM     Tstm Wnd Dmg     2 N Example Town        39.10N 80.10W
12/04/2026                   Garrett            MD   Public
"""

IPAWS = json.dumps({"IpawsArchivedAlerts": [{
    "id": "test-alert-1", "sent": "2026-12-04T23:00:00.000Z",
    "info": [{"event": "Child Abduction Emergency", "senderName": "West Virginia State Police",
              "expires": "2026-12-05T11:00:00.000Z",
              "description": "Missing: Jane Example, age 9, blue coat, silver sedan plate TEST123",
              "area": [{"areaDesc": "Kanawha, WV", "geocode": [{"name": "SAME", "value": "054039"}]}]}]}]})

NEWS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Test News</title>
<item><title>Crews battle house fire in Nitro</title><link>https://news.example/fire</link>
<pubDate>Sat, 05 Dec 2026 01:30:00 +0000</pubDate><description>Firefighters responded to a blaze.</description></item>
<item><title>Man charged after crash in Beckley</title><link>https://news.example/charged</link>
<pubDate>Sat, 05 Dec 2026 01:30:00 +0000</pubDate><description>Court records show charges.</description></item>
<item><title>Missing juvenile located</title><link>https://news.example/located</link>
<pubDate>Sat, 05 Dec 2026 01:30:00 +0000</pubDate><description>Found safe.</description></item>
<item><title>John Example killed in crash on I-64 near Huntington</title><link>https://news.example/crash</link>
<pubDate>Sat, 05 Dec 2026 01:00:00 +0000</pubDate><description>A two-vehicle crash closed lanes.</description></item>
<item><title>Old fire story in Nitro</title><link>https://news.example/old</link>
<pubDate>Mon, 30 Nov 2026 01:00:00 +0000</pubDate><description>Fire.</description></item>
</channel></rss>"""

ALERTS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Alerts</title>
<item><title>Alert</title><description>Accident with injuries at 1234 Example Ave in Charleston, contact Officer Example 304-555-0199</description>
<pubDate>Sat, 05 Dec 2026 02:00:00 +0000</pubDate></item></channel></rss>"""


def run(source_type, text, more=None, **src):
    source = {"id": "t", "name": "Test source", "url": "https://x.example/", "source_type": source_type,
              "mapping": {}, "county": "", **src}
    parsed = parsers.TYPES[source_type][1](source, text, NOW, more=more)
    records, rejected, problems = pipeline.prepare(source, parsed)
    return parsed, records, rejected


def everything(records):
    """Every field that gets stored (the raw 'key' is only hashed into the report id, never stored)."""
    return " ".join(json.dumps({k: v for k, v in r.items() if k != "key"}, default=str) for r in records)


# ---------- parsers and privacy ----------
def test_boone_keeps_town_only_for_sensitive_calls_and_blocks_house_numbers():
    parsed, recs, _ = run("boone_cad", BOONE, county="Boone")
    by_type = {r["type"]: r for r in recs}
    assert parsed.found == 4 and parsed.lists_current
    assert "police" in by_type and by_type["police"]["summary"].startswith("Police call")  # domestic: generic label
    assert by_type["police"]["location_text"] == "" and by_type["medical"]["location_text"] == ""
    assert by_type["medical"]["summary"].startswith("Medical call") and "Chest" not in everything(recs)
    assert by_type["crash"]["location_text"] == "4500 block of Example Blvd"
    assert "Traffic stop" not in everything(recs)  # routine stops are left out
    for bad in ("123", "4567", "88 Private", "Fake Hollow"):
        assert bad not in everything(recs)


def test_metro911_active_closed_and_house_number_dashes():
    parsed, recs, _ = run("metro911_live", METRO, county="Kanawha")
    statuses = sorted(r["status"] for r in recs)
    assert statuses == ["active", "closed"]
    locs = {r["location_text"] for r in recs}
    assert "I-64 westbound near mile 54" in locs and "100 block of Example Dr" in locs


def test_wv511_text_blocks_skip_planned_work_and_drop_free_text():
    parsed, recs, _ = run("wv511", WV511)
    assert parsed.found == 3 and len(recs) == 2
    wood = next(r for r in recs if r["county"] == "Wood")
    assert wood["location_text"] == "WV-95, 400 block of Example St"
    assert "304-555" not in everything(recs) and "call" not in everything(recs).lower().replace("vehicle crash", "")
    assert any("near mile 98" in r["location_text"] for r in recs)


def test_nws_alerts_wv_counties_only_and_outlooks_skipped():
    parsed, recs, _ = run("nws_alerts", NWS)
    assert len(recs) == 1
    r = recs[0]
    assert r["counties"] == ["Kanawha", "Boone"] and r["priority"] == 3 and r["precision"] == "county"


def test_lsr_parses_wv_events_only():
    calls = []

    def more(url):
        calls.append(url)
        return LSR_LIST if "/locations/" in url else json.dumps({"productText": LSR_TEXT})

    parsed, recs, _ = run("nws_lsr", "{}", more=more, mapping={"offices": ["RLX"]})
    assert len(recs) == 1 and recs[0]["county"] == "McDowell" and recs[0]["priority"] == 2
    assert "Creek" not in everything(recs)  # remarks are not stored
    assert all(re.match(r"^https://api\.weather\.gov/products", u) for u in calls)


def test_ipaws_never_copies_alert_text():
    parsed, recs, _ = run("openfema_ipaws", IPAWS)
    assert len(recs) == 1 and recs[0]["type"] == "missing" and recs[0]["priority"] == 3
    text = everything(recs)
    for bad in ("Jane", "blue coat", "TEST123", "age 9"):
        assert bad not in text


def test_news_keeps_only_events_and_never_the_headline():
    parsed, recs, _ = run("rss_news", NEWS)
    assert parsed.found == 5
    assert sorted(r["type"] for r in recs) == ["crash", "fire"]
    text = everything(recs)
    assert "John" not in text and "charged" not in text.lower() and "located" not in text.lower()
    fire = next(r for r in recs if r["type"] == "fire")
    assert fire["county"] == "Kanawha" and fire["link"] == "https://news.example/fire"


def test_agency_alerts_store_no_free_text():
    parsed, recs, _ = run("rss_alerts", ALERTS, county="Kanawha")
    text = everything(recs)
    assert recs and "1234" not in text and "Officer" not in text and "555" not in text


def test_privacy_scan_catches_names_phones_and_house_numbers():
    base = {"type": "crash", "summary": "Crash reported.", "location_text": "", "town": "Nitro"}
    assert privacy.scan(base) == []
    assert "name" in privacy.scan({**base, "summary": "Deputy Example responded."})
    assert "phone" in privacy.scan({**base, "summary": "Call 304-555-0100."})
    assert "house-number" in privacy.scan({**base, "location_text": "123 Example Street"})
    assert "medical-detail" in privacy.scan({**base, "type": "medical", "summary": "Medical call: overdose"})


def test_bad_xml_is_refused_safely():
    bomb = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><rss><channel><item><title>&b;</title></item></channel></rss>'
    with pytest.raises(parsers.ParseError):
        run("rss_news", bomb)


def test_layout_change_is_a_clear_failure():
    with pytest.raises(parsers.ParseError):
        run("boone_cad", "<html><body>Maintenance</body></html>")
    with pytest.raises(parsers.ParseError):
        run("wv511", "<html><body>Something else</body></html>")


# ---------- merging and closing ----------
def test_reports_from_two_sources_merge_and_listed_sources_close():
    kan = {"id": "kanawha911", "source_type": "metro911_live", "county": "Kanawha", "name": "Metro"}
    wv = {"id": "wv511", "source_type": "wv511", "county": "", "name": "WV511"}
    p1, r1, _ = run("metro911_live", METRO, county="Kanawha")
    crash = [r for r in r1 if r["status"] == "active"]
    pipeline.store(kan, crash, True, NOW)
    other = dict(crash[0], key="wv511-key", location_text="I-64 near mile 54", status="active",
                 reported=NOW - timedelta(minutes=20))
    pipeline.store(wv, [other], True, NOW)
    conn = sqlite3.connect(config.INCIDENTS_DB)
    assert conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(DISTINCT incident_id) FROM reports").fetchone()[0] == 1
    # the next Metro 911 run no longer lists the call: its report closes; WV511 still has it open
    pipeline.store(kan, [], True, NOW + timedelta(minutes=5))
    rows = dict(conn.execute("SELECT source_id, status FROM reports").fetchall())
    assert rows == {"kanawha911": "closed", "wv511": "active"}
    assert conn.execute("SELECT status FROM incidents").fetchone()[0] == "active"
    pipeline.store(wv, [], True, NOW + timedelta(minutes=10))
    assert conn.execute("SELECT status FROM incidents").fetchone()[0] == "closed"


# ---------- fetch guards ----------
def test_fetch_refuses_internal_addresses_and_unlisted_hosts():
    for bad in ("10.1.2.3", "127.0.0.1", "169.254.169.254", "192.168.0.1", "::1", "::ffff:10.0.0.1", "100.64.0.1"):
        assert not fetch.address_allowed(bad)
    assert fetch.address_allowed("8.8.8.8")
    hosts = {"ok.example"}
    for url in ("https://evil.example/", "http://ok.example/", "https://8.8.8.8/", "https://ok.example:22/",
                "https://user:pw@ok.example/", "file:///etc/passwd"):
        with pytest.raises(fetch.FetchError):
            fetch.check_url(url, hosts, set())
    assert fetch.check_url("https://ok.example/a?b=1", hosts, set())[1] == "ok.example"
    assert fetch.check_url("http://ok.example/", hosts, {"ok.example"})[0] == "http"


# ---------- admin flows and the collector loop together ----------
def fake_fetch(pages):
    def _fetch(url, **kw):
        host = re.sub(r"^https?://([^/]+).*$", r"\1", url)
        if host not in kw["allowed_hosts"]:
            raise fetch.FetchError("not allowed")
        for prefix, body in pages.items():
            if url.startswith(prefix):
                return fetch.Response(url, 200, body.encode(), "text/html; charset=utf-8")
        raise fetch.FetchError(f"no fake page for {url}")
    return _fetch


def test_built_ins_arrive_paused_and_need_a_passing_test(monkeypatch):
    c, acct, secret = admin_client()
    srcs = {s["id"]: s for s in sources_mod.list_sources()}
    assert "boone911" in srcs and all(s["state"] == "paused" for s in srcs.values())
    settings.change("fetch_contact", "monitor@example.org", TEST_ACTOR)
    page = c.get("/admin/sources/boone911")
    assert page.status_code == 200
    r = c.post("/admin/sources/boone911/resume", data={"csrf": csrf_of(page.text)}, headers=ORIGIN)
    assert r.status_code == 400 and "test" in r.text.lower()
    # ask for a test; the collector runs it with a fake page
    r = c.post("/admin/sources/boone911/test", data={"csrf": csrf_of(page.text)}, headers=ORIGIN, follow_redirects=False)
    req = re.search(r"test=([0-9a-f]{32})", r.headers["location"]).group(1)
    monkeypatch.setattr(fetch, "fetch", fake_fetch({"https://booneema.github.io/CAD/": BOONE}))
    collector.loop_once({})
    page = c.get(f"/admin/sources/boone911?test={req}")
    assert "Passed" in page.text and "4500 block of Example Blvd" in page.text
    assert sqlite3.connect(config.INCIDENTS_DB).execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 0  # test stores nothing
    r = c.post("/admin/sources/boone911/resume", data={"csrf": csrf_of(page.text)}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303
    collector.loop_once({})
    feed = c.get("/list").text
    assert "Traffic crash" in feed and "Medical call" in feed and "4567" not in feed
    api = c.get("/api/incidents").json()
    assert {i["type"] for i in api["incidents"]} >= {"crash", "medical"}
    assert "4567" not in json.dumps(api)
    cov = c.get("/coverage").text
    assert "Boone County 911" in cov
    assert c.get("/feed.csv").status_code == 200


def test_adding_a_source_needs_mfa_and_refuses_internal_or_plain_http(monkeypatch):
    c, acct, secret = admin_client()
    page = c.get("/admin/sources")
    token = csrf_of(page.text)
    base = {"csrf": token, "name": "County log", "url": "https://county.example/calls", "source_type": "html_table",
            "county": "Marion", "interval_min": "10", "map_type_field": "Call Type", "map_time_field": "Time"}
    assert c.post("/admin/sources/add", data=base, headers=ORIGIN).status_code == 400  # no MFA code
    for url in ("https://10.0.0.5/x", "https://localhost/x", "http://county.example/x", "https://printer.lan/x"):
        r = c.post("/admin/sources/add", data={**base, "url": url, "mfa_code": code_for(secret, 1)}, headers=ORIGIN)
        assert r.status_code == 400, url
    conn = sqlite3.connect(config.ACCOUNTS_DB)  # the refused attempts used up the current codes
    conn.execute("UPDATE mfa SET last_step = 0")
    conn.commit()
    r = c.post("/admin/sources/add", data={**base, "url": "http://county.example/x", "allow_http": "1",
                                           "mfa_code": code_for(secret)}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303
    sid = r.headers["location"].split("/")[3].split("?")[0]
    s = sources_mod.get(sid)
    assert s["state"] == "paused" and s["mapping"]["type_field"] == "Call Type"


def test_guests_see_the_feed_but_not_admin_or_csv():
    from app import netaccess
    netaccess.add("Floor", "10.20.30.0/24", "", False, TEST_ACTOR)
    g = client("10.20.30.9")
    assert g.get("/").status_code == 200
    assert g.get("/coverage").status_code == 200
    assert g.get("/feed.csv", follow_redirects=False).headers["location"] == "/signin"
    assert g.get("/admin/sources", follow_redirects=False).headers["location"] == "/signin"


# ---------- regressions from the security review ----------
def test_names_between_road_and_mile_marker_are_not_kept():
    feed = ALERTS.replace("Accident with injuries at 1234 Example Ave in Charleston, contact Officer Example 304-555-0199",
                          "Crash on I-64 involving Jane Doe of Elkview at mile marker 95")
    parsed, recs, _ = run("rss_alerts", feed, county="Kanawha")
    assert recs and recs[0]["location_text"] == "I-64 near mile 95"
    assert "Jane" not in everything(recs)


def test_unknown_towns_and_label_words_from_generic_sources_are_dropped():
    page = ("<table><tr><th>Call Type</th><th>Town</th><th>Address</th></tr>"
            "<tr><td>ATL JOHN DOE</td><td>Jane Roe</td><td>12 Example Rd</td></tr>"
            "<tr><td>Vehicle accident</td><td>Fairmont</td><td>300 Example Ave</td></tr></table>")
    parsed, recs, _ = run("html_table", page, county="Marion",
                          mapping={"type_field": "Call Type", "town_field": "Town", "location_field": "Address"})
    text = everything(recs).lower()
    assert "john" not in text and "jane" not in text and "roe" not in text
    assert any(r["town"] == "FAIRMONT" for r in recs)


def test_wv511_drops_parenthesised_text_that_isnt_an_address():
    page = WV511.replace("(415 Example St)", "(reported by Jane Doe)")
    parsed, recs, _ = run("wv511", page)
    assert "Jane" not in everything(recs)


def test_guests_dont_see_item_links_but_signed_in_users_do():
    from app import netaccess
    with sqlite3.connect(config.INCIDENTS_DB) as conn:
        conn.execute("INSERT INTO incidents (id, type, priority, status, summary, precision, time_reported, first_seen,"
                     " last_seen, primary_report, updated_at, county) VALUES (1, 'fire', 2, 'active', 'Fire', 'county',"
                     " '2026-12-05T01:00:00+00:00', '2026-12-05T01:00:00+00:00', '2026-12-05T01:00:00+00:00', 'r1',"
                     " '2026-12-05T01:00:00+00:00', 'Kanawha')")
        conn.execute("INSERT INTO reports (id, source_id, incident_id, type, priority, status, summary, precision,"
                     " time_reported, first_seen, last_seen, link, county) VALUES ('r1', 'metronews', 1, 'fire', 2, 'active',"
                     " 'Fire', 'county', '2026-12-05T01:00:00+00:00', '2026-12-05T01:00:00+00:00',"
                     " '2026-12-05T01:00:00+00:00', 'https://news.example/2026/jane-doe-house-fire', 'Kanawha')")
    netaccess.add("Floor", "10.20.30.0/24", "", False, TEST_ACTOR)
    assert "jane-doe" not in client("10.20.30.9").get("/incident/1").text
    c, acct, secret = admin_client()
    assert "jane-doe" in c.get("/incident/1").text
    assert client("10.20.30.9").get("/incident/" + "9" * 5000).status_code == 404


def test_a_test_counts_only_for_the_configuration_requested(monkeypatch):
    c, acct, secret = admin_client()
    settings.change("fetch_contact", "monitor@example.org", TEST_ACTOR)
    page = c.get("/admin/sources/boone911")
    r = c.post("/admin/sources/boone911/test", data={"csrf": csrf_of(page.text)}, headers=ORIGIN, follow_redirects=False)
    req = re.search(r"test=([0-9a-f]{32})", r.headers["location"]).group(1)
    monkeypatch.setattr(fetch, "fetch", fake_fetch({"https://booneema.github.io/CAD/": BOONE}))
    collector.loop_once({})
    # a compromised collector rewrites the result: wrong fingerprint and a far-future time
    with sqlite3.connect(config.INCIDENTS_DB) as conn:
        conn.execute("UPDATE test_results SET fingerprint = 'forged', finished_at = '2099-01-01T00:00:00+00:00'")
    c.get(f"/admin/sources/boone911?test={req}")
    assert sources_mod.get("boone911")["last_test_ok_at"] is None
    with sqlite3.connect(config.INCIDENTS_DB) as conn:
        conn.execute("UPDATE test_results SET fingerprint = ?, finished_at = '2099-01-01T00:00:00+00:00'",
                     (sources_mod.fingerprint(sources_mod.get("boone911")),))
    c.get(f"/admin/sources/boone911?test={req}")
    assert sources_mod.get("boone911")["last_test_ok_at"] is None


def test_source_address_rules_match_the_collector():
    for bad in ("https://8.8.8.8/x", "https://example.org:22/x", "https://example.org./x", "https://a.localdomain/x"):
        with pytest.raises(ValueError):
            sources_mod.check_url(bad, False)
    assert sources_mod.check_url("https://example.org:8443/x", False)
    with pytest.raises(ValueError):
        sources_mod.check_mapping("html_table", "[]")
    with pytest.raises(fetch.FetchError):
        fetch.check_url("https://ok.example:99999/", {"ok.example"}, set())


def test_editing_storm_reports_keeps_its_offices():
    old = sources_mod.get("nwslsr")
    form = {k: old[k] for k in ("name", "url", "source_type", "county", "interval_min", "terms_url",
                                "terms_checked_on", "attribution")}
    form["interval_min"] = "20"
    paused = sources_mod.edit("nwslsr", form, TEST_ACTOR)
    assert not paused and sources_mod.get("nwslsr")["mapping"] == old["mapping"]


def test_parse_errors_carry_no_page_text():
    with pytest.raises(parsers.ParseError) as exc:
        parsers.parse_local("123 Example Street Jane Doe")
    assert "Example" not in str(exc.value)


def test_map_page_and_api_access():
    from app import netaccess
    c, acct, secret = admin_client()
    page = c.get("/")
    assert page.status_code == 200 and 'id="map"' in page.text and "/static/map.js" in page.text
    csp = page.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp
    assert client("10.50.0.1").get("/api/incidents").status_code == 401  # anonymous, not on a permitted network
    netaccess.add("Floor", "10.20.30.0/24", "", False, TEST_ACTOR)
    g = client("10.20.30.9")
    assert g.get("/").status_code == 200 and g.get("/api/incidents").status_code == 200
    for f in ("/static/geo/counties.json", "/static/geo/interstates.json", "/static/vendor/leaflet/leaflet.js",
              "/static/map.js", "/static/map.css"):
        assert c.get(f).status_code == 200, f


def test_tile_server_setting_widens_csp_for_that_host_only():
    from app.web import main as web
    settings.change("map_tile_url", "https://tiles.example.org/{z}/{x}/{y}.png", TEST_ACTOR)
    web._csp_cache["at"] = 0
    csp = web.content_security_policy()
    assert "img-src 'self' data: https://tiles.example.org;" in csp
    settings.change("map_tile_url", "", TEST_ACTOR)
    web._csp_cache["at"] = 0
    assert "tiles.example.org" not in web.content_security_policy()


def test_map_js_never_builds_html_from_data():
    """Only fixed icon artwork may be parsed as markup; everything else goes through textContent."""
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app/web/static/map.js").read_text()
    assert js.count("innerHTML") == 1 and "svg.innerHTML = '<circle" in js
    assert "insertAdjacentHTML" not in js and "outerHTML" not in js and "document.write" not in js


def test_tile_csp_handles_subdomains_and_ports_and_refuses_odd_hosts():
    from app.web import main as web
    assert web.tile_source("https://{s}.tile.example.org/{z}/{x}/{y}.png") == " https://*.tile.example.org"
    assert web.tile_source("https://tiles.example.org:8443/{z}/{x}/{y}.png") == " https://tiles.example.org:8443"
    for bad in ("https://user@tiles.example.org/{z}.png", "https://tiles.example.org;script-src/{z}.png",
                "http://tiles.example.org/{z}.png", "https://tiles example.org/{z}.png",
                "https://{s}.com/{z}/{x}/{y}.png", "https://tiles.example.org:99999/{z}.png"):
        with pytest.raises(ValueError):
            BY_KEY["map_tile_url"].validate(bad)
    settings.change("map_tile_url", "https://{s}.tile.example.org/{z}/{x}/{y}.png", TEST_ACTOR)
    settings.change("map_tile_attribution", "Example <b>Maps</b>", TEST_ACTOR)
    web.reset_csp_cache()
    assert "https://*.tile.example.org" in web.content_security_policy()
    c, acct, secret = admin_client()
    page = c.get("/").text
    assert 'data-credit="Example &lt;b&gt;Maps&lt;/b&gt;"' in page
    settings.change("map_tile_url", "", TEST_ACTOR)
    settings.change("map_tile_attribution", "", TEST_ACTOR)
    web.reset_csp_cache()


def test_map_polling_does_not_keep_an_idle_session_alive():
    c, acct, secret = admin_client()
    conn = sqlite3.connect(config.ACCOUNTS_DB)
    conn.execute("UPDATE sessions SET last_seen = '2000-01-01T00:00:00+00:00'")
    conn.commit()
    c.get("/api/incidents")  # expired by idle time either way; it must not have been refreshed
    seen = [r[0] for r in conn.execute("SELECT last_seen FROM sessions")]
    assert all(v == "2000-01-01T00:00:00+00:00" for v in seen)


def test_map_api_hides_street_for_medical_and_lists_only_used_sources(monkeypatch):
    c, acct, secret = admin_client()
    settings.change("fetch_contact", "monitor@example.org", TEST_ACTOR)
    monkeypatch.setattr(fetch, "fetch", fake_fetch({"https://booneema.github.io/CAD/": BOONE}))
    db_conn = sqlite3.connect(config.CONFIG_DB)
    db_conn.execute("UPDATE sources SET state = 'active' WHERE id = 'boone911'")
    db_conn.commit()
    settings.publish_snapshot()
    collector.loop_once({})
    api = c.get("/api/incidents").json()
    med = [i for i in api["incidents"] if i["type"] == "medical"]
    assert med and all(i["location_text"] == "" for i in med)
    used = {r["source_id"] for i in api["incidents"] for r in i["reports"]}
    assert set(api["sources"]) == used and api["data_error"] is False
