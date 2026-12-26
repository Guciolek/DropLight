// DropLight web panel. Plain JS, no build step, no external dependencies.
"use strict";

// ---- Project links (author fills in the TODO account names) ----
const GITHUB_URL = "https://github.com/Guciolek/DropLight";
const BUYCOFFEE_ACCOUNT = "guciolek";
const BMAC_ACCOUNT = "guciolek";
const BUYCOFFEE_URL = "https://buycoffee.to/" + BUYCOFFEE_ACCOUNT;
const BMAC_URL = "https://buymeacoffee.com/" + BMAC_ACCOUNT;
const SPONSORS_URL = "https://github.com/sponsors/Guciolek";

// Relative API base so the panel also works behind a reverse proxy / HA ingress.
const API = "api/";
const STATE_INTERVAL_MS = 1000;
const FRAME_INTERVAL_MS = 200;
const PREVIEW_SECONDS = 10;

let lang = "pl";
let state = null;
let cfg = null;          // working copy of config being edited
let cfgDirty = false;
let effects = [];
let geometry = null;
let audioDevices = [];
let previewTimer = null;
let spotifyStatus = null;
const PROVIDERS = ["local", "ytmusic", "youtube", "soundcloud"];
const SPOTIFY_REDIRECT = "http://127.0.0.1:8899/callback";

// ---------- helpers ----------
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function t(key, vars) {
  const dict = window.I18N[lang] || window.I18N.pl;
  let s = dict[key] ?? window.I18N.pl[key] ?? key;
  if (vars) for (const k in vars) s = s.replace("{" + k + "}", vars[k]);
  return s;
}

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, "");
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const c of children) if (c != null) e.append(c);
  return e;
}

async function api(path, method = "GET", body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(API + path, opts);
  let data = null;
  try { data = await r.json(); } catch (_) { /* empty body */ }
  if (!r.ok && !(data && data.errors)) throw new Error((data && data.error) || ("HTTP " + r.status));
  return data;
}

// ---------- Dev tab ----------
const LAYER_KEYS = ["kick", "snare", "hihat", "bass", "vocals", "other", "drums", "level"];
function mmss(s) {
  if (s == null) return "–";
  s = Math.max(0, Math.round(s));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
}
const PART_NAMES = { calm: "dev.calm", buildup: "dev.buildup", drop: "dev.drop", groove: "part.groove", pause: "part.pause",
                     verse: "dev.verse", chorus: "dev.chorus", undo: "dev.undo" };

async function devLabel(part, btn) {
  btn.classList.add("pressed");
  setTimeout(() => btn.classList.remove("pressed"), 400);
  try {
    const r = await api("dev/label", "POST", { part });
    const msg = $("#dev-label-msg");
    if (!r.ok) { msg.textContent = t("dev." + r.error) || r.error; return; }
    msg.textContent = t("dev.saved", { part: t(PART_NAMES[part]), t: mmss(r.t),
                                       show: t(PART_NAMES[r.show_part] || "part." + r.show_part), n: r.count });
    if (navigator.vibrate) navigator.vibrate(40);
  } catch (e) { toast(String(e.message || e), true); }
}

async function pollDev() {
  if (!$("#tab-dev").classList.contains("active")) return;
  let d;
  try { d = await api("dev"); } catch (_) { return; }
  const L = d.layers;
  $("#dev-layers-status").textContent = L.available && L.enabled ? t("dev.layers_on", { threads: L.threads }) : t("dev.layers_off");
  $("#dev-cache").textContent = t("dev.cache", { w: L.cache.with_layers, n: L.cache.songs }) + " · " +
    t("dev.song_layers", { s: L.song.has_layers ? t("dev.song_ready") : t("dev.song_none") });
  const job = L.job;
  $("#dev-job").classList.toggle("hidden", !job);
  if (job) {
    $("#dev-job-name").textContent = t("dev.job", { kind: t(job.kind === "live" ? "dev.job_live" : "dev.job_backfill"), name: job.name || "?" });
    $("#dev-job-bar").style.width = Math.round(job.progress * 100) + "%";
    $("#dev-job-info").textContent = t("dev.job_info", { p: Math.round(job.progress * 100), c: job.chunks, s: Math.round(job.seconds) });
  } else {
    $("#dev-cache").textContent += " · " + t("dev.idle");
  }
  const box = $("#dev-meters");
  if (!box.childElementCount) {
    for (const k of LAYER_KEYS) {
      box.append(el("div", { class: "dev-meter" }, el("span", { class: "small", text: t("dev." + k) }),
        el("div", { class: "bar" }, el("div", { class: "bar-fill drop", id: "dev-m-" + k }))));
    }
  }
  for (const k of LAYER_KEYS) {
    const v = L.now && L.now[k] != null ? Math.min(1, L.now[k]) : 0;
    $("#dev-m-" + k).style.width = Math.round(v * 100) + "%";
  }
  $("#dev-history").innerHTML = "";
  for (const h of L.history) {
    $("#dev-history").append(el("div", { text: `${h.time} · ${h.kind === "live" ? t("dev.job_live") : t("dev.job_backfill")} · ${h.name || "?"} · ${h.result}${h.seconds ? " · " + Math.round(h.seconds) + " s" : ""}` }));
  }
}

