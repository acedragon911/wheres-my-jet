"use strict";

const STALE_MIN = 60;      // older data is visibly marked
const LIVE_MIN = 45;       // older "airborne" reports are not drawn or called live
const ORDER = { airborne: 0, on_ground: 1, last_seen: 2, unknown: 3 };

const $ = (id) => document.getElementById(id);
const facets = ["region", "country", "airline", "theme", "type"];
const PAGE_SIZE = 24;
let limit = PAGE_SIZE;
let jets = [];
let credits = {};
const photos = new Map();
const localHost = location.hostname === "localhost" || location.hostname === "[::1]"
  || /^127(?:\.\d{1,3}){3}$/.test(location.hostname);
let status = null;
let statusProblem = "";
let map = null;
let layer = null;
let markers = new Map();
let fittedFor = "";

/* ---------- small helpers (all API text goes through textContent) ---------- */
function el(tag, cls, ...kids) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  for (const kid of kids) if (kid !== null && kid !== undefined && kid !== "") node.append(kid);
  return node;
}

const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const toDate = (v) => {
  const d = typeof v === "string" ? new Date(v) : null;
  return d && !Number.isNaN(d.getTime()) ? d : null;
};
const minutesAgo = (d) => Math.max(0, Math.round((Date.now() - d.getTime()) / 60000));

function ago(d) {
  const m = minutesAgo(d);
  if (m < 1) return "just now";
  if (m < 90) return `${m} min ago`;
  if (m < 48 * 60) return `${Math.round(m / 60)} h ago`;
  return `${Math.round(m / 1440)} days ago`;
}

function clock(d, zone) {
  const opts = { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: zone };
  const day = { month: "short", day: "numeric", timeZone: zone };
  const sameDay = d.toLocaleDateString("en-US", day) === new Date().toLocaleDateString("en-US", day);
  const text = d.toLocaleTimeString("en-GB", opts);
  return sameDay ? text : `${d.toLocaleDateString("en-US", day)}, ${text}`;
}

/* "14:30 JST (21:30 PST for you)" */
function when(d) {
  const jst = `${clock(d, "Asia/Tokyo")} JST`;
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (d.getTimezoneOffset() === -540) return `${jst} (your time too)`;
  const name = new Intl.DateTimeFormat("en-US", { timeZoneName: "short", timeZone: zone })
    .formatToParts(d).find((p) => p.type === "timeZoneName");
  return `${jst} (${clock(d, zone)} ${name ? name.value : "local"})`;
}

const place = (a) => (a ? `${a.name} ${a.iata}` : "an unlisted airfield");
const compass = (deg) => ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.round(deg / 45) % 8];

function flightNo(jet, callsign) {
  if (!callsign) return "";
  const rest = callsign.slice((jet.icao || "").length);
  return jet.iata && jet.icao && callsign.startsWith(jet.icao) && /^\d+$/.test(rest)
    ? jet.iata + rest : callsign;
}

