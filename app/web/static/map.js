/* Map & Feed. Polls /api/incidents and updates the map and feed in place (no page reload, so zoom, pan and
   open pop-ups survive). Ported from the hosted WV Incident Monitor.

   Safety rule for this file: data from the server is only ever inserted as text (el() sets textContent) or
   as attribute values. The only markup parsed from strings is the fixed icon artwork below, which contains
   no data. */
(function () {
  "use strict";

  const app = document.getElementById("app");
  if (!app || !window.L) return;

  const TYPES = [["violent", "Violent incident"], ["police", "Police activity"], ["fire", "Fire"], ["medical", "Medical call"],
    ["crash", "Traffic crash"], ["closure", "Road closure or hazard"], ["hazmat", "Hazardous materials"],
    ["weather", "Weather alert"], ["missing", "Missing person alert"], ["other", "Other incident"]];
  const TYPE_NAME = Object.fromEntries(TYPES);
  const GLYPH = {
    violent: '<path d="M16 7v4M16 21v4M7 16h4M21 16h4" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/><circle cx="16" cy="16" r="5.2" fill="none" stroke="#fff" stroke-width="2"/>',
    police: '<path d="M16 7.5l6.5 2.6v5.1c0 4.1-2.8 7.2-6.5 8.8-3.7-1.6-6.5-4.7-6.5-8.8v-5.1z" fill="#fff"/>',
    fire: '<path d="M16 7c1 3.4 5.6 5.4 5.6 10.2A5.6 5.6 0 0 1 10.4 17c0-2 1-3.5 2.2-4.6.1 1.8.9 2.9 2 3.3-.5-3 .1-6.1 1.4-8.7z" fill="#fff"/>',
    medical: '<path d="M13.8 8.5h4.4v5.3h5.3v4.4h-5.3v5.3h-4.4v-5.3H8.5v-4.4h5.3z" fill="#fff"/>',
    crash: '<path d="M9 18.5l1.6-4.6c.3-.8 1-1.4 1.9-1.4h7c.9 0 1.6.6 1.9 1.4l1.6 4.6v4h-2.3v-1.6h-9.4v1.6H9z" fill="#fff"/><circle class="cut" cx="12" cy="19" r="1.2"/><circle class="cut" cx="20" cy="19" r="1.2"/>',
    closure: '<rect x="8" y="12" width="16" height="6" rx="1" fill="#fff"/><path class="cutline" d="M11 12l3 6M16 12l3 6M21 12l2 4" stroke-width="1.8"/><path d="M10 18v5M22 18v5" stroke="#fff" stroke-width="2"/>',
    hazmat: '<path d="M16 7.5l8.5 8.5-8.5 8.5-8.5-8.5z" fill="#fff"/><path class="cutline" d="M16 12v5" stroke-width="2.2" stroke-linecap="round"/><circle class="cut" cx="16" cy="19.6" r="1.3"/>',
    weather: '<path d="M11.5 20.5a3.5 3.5 0 0 1-.3-7 5 5 0 0 1 9.6-1.2 4 4 0 0 1 .7 8.2z" fill="#fff"/><path d="M16.5 19l-2 4h2.6l-1.6 3.4" stroke="#fff" stroke-width="1.6" fill="none" stroke-linejoin="round"/>',
    missing: '<circle cx="16" cy="11.5" r="3.4" fill="#fff"/><path d="M9.8 23.5c.6-4 3-6 6.2-6s5.6 2 6.2 6z" fill="#fff"/>',
    other: '<circle cx="16" cy="16" r="4" fill="#fff"/>'
  };
  const SVGNS = "http://www.w3.org/2000/svg";

  // ---------- small helpers ----------
  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else n.setAttribute(k, v === true ? "" : String(v));
    }
    for (const k of kids) if (k != null && k !== false) n.append(k instanceof Node ? k : String(k));
    return n;
  }
  function icon(type) {
    const t = GLYPH[type] ? type : "other";
    const svg = document.createElementNS(SVGNS, "svg");
    svg.setAttribute("viewBox", "0 0 32 32");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "tico t-" + t);
    // fixed artwork only: no data is ever part of this string
    svg.innerHTML = '<circle class="disc" cx="16" cy="16" r="14.5" stroke-width="1.5"/>' + GLYPH[t];
    return svg;
  }
  function store(k, v) {
    try {
      if (v === undefined) return JSON.parse(localStorage.getItem(k));
      localStorage.setItem(k, JSON.stringify(v));
    } catch (e) { return null; }
  }
  const tz = { timeZone: "America/New_York" };
  const fmtTime = new Intl.DateTimeFormat("en-US", { ...tz, hour: "numeric", minute: "2-digit" });
  const fmtDay = new Intl.DateTimeFormat("en-US", { ...tz, month: "short", day: "numeric" });
  const fmtFull = new Intl.DateTimeFormat("en-US", { ...tz, month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  function when(iso) {
    if (!iso) return "—";
    const d = new Date(iso), mins = Math.round((Date.now() - d) / 60000);
    const same = fmtDay.format(d) === fmtDay.format(new Date());
    const rel = mins < 1 ? "just now" : mins < 60 ? mins + " min ago" : mins < 1440 ? Math.round(mins / 60) + " h ago" : Math.round(mins / 1440) + " d ago";
    return (same ? fmtTime.format(d) : fmtFull.format(d)) + " · " + rel;
  }
  const reduceMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---------- state ----------
  const signedIn = app.dataset.signedIn === "1";
  const saved = store("im-filters") || {};
  const state = {
    incidents: new Map(), sources: {}, settings: { refresh_seconds: 60, live_max_age_min: 10, alert_min_priority: 3, wall_cycle_seconds: 30 },
    meta: {}, selected: null, seen: null,
    f: { h: [1, 3, 12, 24, 168].includes(saved.h) ? saved.h : 24, county: typeof saved.county === "string" ? saved.county : "",
         source: typeof saved.source === "string" ? saved.source : "", prio: [1, 2, 3].includes(saved.prio) ? saved.prio : 1,
         types: Array.isArray(saved.types) ? saved.types.filter(t => TYPE_NAME[t]) : TYPES.map(t => t[0]) }
  };
  const saveFilters = () => store("im-filters", state.f);

  // ---------- map ----------
  const map = L.map("map", { zoomControl: true, attributionControl: !!app.dataset.tiles, minZoom: 6, maxZoom: 15, zoomSnap: 0.25 });
  if (app.dataset.tiles) {
    if (map.attributionControl) map.attributionControl.setPrefix(false);
    // the credit is plain text from the settings; escape it because Leaflet treats attribution as HTML
    const credit = (app.dataset.credit || "").replace(/[&<>"']/g, ch => "&#" + ch.charCodeAt(0) + ";");
    L.tileLayer(app.dataset.tiles, { maxZoom: 15, opacity: 0.55, attribution: credit,
                                     referrerPolicy: "strict-origin-when-cross-origin" }).addTo(map);
    document.body.classList.add("tiles");
  }
  let countyLayer = null, STATE_BOUNDS = L.latLngBounds([37.2, -82.65], [40.64, -77.72]);
  map.fitBounds(STATE_BOUNDS, { padding: [10, 10] });
  map.createPane("roads"); map.getPane("roads").style.zIndex = 450; map.getPane("roads").style.pointerEvents = "none";
  const labels = L.layerGroup().addTo(map);
  const routeLabels = L.layerGroup().addTo(map);

  fetch("/static/geo/counties.json").then(r => r.json()).then(geo => {
    countyLayer = L.geoJSON(geo, {
      style: () => ({ className: "county", weight: 1, fillOpacity: 1 }),
      onEachFeature: (f, layer) => {
        // county names come from the bundled outline file, not from collected data
        L.tooltip({ permanent: true, direction: "center", className: "county-label", interactive: false })
          .setLatLng(layer.getBounds().getCenter()).setContent(el("span", {}, f.properties.name)).addTo(labels);
      }
    }).addTo(map);
    countyLayer.bringToBack();
    STATE_BOUNDS = countyLayer.getBounds();
    map.fitBounds(STATE_BOUNDS, { padding: [10, 10] });
    map.setMaxBounds(STATE_BOUNDS.pad(0.6));
    if (state.f.county) zoomToCounty(state.f.county);
    syncLabels();
  }).catch(() => {});
  fetch("/static/geo/interstates.json").then(r => r.json()).then(geo => {
    L.geoJSON(geo, { pane: "roads", interactive: false, style: () => ({ className: "road-case", weight: 4.5, lineCap: "round", lineJoin: "round" }) }).addTo(map);
    L.geoJSON(geo, { pane: "roads", interactive: false, style: () => ({ className: "road", weight: 2, lineCap: "round", lineJoin: "round" }) }).addTo(map);
    for (const f of geo.features) {
      const segs = f.geometry.coordinates.filter(s => s.length >= 6).sort((a, b) => b.length - a.length);
      segs.forEach((seg, i) => {
        const mid = seg[Math.floor(seg.length / 2)];
        L.tooltip({ permanent: true, direction: "center", className: "route-label " + (i ? "extra" : "main"), interactive: false, pane: "roads" })
          .setLatLng([mid[1], mid[0]]).setContent(el("span", {}, f.properties.route)).addTo(routeLabels);
      });
    }
    syncLabels();
  }).catch(() => {});
  function syncLabels() {
    const z = map.getZoom(), m = document.getElementById("map");
    m.classList.toggle("far", z < 8);
    m.classList.toggle("z-county", z >= 7.5);
    m.classList.toggle("z-route", z >= 7);
    m.classList.toggle("z-route2", z >= 9);
  }
  map.on("zoomend", syncLabels);
  function zoomToCounty(name) {
    if (!countyLayer) return;
    const layer = countyLayer.getLayers().find(l => l.feature.properties.name === name);
    if (layer) map.flyToBounds(layer.getBounds(), { padding: [20, 20], duration: reduceMotion() ? 0 : 0.8 });
  }
  const markerLayer = L.layerGroup().addTo(map);
  const markers = new Map();

  // ---------- filtering ----------
  function passes(d) {
    const f = state.f;
    // open incidents always show; closed ones only inside the chosen time window
    if (d.status !== "active" && Date.now() - new Date(d.time_reported) > f.h * 3600e3) return false;
    if (f.county && d.county !== f.county && !(d.counties || []).includes(f.county)) return false;
    if (f.prio > 1 && d.priority < f.prio) return false;
    if (!f.types.includes(d.type)) return false;
    if (f.source && !(d.reports || []).some(r => r.source_id === f.source)) return false;
    return true;
  }
  function visible() {
    return [...state.incidents.values()].filter(passes)
      .sort((a, b) => (b.status === "active") - (a.status === "active") || new Date(b.time_reported) - new Date(a.time_reported));
  }

  // ---------- cards and markers ----------
  const PREC = { town: "Town centre (approximate)", county: "County centre (approximate)", none: "Not mapped" };
  function sourceName(id) { return (state.sources[id] && state.sources[id].name) || id; }
  function placeText(d) {
    const where = d.town ? d.town + ", " + d.county + " County" : d.county + " County";
    return d.location_text && !d.sensitive && d.type !== "medical" ? d.location_text + " · " + where : where;
  }
  function card(d) {
    const head = el("h3", {}, icon(d.type), el("span", {}, TYPE_NAME[d.type] || d.type_label),
      el("span", { class: "pill p" + d.priority }, "P" + d.priority));
    const dl = el("dl", {},
      el("dt", {}, "Where"), el("dd", {}, placeText(d)),
      el("dt", {}, "Reported"), el("dd", {}, when(d.time_reported)),
      el("dt", {}, "Status"), el("dd", {}, d.status === "active" ? "Active" : "Closed"),
      el("dt", {}, "Mapped at"), el("dd", {}, PREC[d.precision] || d.precision));
    let note = null;
    if (d.type === "medical") note = "Medical calls are shown at town level only, with no medical details.";
    else if (d.sensitive) note = "Shown at town level with a general label to protect the people involved.";
    const srcs = el("div", { class: "srcs" }, el("span", { class: "muted" },
      d.reports.length > 1 ? "Reported by " + d.reports.length + " sources" : "Source"));
    for (const r of d.reports) {
      const s = state.sources[r.source_id];
      const href = r.link || (s && s.url) || "";
      const safe = /^https?:\/\//i.test(href) ? href : "";
      srcs.append(el("div", {}, safe ? el("a", { href: safe, target: "_blank", rel: "noopener noreferrer" }, sourceName(r.source_id))
        : sourceName(r.source_id), el("span", { class: "muted" }, " · " + fmtTime.format(new Date(r.time_reported)))));
    }
    return el("div", { class: "card" }, head, el("div", { class: "sum" }, d.summary), dl,
      note && el("div", { class: "note" }, note), srcs,
      el("a", { class: "more", href: "/incident/" + encodeURIComponent(d.id) }, "Full details"));
  }
  function markerNode(d) {
    const n = el("div", { class: ["mk", "t-" + d.type, d.priority === 3 && d.status === "active" ? "p3" : "",
      d.status === "active" ? "" : "closed", d.precision === "town" || d.precision === "county" ? "approx " + d.precision : ""].join(" "),
      title: d.precision === "town" || d.precision === "county" ? "Approximate location: " + d.precision + " centre" : "" }, icon(d.type));
    if (d.reports.length > 1) n.append(el("span", { class: "cnt" }, d.reports.length));
    return n;
  }
  function renderMap(list) {
    const keep = new Set(list.map(d => d.id));
    for (const [id, m] of markers) if (!keep.has(id)) { markerLayer.removeLayer(m.marker); markers.delete(id); }
    const stacks = {};
    for (const d of [...list].reverse()) {
      if (d.lat == null || d.lon == null) continue;
      const key = d.lat.toFixed(3) + "," + d.lon.toFixed(3);
      const n = stacks[key] = (stacks[key] || 0) + 1;
      const ang = n * 2.399, rr = n === 1 ? 0 : 0.0016 * Math.sqrt(n);
      const ll = [d.lat + rr * Math.sin(ang), d.lon + rr * Math.cos(ang) * 1.3];
      const sig = [d.type, d.priority, d.status, d.lat, d.lon, d.reports.length, n, d.summary, d.last_seen].join("|");
      const old = markers.get(d.id);
      if (old && old.sig === sig) continue;
      const wasOpen = old && old.marker.isPopupOpen();
      if (old) markerLayer.removeLayer(old.marker);
      const marker = L.marker(ll, {
        icon: L.divIcon({ html: markerNode(d), className: "mkwrap", iconSize: [28, 28], iconAnchor: [14, 14], popupAnchor: [0, -12] }),
        keyboard: true, title: (TYPE_NAME[d.type] || d.type) + " — " + (d.town || d.county + " County"),
        zIndexOffset: d.status === "active" ? d.priority * 100 : 0
      }).bindPopup(() => card(d), { maxWidth: 320, autoPanPadding: [30, 30] }).on("click", () => select(d.id, false));
      marker.addTo(markerLayer);
      markers.set(d.id, { marker, sig });
      if (wasOpen) marker.openPopup();
    }
  }
  function renderFeed(list) {
    const ol = document.getElementById("items");
    document.getElementById("feedcount").textContent = list.length + " shown";
    ol.replaceChildren();
    if (!state.incidents.size) {
      const why = state.meta.blocked ? state.meta.blocked
        : state.meta.newest_success ? "Nothing has been reported in the last " + state.settings.incident_retention_days + " days."
        : "Nothing has been collected yet. Sources start paused: an admin tests and resumes each one on Admin > Sources.";
      ol.append(el("li", { class: "empty" }, el("strong", {}, "No incidents to show"), why));
      return;
    }
    if (!list.length) {
      ol.append(el("li", { class: "empty" }, el("strong", {}, "No incidents match these filters"),
        "Widen the time window or clear a filter."));
      return;
    }
    for (const d of list.slice(0, 400)) {
      const meta = el("div", { class: "meta" });
      if (d.priority >= 2) meta.append(el("span", { class: "pill p" + d.priority }, "P" + d.priority));
      if (d.status === "active") meta.append(el("span", { class: "pill active" }, "Active"));
      if (d.precision === "town" || d.precision === "county") meta.append(el("span", { class: "pill approx", title: "Location is approximate" }, d.precision === "county" ? "County area" : "Town area"));
      meta.append(el("span", {}, sourceName(d.reports[0] ? d.reports[0].source_id : "") + (d.reports.length > 1 ? " +" + (d.reports.length - 1) : "")));
      ol.append(el("li", { class: "item" + (d.priority === 3 && d.status === "active" ? " p3" : "") + (state.selected === d.id ? " sel" : "") + (d.status === "active" ? "" : " closed"),
        "data-id": d.id, tabindex: "0" },
        el("div", { class: "ic" }, icon(d.type)),
        el("div", {}, el("div", { class: "row1" }, el("span", { class: "ttl" }, TYPE_NAME[d.type] || d.type_label), el("span", { class: "when" }, when(d.time_reported))),
          el("div", { class: "place" }, placeText(d)), meta)));
    }
  }
  function render() {
    const list = visible();
    renderMap(list);
    renderFeed(list);
  }
  function select(id, fly = true) {
    const d = state.incidents.get(id);
    if (!d) return;
    state.selected = id;
    const m = markers.get(id);
    if (fly && d.lat != null) {
      const z = d.precision === "town" ? 10.5 : 9;
      map.flyTo([d.lat, d.lon], z, { duration: reduceMotion() ? 0 : 0.8 });
      map.once("moveend", () => { const mm = markers.get(id); if (mm) mm.marker.openPopup(); });
    } else if (m) m.marker.openPopup();
    document.querySelectorAll(".item.sel").forEach(x => x.classList.remove("sel"));
    const li = [...document.querySelectorAll(".item")].find(x => x.dataset.id === String(id));
    if (li) { li.classList.add("sel"); li.scrollIntoView({ block: "nearest" }); }
  }
  const items = document.getElementById("items");
  items.addEventListener("click", e => { const li = e.target.closest(".item"); if (li) select(Number(li.dataset.id)); });
  items.addEventListener("keydown", e => { if (e.key === "Enter") { const li = e.target.closest(".item"); if (li) select(Number(li.dataset.id)); } });

  // ---------- filters ----------
  function pressed(group, attr, val) {
    group.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(Number(b.dataset[attr]) === val)));
  }
  const segW = document.getElementById("f-window"), segP = document.getElementById("f-prio");
  pressed(segW, "h", state.f.h); pressed(segP, "p", state.f.prio);
  segW.addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; state.f.h = Number(b.dataset.h); pressed(segW, "h", state.f.h); saveFilters(); render(); });
  segP.addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; state.f.prio = Number(b.dataset.p); pressed(segP, "p", state.f.prio); saveFilters(); render(); });
  const fc = document.getElementById("f-county"), fs = document.getElementById("f-source");
  fc.value = state.f.county; fs.value = state.f.source;
  if (fc.value !== state.f.county) state.f.county = "";
  if (fs.value !== state.f.source) state.f.source = "";
  fc.addEventListener("change", () => { state.f.county = fc.value; saveFilters(); render(); if (fc.value) zoomToCounty(fc.value); else map.flyToBounds(STATE_BOUNDS); });
  fs.addEventListener("change", () => { state.f.source = fs.value; saveFilters(); render(); });
  const chips = document.getElementById("f-types");
  chips.querySelectorAll(".chip").forEach(b => {
    b.querySelector("[data-icon]").replaceWith(icon(b.dataset.t));
    b.setAttribute("aria-pressed", String(state.f.types.includes(b.dataset.t)));
  });
  chips.addEventListener("click", e => {
    const b = e.target.closest(".chip"); if (!b) return;
    const t = b.dataset.t, on = state.f.types.includes(t);
    state.f.types = on ? state.f.types.filter(x => x !== t) : [...state.f.types, t];
    b.setAttribute("aria-pressed", String(!on)); saveFilters(); render();
  });
  const ft = document.getElementById("filtertoggle");
  ft.addEventListener("click", () => { const on = document.body.classList.toggle("showfilters"); ft.setAttribute("aria-expanded", String(on)); });

  // ---------- alerts ----------
  let audioOn = false, actx = null;
  document.addEventListener("click", () => { audioOn = true; }, { once: true });
  function chime(p) {
    if (!audioOn) return;
    try {
      actx = actx || new AudioContext();
      const o = actx.createOscillator(), g = actx.createGain();
      o.frequency.value = p === 3 ? 880 : 660;
      g.gain.setValueAtTime(0.0001, actx.currentTime);
      g.gain.exponentialRampToValueAtTime(0.15, actx.currentTime + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, actx.currentTime + 0.5);
      o.connect(g).connect(actx.destination); o.start(); o.stop(actx.currentTime + 0.55);
    } catch (e) { /* no audio available */ }
  }
  function toast(d) {
    const box = document.getElementById("toasts");
    const x = el("button", { class: "x", type: "button", "aria-label": "Dismiss" }, "×");
    const t = el("div", { class: "toast" + (d.priority === 3 ? " p3" : ""), role: "alert" },
      el("div", { class: "ic" }, icon(d.type)),
      el("div", {}, el("div", { class: "k" }, "New priority " + d.priority + " · " + d.county + " County"),
        el("div", {}, el("b", {}, TYPE_NAME[d.type] || d.type_label), " — " + (d.town || d.county + " County")),
        el("div", { class: "muted" }, when(d.time_reported))), x);
    t.addEventListener("click", e => { if (e.target === x) { t.remove(); return; } select(d.id); t.remove(); });
    box.prepend(t);
    while (box.children.length > 4) box.lastChild.remove();
    setTimeout(() => t.remove(), 45000);
    chime(d.priority);
  }

  // ---------- freshness ----------
  function renderFreshness() {
    const b = document.getElementById("freshness"), m = state.meta;
    const blocked = document.getElementById("blocked");
    blocked.hidden = !m.blocked; blocked.textContent = m.blocked || "";
    if (m.data_error) { b.textContent = "Can't read the incident data; showing the last good copy"; b.className = "badge bad"; return; }
    if (!m.newest_success) { b.textContent = "No data collected yet"; b.className = "badge"; return; }
    const age = Math.round((Date.now() - new Date(m.newest_success)) / 60000);
    const live = age < state.settings.live_max_age_min;
    b.textContent = live ? "Live · updated " + (age < 1 ? "just now" : age + " min ago") : "Updated " + age + " min ago";
    b.className = "badge" + (live ? " good" : "");
  }
  setInterval(() => {
    const c = document.getElementById("clock");
    if (c) c.textContent = fmtFull.format(new Date()) + " ET";
  }, 1000);
  setInterval(() => { renderFreshness(); render(); }, 60000);

  // ---------- data ----------
  let pollTimer = null;
  async function load() {
    clearTimeout(pollTimer);
    try {
      const r = await fetch("/api/incidents", { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } });
      if (r.status === 401) { location.href = "/signin"; return; }
      if (!r.ok) throw new Error("HTTP " + r.status);
      const data = await r.json();
      state.settings = Object.assign(state.settings, data.settings || {});
      if (data.data_error) {
        // the server couldn't read the database: keep what's on screen rather than blanking the map
        document.body.classList.remove("offline");
        state.meta.data_error = true;
        renderFreshness();
        pollTimer = setTimeout(load, Math.max(15, state.settings.refresh_seconds) * 1000);
        return;
      }
      state.sources = data.sources || {};
      state.meta = { newest_success: data.newest_success, blocked: data.blocked, data_error: !!data.data_error };
      const next = new Map();
      for (const d of data.incidents || []) next.set(d.id, d);
      if (state.seen) {
        for (const [id, d] of next) {
          if (!state.seen.has(id) && d.status === "active" && d.priority >= state.settings.alert_min_priority && passes(d)) toast(d);
        }
      }
      state.seen = new Set(next.keys());
      state.incidents = next;
      document.body.classList.remove("offline");
      renderFreshness();
      render();
    } catch (e) {
      document.body.classList.add("offline");
      document.getElementById("freshness").textContent = "Can't reach the server; retrying";
      document.getElementById("freshness").className = "badge bad";
    }
    pollTimer = setTimeout(load, Math.max(15, state.settings.refresh_seconds) * 1000);
  }

  // ---------- wall display ----------
  let wallTimer = null, wallIdx = 0, wakeLock = null, wallByButton = false;
  async function keepAwake() {
    try { if (wakeLock) await wakeLock.release(); } catch (e) { /* allowed to fail */ }
    wakeLock = null;
    try { if (navigator.wakeLock) wakeLock = await navigator.wakeLock.request("screen"); } catch (e) { /* allowed to fail */ }
  }
  function wallStep() {
    const pool = visible().filter(d => d.status === "active" && d.priority >= 2 && d.lat != null).slice(0, 10);
    const list = pool.length ? pool : visible().filter(d => d.lat != null).slice(0, 8);
    const bar = document.getElementById("wallbar");
    if (!list.length || wallIdx >= list.length) {
      wallIdx = 0; map.closePopup(); map.flyToBounds(STATE_BOUNDS, { duration: reduceMotion() ? 0 : 1.2 });
      bar.textContent = "Statewide view"; return;
    }
    const d = list[wallIdx++];
    bar.textContent = "Showing " + wallIdx + " of " + list.length;
    select(d.id);
  }
  async function setWall(on, byUser) {
    document.body.classList.toggle("wall", on);
    const wb = document.getElementById("wallbtn");
    wb.setAttribute("aria-pressed", String(on));
    wb.textContent = on ? "Exit Wall Display" : "Wall Display";
    clearInterval(wallTimer);
    wallByButton = on && !!byUser;
    if (on) {
      wallIdx = 0;
      wallTimer = setInterval(wallStep, Math.max(10, state.settings.wall_cycle_seconds) * 1000);
      setTimeout(wallStep, 800);
      // browsers allow full screen only from a click; a wall screen opened at /#wall can use the browser's kiosk mode
      if (byUser) { try { if (document.documentElement.requestFullscreen) await document.documentElement.requestFullscreen(); } catch (e) { /* allowed to fail */ } }
      await keepAwake();
    } else {
      try { if (document.fullscreenElement) await document.exitFullscreen(); } catch (e) { /* allowed to fail */ }
      try { if (wakeLock) await wakeLock.release(); } catch (e) { /* allowed to fail */ }
      wakeLock = null;
      map.flyToBounds(STATE_BOUNDS);
    }
    setTimeout(() => map.invalidateSize(), 150);
  }
  document.getElementById("wallbtn").addEventListener("click", () => setWall(!document.body.classList.contains("wall"), true));
  document.addEventListener("keydown", e => { if (e.key === "Escape" && document.body.classList.contains("wall")) setWall(false); });
  window.addEventListener("resize", () => map.invalidateSize());

  syncLabels();
  load();
  if (location.hash === "#wall") setWall(true);
  window.addEventListener("hashchange", () => { if (location.hash === "#wall") setWall(true); });
  // leaving full screen (Esc or F11) ends wall mode for a wall started by the button
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement && document.body.classList.contains("wall") && wallByButton) setWall(false);
  });
  // a screen lock is dropped whenever the tab is hidden; ask again when it comes back
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState === "visible" && document.body.classList.contains("wall")) await keepAwake();
  });
})();