async function pollDevNow() {
  if (!$("#tab-dev").classList.contains("active")) return;
  try {
    const s = await api("state");
    const song = s.song || {};
    $("#dev-now").textContent = song.title ? `${song.title} · ${mmss(song.position)} · ${t(PART_NAMES[s.part] || "part." + s.part)}` : t("dev.no_song");
  } catch (_) { /* ignore */ }
}

function toast(msg, bad = false) {
  const box = $("#toast");
  box.textContent = msg;
  box.classList.toggle("bad", bad);
  box.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => box.classList.add("hidden"), 3000);
}

function getPath(obj, path) {
  return path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
}
function setPath(obj, path, val) {
  const ks = path.split(".");
  let o = obj;
  for (const k of ks.slice(0, -1)) { if (o[k] == null || typeof o[k] !== "object") o[k] = {}; o = o[k]; }
  o[ks[ks.length - 1]] = val;
}
function num(v) { const n = Number(v); return Number.isFinite(n) ? n : 0; }
function fmtTime(s) {
  if (s == null || !Number.isFinite(s)) return "–";
  s = Math.max(0, Math.floor(s));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
}

// ---------- language ----------
function applyI18n() {
  document.documentElement.lang = lang;
  $$("[data-i18n]").forEach(n => { n.textContent = t(n.dataset.i18n); });
  $$(".lang button").forEach(b => b.classList.toggle("active", b.dataset.lang === lang));
  if (state) renderState();
  if (cfg) renderConfig();
  renderEffects();
}
function setLang(l) {
  lang = l === "en" ? "en" : "pl";
  try { localStorage.setItem("droplight.lang", lang); } catch (_) {}
  applyI18n();
}

// ---------- tabs ----------
function showTab(name) {
  $$(".tab").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tabpane").forEach(p => p.classList.toggle("active", p.id === "tab-" + name));
  if (name === "settings" && !cfgDirty) loadConfig();
  if (name === "effects") loadEffects();
}

// ---------- live state ----------
async function pollState() {
  try {
    state = await api("state");
    $("#conn-banner").classList.add("hidden");
    renderState();
  } catch (_) {
    $("#conn-banner").classList.remove("hidden");
  } finally {
    setTimeout(pollState, STATE_INTERVAL_MS);
  }
}

function renderShare(s) {
  const box = $("#share-status");
  if (!box) return;
  const ln = s.learning || {};
  const sh = ln.share;
  box.textContent = !ln.enabled ? t("share.off")
    : sh ? t("share.status", { files: sh.files, mb: sh.mb, new: sh.new_files, new_mb: sh.new_mb }) : "";
  $("#share-download").disabled = !(sh && sh.new_files > 0);
}

async function downloadShare() {
  try {
    const r = await fetch(API + "learning/export");
    if (r.status === 404) { toast(t("share.nothing")); return; }
    if (!r.ok) throw new Error("HTTP " + r.status);
    const info = JSON.parse(r.headers.get("X-DropLight-Package") || "{}");
    const blob = await r.blob();
    const m = /filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "");
    const a = el("a", { href: URL.createObjectURL(blob), download: m ? m[1] : "droplight-learning.zip" });
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    toast(t("share.done", { files: info.files ?? "?" }));
  } catch (e) { toast(t("err.request") + ": " + e.message, true); }
}

// ---------- AI model ----------
function renderModel(s) {
  const m = s.model;
  $("#model-card").classList.toggle("hidden", !m);
  $("#live-model").hidden = !m;
  if (!m) return;
  const busy = m.status === "downloading";
  const cls = "chip " + (busy ? "chip-busy" : m.status === "loaded" ? "chip-good" : "chip-warn");
  const label = t("model.status." + m.status);
  $("#live-model").className = $("#model-chip").className = cls;
  $("#model-chip").textContent = label;
  $("#live-model").textContent = t("model.title") + ": " + label;
  const src = m.source || "none";
  $("#model-text").textContent = t("model.source." + src, { v: m.version || "–" });
  $("#model-bar-wrap").classList.toggle("hidden", !busy);
  $("#model-bar").style.width = Math.round((m.progress || 0) * 100) + "%";
  const btn = $("#model-update");
  btn.disabled = busy || src === "custom";
  btn.textContent = t(src === "none" ? "model.download" : "model.update");
  const r = $("#model-result");
  r.className = "small " + (m.error ? "warn-text" : "muted");
  r.textContent = m.error ? t("model.error." + m.error) : m.result ? t("model.result." + m.result) : "";
}

async function updateModel() {
  $("#model-update").disabled = true;
  try {
    const r = await api("model/update", "POST");
    if (r && r.errors) toast(r.errors.join("; "), true);
  } catch (e) { toast(t("err.request") + ": " + e.message, true); }
}