/* ---------- turn one status entry into words ---------- */
function describe(jet) {
  const entry = (status && status.jets && status.jets[jet.registration]) || null;
  const checked = status && toDate(status.checkedAt);
  const obs = entry && entry.observed;
  const seen = obs && toDate(obs.time);
  const view = { jet, entry, obs, seen, state: "unknown", tag: "No signal", line: "", sub: [], stale: false, live: false };

  if (!entry) {
    view.line = "No data yet";
    return view;
  }
  const state = Object.prototype.hasOwnProperty.call(ORDER, entry.state) ? entry.state : "unknown";
  const flight = obs ? flightNo(jet, obs.callsign) : "";
  const r = entry.route;
  const route = r && r.origin && r.destination ? `${r.origin.name} → ${r.destination.name}` : "";
  const nearText = entry.near ? `near ${place(entry.near)} (${entry.near.km} km)`
    : obs && isNum(obs.lat) ? "away from listed airports" : "· position not received";
  view.state = state;

  if (!seen) {
    view.state = "unknown";
    view.line = "No live position yet";
    if (jet.activity) view.sub.push(`Fleet sample · ${jet.activity} in December 2026`);
  } else if (state === "airborne" && minutesAgo(seen) <= LIVE_MIN) {
    view.live = isNum(obs.lat) && isNum(obs.lon);
    view.tag = "Airborne";
    view.line = `Airborne ${flight} ${route || nearText}`.replace(/ +/g, " ");
    const eta = toDate(entry.eta);
    if (eta && eta > new Date()) view.sub.push(`Estimated arrival ~${when(eta)}, from distance and speed`);
    if (!route) {
      const heading = isNum(obs.track) ? `, heading ${compass(obs.track)}` : "";
      view.sub.push(`Route unknown${heading}${entry.routeNote ? ` (${entry.routeNote})` : ""}`);
    } else {
      view.sub.push("Usual route for this callsign");
    }
  } else if (state === "airborne" || state === "last_seen") {
    view.state = "last_seen";
    view.tag = "Last seen";
    view.line = `Last seen ${obs && isNum(obs.lat) ? nearText : "in the air, position not received"}${isNum(obs.lat) && (state === "airborne" || (isNum(obs.alt_ft) && obs.alt_ft > 5000)) ? ", in the air" : ""}`;
    view.sub.push(`Last heard ${when(seen)}${flight ? ` as ${flight}` : ""}`);
    if (route) view.sub.push(`Was flying ${route} (usual route for the callsign)`);
  } else if (state === "on_ground") {
    const since = toDate(entry.since) || seen;
    view.tag = "On ground";
    if (entry.basis === "inferred") {
      view.line = `On ground at ${place(entry.airport)} (inferred)`;
      view.sub.push(`Signal lost low on approach at ${when(since)}`);
    } else if (minutesAgo(seen) <= STALE_MIN) {
      view.line = `On ground at ${place(entry.airport)} since ${when(since)}`;
      view.sub.push("“Since” is when we first saw it there");
    } else {
      view.line = `Last seen on ground at ${place(entry.airport)}`;
      view.sub.push(`First seen there ${when(since)}`);
      if (seen > since) view.sub.push(`Last heard ${when(seen)}`);
    }
  } else {
    view.line = "Status unknown";
  }

  if (entry.error) {
    const from = toDate(entry.error.since);
    view.sub.push(`Live lookup failing${from ? ` since ${when(from)}` : ""}; showing the last known data`);
  }
  view.stale = Boolean(entry.error) || !(seen || checked) || minutesAgo(seen || checked) > STALE_MIN;
  return view;
}

