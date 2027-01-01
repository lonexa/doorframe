// The page: turns through its pages by itself, and gives the whole screen to a camera when the server says so.
import { CameraView } from "/static/camera.js";

const $ = (id) => document.getElementById(id);
const only = new URLSearchParams(location.search).get("pages")?.split(",");   // ?pages=cameras,weather for this screen
const LABELS = { person: "Someone", car: "Car", truck: "Truck", dog: "Dog", cat: "Cat", package: "Package" };
const GRID_EVERY = 2000, ALERT_EVERY = 250;

let state = null, build = null, online = false, soundBlocked = false;
let page = "", pageTimer, photoTimer, photoSlot = 0;
let gridViews = [];
const alertViews = new Map();
const chimed = new Set();

function make(tag, className, text) {
  const e = document.createElement(tag);
  if (className) e.className = className;
  if (text !== undefined) e.textContent = text;
  return e;
}
function setIcon(svg, { icon, day }) {
  const name = day === false && ["clear", "partly"].includes(icon) ? `${icon}-night` : icon;
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.replaceChildren(use);
  svg.setAttribute("viewBox", "0 0 64 64");
  return svg;
}
function newIcon(weather) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  return setIcon(svg, weather);
}

// ---------------------------------------------------------------- clock
const timeFormat = new Intl.DateTimeFormat([], { hour: "numeric", minute: "2-digit" });
const dateFormat = new Intl.DateTimeFormat([], { weekday: "long", month: "long", day: "numeric" });
let shownMinute = "";
function tick() {
  const now = new Date();
  // "9:41" is enough on a wall: whoever is looking knows whether it's morning.
  const time = timeFormat.formatToParts(now).filter((p) => p.type !== "dayPeriod").map((p) => p.value).join("").trim();
  if (time === shownMinute) return;
  shownMinute = time;
  document.querySelectorAll(".time").forEach((e) => { e.textContent = time; });
  document.querySelector("#clock .date").textContent = dateFormat.format(now);
  // Move everything a little each minute, so that nothing burns into an OLED or an old LCD.
  const drift = (range) => `${((Math.random() - 0.5) * range).toFixed(1)}px`;
  $("stage").style.transform = `translate(${drift(8)}, ${drift(8)})`;
  document.querySelector("#night .time").style.transform = `translate(${drift(innerWidth * 0.3)}, ${drift(innerHeight * 0.4)})`;
}

// ---------------------------------------------------------------- pages
const pages = () => (state?.pages ?? []).filter((p) => !only || only.includes(p.show));

function show(name) {
  page = name;
  document.body.dataset.page = name;
  document.querySelectorAll(".page").forEach((e) => e.classList.toggle("on", e.id === name));
  clearTimeout(photoTimer);
  if (name === "photos") nextPhoto();
  drawGrid();
}
function turn(step = 1) {
  clearTimeout(pageTimer);
  const list = pages();
  const at = list.findIndex((p) => p.show === page);
  const next = at < 0 ? list[0] : list[(at + step + list.length) % list.length];
  if (!next) { if (page !== "waiting") show("waiting"); return; }
  if (next.show !== page) show(next.show);
  pageTimer = setTimeout(turn, next.seconds * 1000);
}
const covered = () => alertViews.size > 0 || $("alert").classList.contains("on") || ["clock", "off"].includes(state?.quiet);

async function nextPhoto() {
  clearTimeout(photoTimer);
  if (page !== "photos") return;
  photoTimer = setTimeout(nextPhoto, (state?.photo?.seconds ?? 20) * 1000);
  if (covered()) return;
  try {
    const photo = await (await fetch("/api/photo")).json();
    if (!photo.id) return;
    const images = document.querySelectorAll("#photos img");
    const image = images[photoSlot];
    image.src = `/photo/${photo.id}`;
    await image.decode();
    images.forEach((i) => i.classList.toggle("on", i === image));
    photoSlot = 1 - photoSlot;
    $("caption").textContent = state.photo?.captions ? photo.caption : "";
  } catch { /* the last photo stays up; the next turn tries again */ }
}