function renderState() {
  const s = state;
  if (!s) return;
  renderShare(s);
  renderModel(s);
  const pw = $("#power");
  pw.classList.toggle("on", !!s.enabled);
  pw.classList.toggle("off", !s.enabled);
  pw.setAttribute("aria-pressed", String(!!s.enabled));
  $("#power-label").textContent = t(s.enabled ? "show.on" : "show.off");

  const song = s.song || {};
  const hasSong = !!(song.title || song.artist);
  $("#song-title").textContent = hasSong ? (song.title || "—") : t("song.none");
  $("#song-artist").textContent = song.artist || "";
  const src = $("#song-source");
  src.textContent = song.source ? t("song.source." + song.source) : "";
  src.className = "chip " + (song.source === "scenario" ? "chip-good" : "chip-info");
  src.hidden = !song.source;
  const st = $("#song-status");
  const status = song.status || "idle";
  st.textContent = t("status." + status);
  const busy = ["searching", "downloading", "analyzing"].includes(status);
  const bad = ["not_found", "too_long", "error"].includes(status);
  st.className = "chip " + (busy ? "chip-busy" : bad ? "chip-warn" : status === "ready" ? "chip-good" : "");
  const sy = $("#song-sync");
  sy.hidden = song.source !== "scenario";
  sy.textContent = t(song.synced ? "song.synced" : "song.not_synced");
  sy.className = "chip " + (song.synced ? "chip-good" : "chip-busy");
  const conf = Math.max(0, Math.min(1, num(song.confidence)));
  $("#song-conf").style.width = (conf * 100).toFixed(0) + "%";
  $("#song-conf-txt").textContent = song.confidence == null ? "–" : (conf * 100).toFixed(0) + "%";
  $("#song-pos").textContent = fmtTime(song.position);
  const via = $("#song-via");
  via.hidden = !song.identified_by;
  via.textContent = song.identified_by ? t("song.via." + song.identified_by) : "";
  const m = song.match;
  $("#song-match").textContent = m && m.provider ? t("song.match", {
    p: t("prov." + m.provider), t: m.title || "—",
    s: m.score == null ? "–" : Math.round(Math.max(0, Math.min(1, num(m.score))) * 100) + "%" }) : "";

  const part = $("#st-part");
  part.textContent = s.part ? t("part." + s.part) : "–";
  part.dataset.part = s.part || "";
  $("#st-bpm").textContent = s.bpm ? Number(s.bpm).toFixed(0) : "–";
  $("#st-effect").textContent = effectName(s.effect) || "–";
  $("#st-palette").textContent = s.palette || "–";
  $("#st-char").textContent = t("char." + (s.character || "null"));
  $("#st-drop").style.width = (Math.max(0, Math.min(1, num(s.ai_drop))) * 100).toFixed(0) + "%";
  $("#st-level").style.width = (Math.max(0, Math.min(1, num(s.audio_level))) * 100).toFixed(1) + "%";
  $("#version").textContent = s.version || "–";
}

function effectName(id) {
  if (!id) return "";
  const e = effects.find(x => x.id === id);
  return e && e.name ? (e.name[lang] || e.name.en || id) : id;
}

async function togglePower() {
  if (!state) return;
  try {
    state = await api(state.enabled ? "off" : "on", "POST");
    renderState();
  } catch (e) { toast(t("err.request") + ": " + e.message, true); }
}

// ---------- live preview ----------
const canvas = () => $("#preview");

async function loadGeometry() {
  try {
    geometry = await api("geometry");
  } catch (_) { geometry = null; }
  const ok = geometry && geometry.n > 0 && Array.isArray(geometry.xy) && geometry.xy.length;
  $("#no-geo").classList.toggle("hidden", !!ok);
  canvas().classList.toggle("hidden", !ok);
  if (ok) sizeCanvas();
}

function geoBounds() {
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const [x, y] of geometry.xy) {
    if (x < x0) x0 = x; if (x > x1) x1 = x;
    if (y < y0) y0 = y; if (y > y1) y1 = y;
  }
  return { x0, x1, y0, y1 };
}

function sizeCanvas() {
  if (!geometry) return;
  const c = canvas();
  const w = c.clientWidth || c.parentElement.clientWidth || 600;
  const b = geoBounds();
  const gw = Math.max(b.x1 - b.x0, 0.01), gh = Math.max(b.y1 - b.y0, 0.0);
  // Aspect from geometry, but keep a sensible min/max height (straight strips are flat).
  let h = Math.round(w * (gh / gw));
  h = Math.max(70, Math.min(h + 40, Math.round(w * 0.75)));
  const dpr = window.devicePixelRatio || 1;
  c.style.height = h + "px";
  c.width = Math.round(w * dpr);
  c.height = Math.round(h * dpr);
  c._layout = { w, h, dpr, b, gw, gh };
}