/* ---------- cards ---------- */
function externalLink(text, href) {
  const link = el("a", "", text);
  link.href = href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function imageAvailable(url) {
  return new Promise((resolve) => {
    const image = new Image();
    image.onload = () => resolve(true);
    image.onerror = () => resolve(false);
    image.src = url;
  });
}

async function findPhoto(reg) {
  if (!/^[A-Z0-9-]+$/.test(reg)) return null;
  if (localHost) {
    const url = new URL(`photos-local/${reg}.jpg`, location.href).href;
    if (await imageAvailable(url)) return { url };
  }
  const credit = credits[reg];
  if (!credit || !/^[A-Z0-9-]+\.(jpg|png)$/.test(credit.file)) return null;
  const url = `photos/${credit.file}`;
  return await imageAvailable(url) ? { url, credit } : null;
}

async function addPhoto(jet, cover, foot) {
  const reg = jet.registration;
  // Filters and minute updates rebuild cards. Probe each file only once per visit.
  if (credits[reg]) cover.classList.add("photo-loading");
  if (!photos.has(reg)) photos.set(reg, findPhoto(reg));
  const photo = await photos.get(reg);
  cover.classList.remove("photo-loading");
  if (!photo) {
    const link = externalLink("See photos", jet.photoPage ||
      `https://www.jetphotos.com/registration/${encodeURIComponent(reg)}`);
    link.setAttribute("aria-label", `See photos of ${reg} (new tab)`);
    foot.append(link);
    return;
  }

  const { url, credit } = photo;
  cover.classList.add("with-photo");
  cover.style.setProperty("--photo", `url("${url}")`);
  if (!credit) return;
  cover.classList.add("commons");
  const author = externalLink(credit.photographer, credit.source);
  author.title = credit.title;
  const license = externalLink(credit.license, credit.licenseUrl);
  cover.after(el("p", "credit", "© ", author, " · ", license));
}

function stat(label, value) {
  return el("div", "stat", el("dt", "", label), el("dd", "", value));
}

function card(view) {
  const { jet, obs, seen } = view;
  const item = el("li", `card ${view.state}${view.stale ? " stale" : ""}`);
  item.id = `jet-${jet.registration}`;
  if (/^#[0-9a-f]{6}$/i.test(jet.color)) item.style.setProperty("--jet", jet.color);

  const icon = el("span", "icon", jet.emoji || "✈️");
  icon.setAttribute("aria-hidden", "true");
  const head = el("div", "head", icon,
    el("div", "who", el("h3", "", jet.name), el("p", "", `${jet.airline} · ${jet.type}`)),
    el("span", "reg", jet.registration));

  const body = el("div", "body",
    el("p", "origin", `${jet.country} · ${jet.theme}`),
    el("p", "badges", el("span", `badge ${view.state}`, view.tag), view.stale ? el("span", "badge old", "Stale") : ""),
    el("p", "line", view.line),
    ...view.sub.map((t) => el("p", "sub", t)));

  if (view.live) {
    const stats = el("dl", "stats");
    if (isNum(obs.alt_ft)) stats.append(stat("Altitude", `${obs.alt_ft.toLocaleString("en-US")} ft`));
    if (isNum(obs.gs_kt)) stats.append(stat("Speed", `${Math.round(obs.gs_kt * 1.852)} km/h`));
    if (isNum(obs.track)) stats.append(stat("Heading", `${compass(obs.track)} ${obs.track}°`));
    body.append(stats);
  }
  if (jet.home) body.append(el("p", "home", jet.home));

  const checked = status && toDate(status.checkedAt);
  const age = seen ? `Updated ${ago(seen)}` : checked ? `Checked ${ago(checked)}` : "Never updated";
  const foot = el("div", "foot", el("span", "age", age));
  if (view.live && map) {
    const button = el("button", "show", "Show on map");
    button.type = "button";
    button.setAttribute("aria-label", `Show ${jet.name} on the map`);
    button.addEventListener("click", () => showOnMap(jet.registration));
    foot.append(button);
  }
  const cover = el("div", "cover", head);
  item.append(cover, body, foot);
  addPhoto(jet, cover, foot);
  return item;
}

/* ---------- map ---------- */
function initMap() {
  if (!window.L) {
    $("map").hidden = true;
    $("map-note").textContent = "The map library did not load. The cards below still work.";
    return;
  }
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  map = L.map("map", { worldCopyJump: true, scrollWheelZoom: false,
    zoomAnimation: !still, fadeAnimation: !still, markerZoomAnimation: !still }).setView([30, 135], 3);
  const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18,
    attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  });
  tiles.on("tileerror", () => { $("map-note").textContent = "Some map tiles did not load."; });
  tiles.addTo(map);
  layer = L.layerGroup().addTo(map);
  // Keep markers small on the world view and restore themed icons when zoomed in.
  const sizePins = () => $("map").classList.toggle("overview", map.getZoom() <= 3);
  sizePins();
  map.on("zoomend", sizePins);
  map.on("resize", () => {
    if (markers.size) fitFleet([...markers.values()].map((m) => m.getLatLng()));
  });
}

function fitFleet(points) {
  map.fitBounds(points, { padding: [20, 20], maxZoom: 5, animate: false });
}