function drawWeather() {
  const w = state.weather;
  $("corner-icon").style.display = w ? "" : "none";
  $("corner-temp").textContent = w ? `${w.now.temp}°` : "";
  if (!w) return;
  setIcon($("corner-icon"), w.now);
  setIcon($("now-icon"), w.now);
  $("now-temp").textContent = `${w.now.temp}°`;
  $("now-words").textContent = w.now.text;
  $("now-more").textContent = `Feels like ${w.now.feels}°, wind ${w.now.wind} ${w.now.wind_unit}`;
  $("hours").replaceChildren(...w.hours.map((h) => {
    const e = make("div", "hour");
    const at = new Date(h.time);
    e.append(make("div", "at", at.toLocaleTimeString([], { hour: "numeric" })), newIcon(h), `${h.temp}°`, make("div", "rain", h.rain >= 20 ? `${h.rain}%` : ""));
    return e;
  }));
  $("days").replaceChildren(...w.days.map((d, i) => {
    const e = make("div", "day");
    const name = i === 0 ? "Today" : new Date(`${d.date}T12:00`).toLocaleDateString([], { weekday: "long" });
    e.append(make("span", "", name), newIcon(d), make("span", "", `${d.high}°`), make("span", "low", `${d.low}°`));
    return e;
  }));
}

function drawChecks() {
  $("tiles").replaceChildren(...state.checks.map((c) => {
    const e = make("div", `tile ${c.up === null ? "unknown" : c.up ? "up" : "down"}`, c.name);
    e.append(make("div", "", c.up === null ? "Checking" : c.up ? "Working" : `Down since ${timeFormat.format(new Date(c.since * 1000))}`));
    return e;
  }));
}

const across = (n) => (n <= 1 ? 1 : n <= 4 ? 2 : n <= 9 ? 3 : 4);
function drawGrid() {
  const wanted = page === "cameras" && !covered() ? state.cameras : [];
  if (JSON.stringify(wanted) === JSON.stringify(gridViews.map((v) => v.camera))) return;
  gridViews.forEach((v) => v.destroy());
  gridViews = wanted.map((c) => new CameraView(c, { live: false, named: true, every: GRID_EVERY }));
  $("grid").style.setProperty("--across", across(wanted.length));
  $("grid").append(...gridViews.map((v) => v.element));
}

// ---------------------------------------------------------------- the takeover
const isPerson = (a) => a.label === "person";
function headline(alerts) {   // people first, then the newest: "Someone, car · Front door"
  const order = alerts.toReversed().sort((a, b) => isPerson(b) - isPerson(a));
  const who = [...new Set(order.map((a) => a.title || LABELS[a.label] || a.label.replaceAll("_", " ")))]
    .map((name, i) => (i && Object.values(LABELS).includes(name) ? name.toLowerCase() : i ? name : name[0].toUpperCase() + name.slice(1)));
  const where = [...new Set(order.map((a) => a.camera_title).filter(Boolean))];
  return who.join(", ") + (where.length ? ` · ${where.join(", ")}` : "");
}
function drawAlerts() {
  const alerts = state.alerts;
  const on = alerts.length > 0;
  $("alert").classList.toggle("on", on);
  $("alert").classList.toggle("gone", on && alerts.every((a) => !a.there));
  const names = [...new Set(alerts.map((a) => a.camera).filter(Boolean))].slice(0, 4);
  for (const [name, view] of alertViews) {
    if (!names.includes(name)) { view.destroy(); alertViews.delete(name); }
  }
  for (const name of names) {
    if (alertViews.has(name)) continue;
    const camera = state.cameras.find((c) => c.name === name) ?? { name, title: name, live: false };
    const view = new CameraView(camera, { live: true, named: names.length > 1, every: ALERT_EVERY });
    alertViews.set(name, view);
    $("views").append(view.element);
  }
  $("views").querySelector(".words")?.remove();
  if (on) {
    const there = alerts.filter((a) => a.there);
    const title = headline(there.length ? there : alerts);
    $("alert-title").textContent = title;
    $("alert-note").textContent = there.length ? "" : "just left";
    if (!names.length) $("views").append(make("div", "words", title));
    $("views").style.setProperty("--across", across(names.length));
  }
  const due = alerts.filter((a) => a.chime && !chimed.has(a.id));
  due.forEach((a) => chimed.add(a.id));
  if (due.length) chime();
  if (chimed.size > 500) chimed.clear();
}
// Two soft bell notes, made here from sine waves: overtone, loudness, seconds to fade.
const BELL = [[1, 0.3, 1.3], [2, 0.12, 0.8], [3.01, 0.045, 0.35], [4.2, 0.018, 0.2]];
let audio;
async function chime() {
  audio ??= new AudioContext();
  // Without a tap on the page, resume() may wait forever, so it isn't given long.
  await Promise.race([audio.resume(), new Promise((done) => setTimeout(done, 300))]);
  soundBlocked = audio.state !== "running";
  drawNotes();
  if (soundBlocked) return;
  [[880, 0], [659.3, 0.42]].forEach(([pitch, wait]) => {
    const start = audio.currentTime + 0.05 + wait;
    for (const [overtone, loudness, fade] of BELL) {
      const tone = audio.createOscillator(), level = audio.createGain();
      tone.frequency.value = pitch * overtone;
      level.gain.setValueAtTime(0, start);
      level.gain.linearRampToValueAtTime(loudness, start + 0.005);
      level.gain.exponentialRampToValueAtTime(0.0001, start + fade);
      tone.connect(level).connect(audio.destination);
      tone.start(start);
      tone.stop(start + fade);
    }
  });
}