function decodeRgb(b64) {
  const bin = atob(b64 || "");
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function drawFrame(rgb) {
  const c = canvas();
  const L = c._layout;
  if (!geometry || !L) return;
  const ctx = c.getContext("2d");
  ctx.setTransform(L.dpr, 0, 0, L.dpr, 0, 0);
  ctx.globalCompositeOperation = "source-over";
  ctx.fillStyle = "#06070c";
  ctx.fillRect(0, 0, L.w, L.h);
  const pad = 18;
  const sx = (L.w - 2 * pad) / L.gw;
  const sy = L.gh > 0 ? (L.h - 2 * pad) / L.gh : 0;
  const n = geometry.xy.length;
  const r = Math.max(1.5, Math.min(5, (L.w / Math.max(n, 1)) * 1.4));
  const pts = new Array(n);
  for (let i = 0; i < n; i++) {
    const [x, y] = geometry.xy[i];
    const px = pad + (x - L.b.x0) * sx;
    const py = L.gh > 0 ? pad + (y - L.b.y0) * sy : L.h / 2;
    pts[i] = [px, py, rgb[i * 3] || 0, rgb[i * 3 + 1] || 0, rgb[i * 3 + 2] || 0];
  }
  // Glow pass (additive), then crisp LED cores.
  ctx.globalCompositeOperation = "lighter";
  for (const [px, py, R, G, B] of pts) {
    if (R + G + B < 6) continue;
    const g = ctx.createRadialGradient(px, py, 0, px, py, r * 5);
    g.addColorStop(0, `rgba(${R},${G},${B},0.55)`);
    g.addColorStop(1, `rgba(${R},${G},${B},0)`);
    ctx.fillStyle = g;
    ctx.fillRect(px - r * 5, py - r * 5, r * 10, r * 10);
  }
  ctx.globalCompositeOperation = "source-over";
  for (const [px, py, R, G, B] of pts) {
    ctx.beginPath();
    ctx.arc(px, py, r, 0, Math.PI * 2);
    ctx.fillStyle = R + G + B < 6 ? "#1a1d28" : `rgb(${R},${G},${B})`;
    ctx.fill();
  }
}

async function pollFrame() {
  const visible = $("#tab-status").classList.contains("active") && !document.hidden;
  if (geometry && visible) {
    try {
      const f = await api("frame");
      drawFrame(decodeRgb(f && f.rgb));
      drawLamps(f && f.lamps);
    } catch (_) { /* state poll shows the banner */ }
  }
  setTimeout(pollFrame, FRAME_INTERVAL_MS);
}

// ---------- settings ----------
async function loadConfig() {
  try {
    const [c, devs] = await Promise.all([api("config"), api("audio_devices").catch(() => [])]);
    cfg = c;
    $("#tab-btn-dev").classList.toggle("hidden", !(c.dev && c.dev.enabled));
    audioDevices = Array.isArray(devs) ? devs : [];
    setDirty(false);
    $("#save-errors").innerHTML = "";
    $("#save-msg").textContent = "";
    renderConfig();
    loadSpotifyStatus();
  } catch (e) { toast(t("err.request") + ": " + e.message, true); }
}

function setDirty(d) {
  cfgDirty = d;
  const m = $("#save-msg");
  m.className = "small" + (d ? " warn-text" : "");
  if (d) m.textContent = t("set.unsaved");
}

function ensureCfgShape() {
  cfg.outputs = cfg.outputs || [];
  cfg.layout = cfg.layout || {};
  cfg.layout.type = cfg.layout.type || "strip";
  cfg.layout.strip = cfg.layout.strip || { center: 0.5 };
  cfg.layout.frame = cfg.layout.frame || { corners: [0, 0, 0, 0], bottom_center: 0 };
  if (!Array.isArray(cfg.layout.frame.corners)) cfg.layout.frame.corners = [0, 0, 0, 0];
  cfg.layout.groups = cfg.layout.groups || [];
  cfg.audio = cfg.audio || {};
  cfg.show = cfg.show || {};
  cfg.scenario = cfg.scenario || {};
  if (!Array.isArray(cfg.scenario.providers)) cfg.scenario.providers = PROVIDERS.slice();
  if (!Array.isArray(cfg.scenario.library_dirs)) cfg.scenario.library_dirs = [];
  cfg.scenario.jellyfin = cfg.scenario.jellyfin || { url: "", api_key: "" };
  cfg.spotify = cfg.spotify || { client_id: "", poll_s: 3 };
  cfg.recognition = cfg.recognition || { enabled: false, acoustid_key: "", shazam: false };
}

function renderConfig() {
  if (!cfg) return;
  ensureCfgShape();
  // brightness
  const br = cfg.show.brightness ?? 255;
  $("#brightness").value = br;
  $("#brightness-val").textContent = Math.round(br / 2.55) + "%";
  renderOutputs();
  renderLamps();
  // layout
  $$("#layout-type button").forEach(b => b.classList.toggle("active", b.dataset.type === cfg.layout.type));
  $$(".layout-pane").forEach(p => p.classList.toggle("active", p.id === "layout-" + cfg.layout.type));
  $("#strip-center").value = cfg.layout.strip.center ?? 0.5;
  $$("[data-corner]").forEach(i => { i.value = cfg.layout.frame.corners[+i.dataset.corner] ?? 0; });
  $("#frame-bc").value = cfg.layout.frame.bottom_center ?? 0;
  renderGroups();
  // audio
  const sel = $("#audio-device");
  sel.innerHTML = "";
  const cur = cfg.audio.device ?? "default";
  const opts = [{ id: "default", name: t("set.audio.default") }, ...audioDevices.filter(d => d.id !== "default")];
  if (!opts.some(o => String(o.id) === String(cur))) opts.push({ id: cur, name: String(cur) });
  for (const d of opts) {
    const label = d.name + (d.inputs ? ` (${d.inputs} ch)` : "") + (d.id !== "default" ? ` — ${d.id}` : "");
    sel.append(el("option", { value: d.id, text: label }));
  }
  sel.value = cur;
  $("#audio-gain").value = cfg.audio.gain ?? 1.0;
  // simple bound fields
  $$("#tab-settings [data-path]").forEach(i => {
    const v = getPath(cfg, i.dataset.path);
    if (i.type === "checkbox") i.checked = !!v; else i.value = v ?? "";
  });
  $("#cfg-language").value = cfg.language || "pl";
  renderSources();
}

// ---------- music sources ----------
function providerOrder() {
  const on = cfg.scenario.providers.filter(p => PROVIDERS.includes(p));
  return [...on.map(p => ({ id: p, on: true })), ...PROVIDERS.filter(p => !on.includes(p)).map(p => ({ id: p, on: false }))];
}

function setProviderOrder(list) {
  cfg.scenario.providers = list.filter(x => x.on).map(x => x.id);
  setDirty(true);
  renderProviders();
}

function renderProviders() {
  const box = $("#src-providers");
  box.innerHTML = "";
  const list = providerOrder();
  list.forEach((p, i) => {
    const move = (d) => { const j = i + d; if (j < 0 || j >= list.length) return; [list[i], list[j]] = [list[j], list[i]]; setProviderOrder(list); };
    box.append(el("div", { class: "prov-row" },
      el("input", { type: "checkbox", class: "switch", checked: p.on, "aria-label": t("prov." + p.id),
        onchange: e => { p.on = e.target.checked; setProviderOrder(list); } }),
      el("span", { class: "prov-name", text: (i + 1) + ". " + t("prov." + p.id) }),
      el("button", { class: "btn ghost small-btn", text: t("src.up"), disabled: i === 0, onclick: () => move(-1) }),
      el("button", { class: "btn ghost small-btn", text: t("src.down"), disabled: i === list.length - 1, onclick: () => move(1) })));
  });
}

function renderSpotifySteps() {
  const ol = $("#sp-steps");
  ol.innerHTML = "";
  for (let i = 1; i <= 7; i++) ol.append(el("li", { text: t("src.spotify.step" + i, { uri: SPOTIFY_REDIRECT }) }));
}

function renderSpotifyStatus() {
  const box = $("#sp-status");
  const st = spotifyStatus;
  box.className = "small";
  if (!st) { box.textContent = ""; return; }
  if (st.connected) {
    box.className = "small ok-text";
    box.textContent = t("src.spotify.connected") + (st.last_error ? " — " + t("src.spotify.error", { e: st.last_error }) : "");
  } else {
    box.textContent = t("src.spotify.not_connected");
  }
  $("#sp-disconnect").classList.toggle("hidden", !st.connected);
}

async function loadSpotifyStatus() {
  try { spotifyStatus = await api("spotify/status"); } catch (_) { spotifyStatus = null; }
  renderSpotifyStatus();
  try {
    const r = await api("recognition/status");
    const box = $("#rec-status");
    if (r && r.last_error) box.textContent = t("src.rec.error", { e: r.last_error });
    else if (r && r.last_result) box.textContent = t("src.rec.status", { r: (r.last_result.artist ? r.last_result.artist + " – " : "") + r.last_result.title });
    else box.textContent = "";
  } catch (_) { /* older engine */ }
}

function renderSources() {
  renderProviders();
  renderSpotifySteps();
  $("#src-library").value = (cfg.scenario.library_dirs || []).join("\n");
  $("#src-jf-url").value = cfg.scenario.jellyfin.url || "";
  $("#src-jf-key").value = cfg.scenario.jellyfin.api_key || "";
  $("#sp-client-id").value = cfg.spotify.client_id || "";
  $("#rec-acoustid").value = cfg.recognition.acoustid_key || "";
  renderSpotifyStatus();
}

async function spotifyConnect() {
  const cid = $("#sp-client-id").value.trim();
  if (!cid) { toast(t("src.spotify.need_id"), true); return; }
  try {
    const r = await api("spotify/auth_url", "POST", { client_id: cid });
    if (!r || !r.ok) throw new Error((r && r.errors || []).join("; "));
    if (cfg) cfg.spotify.client_id = cid;      // the engine stored it already
    $("#sp-auth-link").href = r.url;
    $("#sp-auth").classList.remove("hidden");
    window.open(r.url, "_blank", "noopener");
  } catch (e) { toast(t("src.spotify.error", { e: e.message }), true); }
}

async function spotifyFinish() {
  const url = $("#sp-callback-url").value.trim();
  if (!url) return;
  try {
    const r = await api("spotify/callback", "POST", { url });
    if (!r || !r.ok) throw new Error((r && r.errors || []).join("; "));
    spotifyStatus = r;
    $("#sp-auth").classList.add("hidden");
    $("#sp-callback-url").value = "";
    renderSpotifyStatus();
    toast(t("src.spotify.connected"));
  } catch (e) { toast(t("src.spotify.error", { e: e.message }), true); }
}

async function spotifyDisconnect() {
  try { spotifyStatus = await api("spotify/disconnect", "POST"); renderSpotifyStatus(); }
  catch (e) { toast(t("err.request") + ": " + e.message, true); }
}

function bindSources() {
  $("#src-library").addEventListener("input", e => {
    cfg.scenario.library_dirs = e.target.value.split("\n").map(x => x.trim()).filter(Boolean); setDirty(true);
  });
  $("#src-jf-url").addEventListener("input", e => { cfg.scenario.jellyfin.url = e.target.value.trim(); setDirty(true); });
  $("#src-jf-key").addEventListener("input", e => { cfg.scenario.jellyfin.api_key = e.target.value.trim(); setDirty(true); });
  $("#sp-client-id").addEventListener("input", e => { cfg.spotify.client_id = e.target.value.trim(); setDirty(true); });
  $("#rec-acoustid").addEventListener("input", e => { cfg.recognition.acoustid_key = e.target.value.trim(); setDirty(true); });
  $("#sp-connect").addEventListener("click", spotifyConnect);
  $("#sp-finish").addEventListener("click", spotifyFinish);
  $("#sp-disconnect").addEventListener("click", spotifyDisconnect);
}

function numField(labelKey, value, onChange, attrs = {}) {
  return el("label", { class: "field" },
    el("span", { text: t(labelKey) }),
    el("input", { type: "number", value: value ?? "", ...attrs,
      oninput: e => { onChange(e.target.value === "" ? null : Number(e.target.value)); setDirty(true); } }));
}
function textField(labelKey, value, onChange, attrs = {}) {
  return el("label", { class: "field" },
    el("span", { text: t(labelKey) }),
    el("input", { type: "text", value: value ?? "", ...attrs,
      oninput: e => { onChange(e.target.value); setDirty(true); } }));
}

function renderOutputs() {
  const box = $("#outputs-list");
  box.innerHTML = "";
  cfg.outputs.forEach((o, idx) => {
    const card = el("div", { class: "subcard" },
      el("div", { class: "grid fields3" },
        textField("set.out.name", o.name, v => { o.name = v; renderGroups(); }),
        textField("set.out.host", o.host, v => { o.host = v; }, { placeholder: "192.168.1.50", inputmode: "decimal" }),
        numField("set.out.port", o.port, v => { o.port = v; }, { min: 1, max: 65535 }),
        numField("set.out.leds", o.leds, v => { o.leds = v; }, { min: 1 }),
        numField("set.out.start", o.start, v => { o.start = v; }, { min: 0 }),
      ),
      el("button", { class: "btn danger small-btn", text: t("set.out.remove"),
        onclick: () => { cfg.outputs.splice(idx, 1); setDirty(true); renderOutputs(); renderGroups(); } }));
    box.append(card);
  });
}

// Single-colour lamps (corner lamps): type blebox | wled | udp_rgb, role left | right | center
const LAMP_PORTS = { blebox: 80, wled: 4048, udp_rgb: 8792 };
function renderLamps() {
  const box = $("#lamps-list");
  if (!box) return;
  box.innerHTML = "";
  cfg.lamps = cfg.lamps || [];
  cfg.lamps.forEach((l, idx) => {
    const typeSel = el("select", { onchange: e => {
      const old = l.type; l.type = e.target.value;
      if (!l.port || l.port === LAMP_PORTS[old]) l.port = LAMP_PORTS[l.type];
      if (l.type === "wled" && !l.leds) l.leds = 30;
      if (l.type !== "wled") delete l.leds;
      setDirty(true); renderLamps();
    } });
    for (const ty of ["blebox", "wled", "udp_rgb"]) typeSel.append(el("option", { value: ty, text: t("set.lamp.type." + ty) }));
    typeSel.value = l.type || "blebox";
    const roleSel = el("select", { onchange: e => { l.role = e.target.value; setDirty(true); } });
    for (const r of ["left", "right", "center"]) roleSel.append(el("option", { value: r, text: t("role." + r) }));
    roleSel.value = l.role || "left";
    const fields = [
      textField("set.out.name", l.name, v => { l.name = v; }),
      el("label", { class: "field" }, el("span", { text: t("set.lamp.type") }), typeSel),
      el("label", { class: "field" }, el("span", { text: t("set.groups.role") }), roleSel),
      textField("set.out.host", l.host, v => { l.host = v; }, { placeholder: "192.168.1.60", inputmode: "decimal" }),
      numField("set.out.port", l.port, v => { l.port = v; }, { min: 1, max: 65535 }),
    ];
    if (l.type === "wled") fields.push(numField("set.out.leds", l.leds, v => { l.leds = v; }, { min: 1, max: 2000 }));
    box.append(el("div", { class: "subcard" },
      el("div", { class: "grid fields3" }, ...fields),
      el("p", { class: "muted small", text: t("set.lamp.hint." + (l.type || "blebox")) }),
      el("button", { class: "btn danger small-btn", text: t("set.out.remove"),
        onclick: () => { cfg.lamps.splice(idx, 1); setDirty(true); renderLamps(); } })));
  });
}

function drawLamps(hexes) {
  const L = $("#lamps-left"), R = $("#lamps-right");
  if (!L || !R) return;
  const lamps = (cfg && cfg.lamps) || [];
  hexes = Array.isArray(hexes) ? hexes : [];
  const sides = { left: [], right: [] };
  hexes.forEach((h, i) => {
    const role = (lamps[i] && lamps[i].role) || (i % 2 ? "right" : "left");
    (role === "right" ? sides.right : sides.left).push(h);   // center lamps are drawn on the left
  });
  const was = !L.classList.contains("hidden");
  for (const [box, list] of [[L, sides.left], [R, sides.right]]) {
    box.classList.toggle("hidden", !hexes.length);
    while (box.children.length > list.length) box.lastChild.remove();
    while (box.children.length < list.length) box.append(el("div", { class: "lamp-bar" }));
    list.forEach((h, i) => {
      const dark = parseInt(h.slice(0, 2), 16) + parseInt(h.slice(2, 4), 16) + parseInt(h.slice(4, 6), 16) < 6;
      const bar = box.children[i];
      bar.style.backgroundColor = dark ? "#1a1d28" : "#" + h;
      bar.style.boxShadow = dark ? "none" : `0 0 14px #${h}`;
    });
  }
  if (was !== !!hexes.length) sizeCanvas();   // the canvas got narrower / wider
}

function renderGroups() {
  const box = $("#groups-list");
  box.innerHTML = "";
  const outNames = cfg.outputs.map(o => o.name).filter(Boolean);
  cfg.layout.groups.forEach((g, idx) => {
    const outSel = el("select", { onchange: e => { g.output = e.target.value; setDirty(true); } });
    const names = outNames.includes(g.output) || !g.output ? outNames : [...outNames, g.output];
    for (const n of names) outSel.append(el("option", { value: n, text: n }));
    outSel.value = g.output || outNames[0] || "";
    if (!g.output && outNames[0]) g.output = outNames[0];
    const roleSel = el("select", { onchange: e => { g.role = e.target.value; setDirty(true); } });
    for (const r of ["left", "right", "top", "bottom", "center", "any"]) roleSel.append(el("option", { value: r, text: t("role." + r) }));
    roleSel.value = g.role || "any";
    const chk = (key, labelKey) => el("label", { class: "switch-row" }, el("span", { text: t(labelKey) }),
      el("input", { type: "checkbox", class: "switch", checked: !!g[key],
        onchange: e => { g[key] = e.target.checked; setDirty(true); } }));
    box.append(el("div", { class: "subcard" },
      el("div", { class: "grid fields3" },
        textField("set.groups.name", g.name, v => { g.name = v; }),
        el("label", { class: "field" }, el("span", { text: t("set.groups.output") }), outSel),
        el("label", { class: "field" }, el("span", { text: t("set.groups.role") }), roleSel),
        numField("set.groups.from", g.from, v => { g.from = v; }, { min: 0 }),
        numField("set.groups.to", g.to, v => { g.to = v; }, { min: 0 }),
      ),
      chk("vertical", "set.groups.vertical"),
      chk("reverse", "set.groups.reverse"),
      el("button", { class: "btn danger small-btn", text: t("set.out.remove"),
        onclick: () => { cfg.layout.groups.splice(idx, 1); setDirty(true); renderGroups(); } })));
  });
}

async function saveConfig() {
  if (!cfg) return;
  const errs = $("#save-errors");
  errs.innerHTML = "";
  try {
    const r = await api("config", "PUT", cfg);
    if (r && r.ok) {
      setDirty(false);
      const m = $("#save-msg");
      m.className = "small ok-text";
      m.textContent = t("set.saved");
      toast(t("set.saved"));
      loadGeometry();
    } else {
      const m = $("#save-msg");
      m.className = "small bad-text";
      m.textContent = t("set.errors");
      for (const e of (r && r.errors) || []) errs.append(el("li", { text: typeof e === "string" ? e : JSON.stringify(e) }));
    }
  } catch (e) { toast(t("err.request") + ": " + e.message, true); }
}

let brightnessTimer = null;
function onBrightness(e) {
  const v = Number(e.target.value);
  $("#brightness-val").textContent = Math.round(v / 2.55) + "%";
  if (cfg) cfg.show.brightness = v;  // keep in sync so a later save keeps it
  clearTimeout(brightnessTimer);
  brightnessTimer = setTimeout(() => {
    api("brightness", "POST", { value: v }).catch(err => toast(t("err.request") + ": " + err.message, true));
  }, 150);
}

async function testLayout() {
  try {
    await api("test_layout", "POST");
    $("#test-msg").textContent = t("set.test_started");
  } catch (e) { toast(t("err.request") + ": " + e.message, true); }
}

function bindSettings() {
  $("#brightness").addEventListener("input", onBrightness);
  $("#add-output").addEventListener("click", () => {
    const last = cfg.outputs[cfg.outputs.length - 1];
    cfg.outputs.push({ name: "WLED " + (cfg.outputs.length + 1), type: "wled_ddp", host: "", port: 4048,
      leds: last ? last.leds : 60, start: 0 });
    setDirty(true); renderOutputs(); renderGroups();
  });
  $("#add-lamp").addEventListener("click", () => {
    cfg.lamps = cfg.lamps || [];
    const roles = cfg.lamps.map(l => l.role);
    const role = !roles.includes("left") ? "left" : !roles.includes("right") ? "right" : "center";
    cfg.lamps.push({ name: (lang === "pl" ? "Lampa " : "Lamp ") + (cfg.lamps.length + 1), type: "blebox", host: "",
      port: 80, role });
    setDirty(true); renderLamps();
  });
  $$("#layout-type button").forEach(b => b.addEventListener("click", () => {
    cfg.layout.type = b.dataset.type; setDirty(true); renderConfig();
  }));
  $("#strip-center").addEventListener("input", e => { cfg.layout.strip.center = num(e.target.value); setDirty(true); });
  $$("[data-corner]").forEach(i => i.addEventListener("input", e => {
    cfg.layout.frame.corners[+i.dataset.corner] = num(e.target.value); setDirty(true);
  }));
  $("#frame-bc").addEventListener("input", e => { cfg.layout.frame.bottom_center = num(e.target.value); setDirty(true); });
  $("#add-group").addEventListener("click", () => {
    const gs = cfg.layout.groups;
    const prev = gs[gs.length - 1];
    const from = prev ? num(prev.to) + 1 : 0;
    gs.push({ name: (lang === "pl" ? "Odcinek " : "Piece ") + (gs.length + 1), output: (cfg.outputs[0] || {}).name || "",
      from, to: from + 59, role: "any", vertical: false, reverse: false });
    setDirty(true); renderGroups();
  });
  $("#audio-device").addEventListener("change", e => { cfg.audio.device = e.target.value; setDirty(true); });
  $("#audio-gain").addEventListener("input", e => { cfg.audio.gain = num(e.target.value); setDirty(true); });
  $$("#tab-settings [data-path]").forEach(i => i.addEventListener(i.type === "checkbox" ? "change" : "input", e => {
    const v = i.type === "checkbox" ? e.target.checked : num(e.target.value);
    setPath(cfg, i.dataset.path, v); setDirty(true);
  }));
  $("#cfg-language").addEventListener("change", e => { cfg.language = e.target.value; setDirty(true); setLang(e.target.value); });
  $("#save-config").addEventListener("click", saveConfig);
  $("#reload-config").addEventListener("click", loadConfig);
  $("#test-layout").addEventListener("click", testLayout);
  bindSources();
}

// ---------- effects ----------
async function loadEffects() {
  try {
    const list = await api("effects");
    effects = Array.isArray(list) ? list : [];
    renderEffects();
  } catch (e) { /* banner covers connectivity */ }
}

function renderEffects() {
  const box = $("#effects-list");
  if (!box) return;
  box.innerHTML = "";
  for (const group of ["drop", "buildup", "calm"]) {
    const items = effects.filter(e => e.group === group);
    if (!items.length) continue;
    const sec = el("div", { class: "card" }, el("h2", { text: t("eff.group." + group) }));
    for (const e of items) {
      const name = (e.name && (e.name[lang] || e.name.en)) || e.id;
      const desc = (e.description && (e.description[lang] || e.description.en)) || "";
      const badges = el("div", { class: "chips" },
        ...(e.character || []).map(c => el("span", { class: "chip chip-char-" + c, text: t("char." + c) })));
      const sw = el("input", { type: "checkbox", class: "switch", checked: e.enabled !== false, "aria-label": t("eff.enabled"),
        onchange: async ev => {
          const on = ev.target.checked;
          try { await api("effects/" + encodeURIComponent(e.id), "POST", { enabled: on }); e.enabled = on; row.classList.toggle("disabled", !on); }
          catch (err) { ev.target.checked = !on; toast(t("err.request") + ": " + err.message, true); }
        } });
      const pbtn = el("button", { class: "btn small-btn", text: t("eff.preview"), "data-effect": e.id,
        onclick: () => previewEffect(e.id) });
      const row = el("div", { class: "effect" + (e.enabled === false ? " disabled" : "") },
        el("div", { class: "effect-main" },
          el("div", { class: "effect-name", text: name }),
          el("div", { class: "muted small", text: desc }),
          badges),
        el("div", { class: "effect-actions" }, pbtn, sw));
      sec.append(row);
    }
    box.append(sec);
  }
}

async function previewEffect(id) {
  const bpm = state && state.bpm ? Math.round(state.bpm) : 120;
  try {
    await api("preview", "POST", { effect: id, seconds: PREVIEW_SECONDS, bpm });
  } catch (e) { toast(t("err.request") + ": " + e.message, true); return; }
  clearInterval(previewTimer);
  let left = PREVIEW_SECONDS;
  const update = () => {
    $$("[data-effect]").forEach(b => {
      const active = b.dataset.effect === id && left > 0;
      b.classList.toggle("active", active);
      b.textContent = active ? t("eff.previewing", { s: left }) : t("eff.preview");
    });
  };
  update();
  previewTimer = setInterval(() => { left--; update(); if (left <= 0) clearInterval(previewTimer); }, 1000);
}

// ---------- init ----------
function initFooter() {
  $("#gh-link").href = GITHUB_URL;
  $("#sup-buycoffee").href = BUYCOFFEE_URL;
  $("#share-send").href = GITHUB_URL + "/issues/new?template=learning-data.yml";
  $("#share-download").addEventListener("click", downloadShare);
  $("#model-update").addEventListener("click", updateModel);
  $("#sup-bmac").href = BMAC_URL;
  $("#sup-ghs").href = SPONSORS_URL;
}

async function init() {
  initFooter();
  let saved = null;
  try { saved = localStorage.getItem("droplight.lang"); } catch (_) {}
  lang = saved || "pl";
  applyI18n();
  $$(".tab").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
  $$("#tab-dev [data-label]").forEach(b => b.addEventListener("click", () => devLabel(b.dataset.label, b)));
  setInterval(() => { pollDev(); pollDevNow(); }, 1000);
  api("config").then(c => $("#tab-btn-dev").classList.toggle("hidden", !(c.dev && c.dev.enabled))).catch(() => {});
  $$(".lang button").forEach(b => b.addEventListener("click", () => setLang(b.dataset.lang)));
  $("#power").addEventListener("click", togglePower);
  bindSettings();
  window.addEventListener("resize", () => { if (geometry) sizeCanvas(); });
  if (!saved) {
    // No local choice yet: follow the language stored in the engine config.
    api("config").then(c => { if (c && c.language && c.language !== lang) setLang(c.language); }).catch(() => {});
  }
  pollState();
  loadEffects();
  await loadGeometry();
  pollFrame();
}

document.addEventListener("DOMContentLoaded", init);