function drawMap(views) {
  const live = views.filter((v) => v.live);
  $("map-count").textContent = `(${live.length})`;
  if (!map) return;
  layer.clearLayers();
  markers = new Map();
  const points = [];
  for (const v of live) {
    const { jet, obs } = v;
    const point = [obs.lat, obs.lon];
    const pin = el("span", "pin", el("span", "pin-emoji", jet.emoji || "✈️"));
    if (/^#[0-9a-f]{6}$/i.test(jet.color)) pin.style.setProperty("--jet", jet.color);
    if (isNum(obs.track)) {
      const nose = el("span", "pin-nose");
      nose.style.transform = `rotate(${obs.track}deg)`;
      pin.append(nose);
    }
    const label = `${jet.name}, ${jet.registration}`;
    const marker = L.marker(point, {
      icon: L.divIcon({ html: pin, className: "pin-wrap", iconSize: [36, 36], iconAnchor: [18, 18] }),
      title: label, alt: label,
    });
    marker.bindPopup(el("div", "", el("strong", "", jet.name), el("div", "", v.line),
      el("div", "", `Position from ${ago(v.seen)}`)));
    marker.addTo(layer);
    markers.set(jet.registration, marker);
    points.push(point);
  }
  $("map-note").textContent = live.length ? "" : "No jets matching this filter are being heard in the air right now.";
  const key = [...markers.keys()].join();
  if (key !== fittedFor && points.length) {
    fitFleet(points);
    fittedFor = key;
  }
}

function showOnMap(reg) {
  const marker = markers.get(reg);
  if (!marker) return;
  $("map").scrollIntoView({ block: "center" });
  map.setView(marker.getLatLng(), Math.max(map.getZoom(), 5));
  marker.openPopup();
  marker.getElement().focus({ preventScroll: true });
}

/* ---------- filters & render ---------- */
function setupFilters() {
  for (const key of facets) {
    const values = new Set(jets.map((j) => j[key]).filter(Boolean));
    for (const value of [...values].sort((a, b) => a.localeCompare(b))) {
      $(key).add(new Option(value, value));
    }
  }
  const refresh = () => { limit = PAGE_SIZE; render(); };
  $("filters").addEventListener("input", refresh);
  $("filters").addEventListener("submit", (event) => event.preventDefault());
  $("filters").addEventListener("reset", () => requestAnimationFrame(refresh));
  $("more").addEventListener("click", () => {
    limit += PAGE_SIZE;
    render();
  });
}

function render() {
  const query = $("search").value.trim().toLowerCase();
  const selected = facets.filter((key) => $(key).value);
  const shown = jets.filter((j) => selected.every((key) => j[key] === $(key).value)
    && (!$("pictured").checked || credits[j.registration])
    && `${j.name} ${j.registration} ${j.airline}`.toLowerCase().includes(query))
    .map(describe)
    .sort((a, b) => ORDER[a.state] - ORDER[b.state]
      || Number(Boolean(credits[b.jet.registration])) - Number(Boolean(credits[a.jet.registration]))
      || (b.seen || 0) - (a.seen || 0));
  $("results").textContent = `${shown.length} of ${jets.length} jets`;
  $("board-title").textContent = `The fleet · ${Math.min(limit, shown.length)} of ${shown.length}`;
  $("more").hidden = shown.length <= limit;

  const active = document.activeElement;
  const focused = active && $("cards").contains(active) ? active.closest(".card").id : null;
  $("cards").replaceChildren(...(shown.length ? shown.slice(0, limit).map(card)
    : [el("li", "empty", jets.length ? "No jets match these filters." : "No jets to show.")]));
  // Cached photo links are restored in a microtask after the cards are built.
  if (focused) queueMicrotask(() => {
    const controls = $(focused)?.querySelectorAll("button, a") || [];
    [...controls].find((node) => node.href === active.href)?.focus({ preventScroll: true });
  });
  drawMap(shown);

  const count = (s) => shown.filter((v) => v.state === s).length;
  $("summary").textContent = !jets.length ? "The fleet list could not be loaded."
    : `${count("airborne")} airborne · ${count("on_ground")} on ground · ${count("last_seen")} last seen · ${count("unknown")} no signal`;

  const checked = status && toDate(status.checkedAt);
  $("checked").textContent = checked ? `Last check ${ago(checked)} · ${when(checked)}` : "";

  const problem = statusProblem
    || (checked && minutesAgo(checked) > STALE_MIN
      ? "This data is more than an hour old. Automatic updates may be delayed or paused." : "");
  $("notice").textContent = problem;
  $("notice").hidden = !problem;
}

/* ---------- loading ---------- */
async function getJSON(url) {
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

async function loadStatus() {
  try {
    const data = await getJSON("data/status.json");
    if (!data || typeof data.jets !== "object" || !data.jets || !Object.keys(data.jets).length) {
      status = null;
      statusProblem = "No flight data yet. The fleet is listed below; positions appear after the first update.";
    } else {
      status = data;
      statusProblem = "";
    }
  } catch {
    // Keep whatever we already had on screen; it ages visibly.
    statusProblem = status ? "Could not refresh just now; showing what was loaded earlier."
      : "Flight data is missing or unreadable. The fleet is listed below.";
  }
}

async function start() {
  try {
    const data = await getJSON("jets.json");
    jets = data.filter((j) => j && j.registration && j.name);
  } catch {
    jets = [];
  }
  setupFilters();
  try { initMap(); } catch { map = null; $("map").hidden = true; }
  const [, gallery] = await Promise.all([loadStatus(), getJSON("photos/credits.json").catch(() => null)]);
  credits = gallery || {};
  render();
  setInterval(render, 60 * 1000);
  setInterval(async () => { await loadStatus(); render(); }, 5 * 60 * 1000);
}

start();