function drawNotes() {
  const notes = [];
  if (!online) notes.push(["bad", "Reconnecting to Doorframe"]);
  if (state?.frigate?.up === false) notes.push(["bad", "Frigate isn't answering"]);
  for (const c of state?.checks ?? []) if (c.up === false && page !== "checks") notes.push(["bad", `${c.name} is down`]);
  if (soundBlocked) notes.push(["", "Tap for sound"]);
  $("notes").replaceChildren(...notes.slice(0, 4).map(([kind, text]) => make("span", kind, text)));
}

// ---------------------------------------------------------------- updates
function update(next) {
  if (build && build !== next.build) return location.reload();
  if (!state) next.alerts.forEach((a) => chimed.add(a.id));   // opening the page during an alert shouldn't ring again
  build = next.build;
  state = next;
  document.body.dataset.quiet = state.quiet;
  drawWeather();
  drawChecks();
  drawAlerts();
  drawGrid();
  if (!pages().some((p) => p.show === page)) turn();
  drawNotes();
}
let heard = Date.now(), updates;
function connect() {
  updates?.close();
  heard = Date.now();
  updates = new EventSource("/api/updates");
  updates.onmessage = (e) => { heard = Date.now(); online = true; update(JSON.parse(e.data)); };
  updates.addEventListener("ping", () => { heard = Date.now(); });
  updates.onerror = () => { online = false; drawNotes(); };
}
setInterval(() => {   // a dropped Wi-Fi link can leave the stream open and silent
  if (Date.now() - heard > 30000) { online = false; drawNotes(); connect(); }
}, 5000);

// ---------------------------------------------------------------- touch and keys
let idle;
addEventListener("pointermove", () => {
  document.body.classList.remove("idle");
  clearTimeout(idle);
  idle = setTimeout(() => document.body.classList.add("idle"), 2000);
});
addEventListener("click", () => {
  if (soundBlocked) return chime();
  if (state?.alerts.length) fetch("/api/dismiss", { method: "POST" });
  else turn();
});
addEventListener("keydown", (e) => {
  if (e.key === "ArrowRight") turn(1);
  else if (e.key === "ArrowLeft") turn(-1);
  else if (["Escape", "Enter", " "].includes(e.key) && state?.alerts.length) fetch("/api/dismiss", { method: "POST" });
});

document.body.classList.add("idle");
tick();
setInterval(tick, 1000);
connect();
