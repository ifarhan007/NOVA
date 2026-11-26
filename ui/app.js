/* NOVA UI logic. Talks to Python through window.pywebview.api. */
"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const api = (fn, ...a) => (window.pywebview && pywebview.api[fn]) ? pywebview.api[fn](...a) : Promise.resolve(null);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmtBytes = b => { if (!b) return "0 B"; const u = ["B", "KB", "MB", "GB", "TB"]; const i = Math.min(4, Math.floor(Math.log(b) / Math.log(1024))); return (b / 1024 ** i).toFixed(i > 1 ? 1 : 0) + " " + u[i]; };

const S = { state: "idle", speaking: false, listening: false, level: 0, gestures: false, view: "core", aiBubble: null, cpuHist: [], net: null, settings: {} };

/* ---------------- clock ---------------- */
function tickClock() {
  const d = new Date();
  $("#clock-time").textContent = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  $("#clock-date").textContent = d.toLocaleDateString([], { weekday: "short", day: "2-digit", month: "short" }).toUpperCase();
}
setInterval(tickClock, 10000); tickClock();

/* ---------------- navigation ---------------- */
$$(".nav").forEach(b => b.addEventListener("click", () => show(b.dataset.view)));
function show(view) {
  S.view = view;
  $$(".nav").forEach(b => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + view));
  if (view === "apps") loadApps();
  if (view === "files") loadFiles(S.cwd || "");
  if (view === "tasks") loadTasks();
  if (view === "system") loadSystem();
  if (view === "settings") loadSettings();
  if (view === "skills") loadSkills();
  if (view === "mind") loadMind();
}

/* ---------------- chat ---------------- */
const chat = $("#chat");
function addMsg(cls, text, src) {
  const el = document.createElement("div");
  el.className = "msg " + cls;
  el.innerHTML = (src ? `<span class="src">${esc(src)}</span>` : "") + `<span class="t">${esc(text)}</span>`;
  chat.appendChild(el);
  if (chat.children.length > 120) chat.firstChild.remove();
  chat.scrollTop = chat.scrollHeight;
  return el;
}
function log(text) {
  const el = document.createElement("div");
  const t = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  el.innerHTML = `<time>${t}</time>${esc(text)}`;
  const box = $("#log"); box.prepend(el);
  if (box.children.length > 80) box.lastChild.remove();
}
function toast(text) {
  const el = document.createElement("div");
  el.className = "toast"; el.textContent = text;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

function send(text) {
  text = (text ?? $("#cmd").value).trim();
  if (!text) return;
  $("#cmd").value = "";
  blip("send");
  api("send", text);
}
$("#btn-send").onclick = () => send();
$("#cmd").addEventListener("keydown", e => { if (e.key === "Enter") send(); if (e.key === "Escape") api("stop_speaking"); });
$("#btn-mic").onclick = () => api("mic");
$("#btn-hush").onclick = () => api("stop_speaking");
$("#new-chat").onclick = () => { chat.innerHTML = ""; api("new_chat"); };
$$("[data-cmd]").forEach(b => b.addEventListener("click", () => send(b.dataset.cmd)));
$$("[data-run]").forEach(b => b.addEventListener("click", async () => {
  const [name, args] = JSON.parse(b.dataset.run);
  const r = await api("run", name, args); if (r) { log(r); toast(r); }
}));
$("#btn-hand").onclick = () => { S.gestures = !S.gestures; $("#btn-hand").classList.toggle("on", S.gestures); api("gestures", S.gestures); };
document.addEventListener("keydown", e => {
  if (e.ctrlKey && e.code === "Space") { e.preventDefault(); api("mic"); }
  if (e.key === "/" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); $("#cmd").focus(); }
});

/* ---------------- events from Python ---------------- */
window.NOVA = {
  events(list) { for (const ev of list) handle(ev.t, ev.d); }
};
function setState(s) {
  S.state = s;
  const label = S.speaking ? "SPEAKING" : S.listening ? "LISTENING" : { idle: "STANDBY", thinking: "PROCESSING", acting: "EXECUTING", reasoning: "REASONING" }[s] || s.toUpperCase();
  $("#orb-state").textContent = label;
  $("#input-wrap").classList.toggle("busy", ["thinking", "acting", "reasoning"].includes(s));
  if (s === "idle") $("#trace").classList.add("hidden");
}
function chip(id, cls, text) {
  const c = $(id); c.className = "chip " + (cls || ""); $("em", c).textContent = text;
}
function handle(t, d) {
  switch (t) {
    case "user":
      if (d.source === "routine") addMsg("routine", d.text, "ROUTINE");
      else addMsg("user", d.text, d.source === "voice" ? "YOU · VOICE" : "YOU");
      setState("thinking"); break;
    case "assistant":
      addMsg(d.initiative ? "ai initiative" : "ai", d.text, d.initiative ? "NOVA ▸ ON ITS OWN" : "NOVA ▸");
      log("NOVA: " + d.text.slice(0, 80)); blip(d.initiative ? "wake" : "reply"); break;
    case "skills_changed": if (S.view === "skills") loadSkills(); break;
    case "thought": addThought({ t: new Date().toISOString(), kind: d.kind || "thought", text: d.text }, true); $("#cur-thought").textContent = d.text; break;
    case "mood": setMood(d.mood); break;
    case "assistant_start": S.aiBubble = addMsg("ai typing", "", "NOVA ▸"); blip("reply"); break;
    case "reasoning": {
      const tr = $("#trace"), tt = $("#trace-text");
      if (tr.classList.contains("hidden")) { tt.textContent = ""; tr.classList.remove("hidden"); }
      tt.textContent = (tt.textContent + d.text).slice(-600);
      break;
    }
    case "icons_ready": if (APPS.length) loadApps(true); break;
    case "file_icons_ready": if (S.view === "files" && d.path === S.cwd) loadFiles(S.cwd, true); break;
    case "reasoning_end": $("#trace").classList.add("hidden"); break;
    case "delta": if (S.aiBubble) { $(".t", S.aiBubble).textContent += d.text; chat.scrollTop = chat.scrollHeight; } break;
    case "assistant_end":
      if (S.aiBubble) {
        S.aiBubble.classList.remove("typing");
        const said = $(".t", S.aiBubble).textContent.trim();
        if (d.drop || !said) S.aiBubble.remove(); else log("NOVA: " + said.slice(0, 80));
        S.aiBubble = null;
      }
      break;
    case "action": {
      if (d.status === "running") { S.actEl = addMsg("action running", d.desc); }
      else if (S.actEl) { S.actEl.className = "msg action done"; S.actEl = null; log(d.result || d.desc); }
      break;
    }
    case "state": setState(d.state); break;
    case "speaking": S.speaking = d.on; setState(S.state); break;
    case "mic": {
      if (d.state === "listening" && !S.listening) blip("wake");
      S.listening = d.state === "listening";
      $("#btn-mic").classList.toggle("on", S.listening);
      if (d.state === "off") chip("#chip-mic", "err", "unavailable");
      else chip("#chip-mic", S.listening ? "live" : "ok", S.listening ? "listening" : `wake: "${S.settings.wake_word || "nova"}"`);
      setState(S.state);
      break;
    }
    case "partial": $("#partial").textContent = d.text; break;
    case "level": S.level = d.v; $("#level").style.transform = `scaleX(${Math.min(1, d.v * 1.4)})`; break;
    case "brain": brainChip(d); break;
    case "confirm": openConfirm(d.items); break;
    case "confirm_done": $("#confirm").classList.add("hidden"); break;
    case "notify": toast(d.text); log(d.text); break;
    case "gesture": log("Gesture: " + d.name); flashGesture(d.name); break;
    case "gesture_state":
      if (d.state === "error") { chip("#chip-gesture", "err", "no camera"); toast(d.detail); S.gestures = false; $("#btn-hand").classList.remove("on"); }
      else if (d.state === "on") chip("#chip-gesture", "live", d.detail && d.detail !== "none" ? d.detail.replace("_", " ") : "tracking");
      else chip("#chip-gesture", "", "off");
      break;
  }
}
function brainChip(b) {
  $("#hud-model").textContent = (b.model || "--").toUpperCase();
  $("#hud-link").textContent = b.status === "ready" ? (b.device || "LOCAL").toUpperCase() : b.status.toUpperCase();
  if (b.status === "ready") chip("#chip-brain", "ok", `${b.model} · ${b.device}`);
  else if (b.status === "error") chip("#chip-brain", "err", "offline");
  else chip("#chip-brain", "warn", "loading model…");
  $("#brain-engine").textContent = b.engine || "-";
  $("#brain-model").textContent = b.model || "-";
  $("#brain-device").textContent = b.device || "-";
  if (b.status === "error" && b.error) log("Brain: " + b.error);
}
function flashGesture(name) { $("#partial").textContent = "✋ " + name; setTimeout(() => { if ($("#partial").textContent.startsWith("✋")) $("#partial").textContent = ""; }, 1500); }

/* ---------------- confirm ---------------- */
function openConfirm(items) {
  blip("confirm");
  $("#confirm-items").innerHTML = items.map(i => `<li>${esc(i)}</li>`).join("");
  $("#confirm").classList.remove("hidden");
}
$("#confirm-yes").onclick = () => { $("#confirm").classList.add("hidden"); api("confirm", true); };
$("#confirm-no").onclick = () => { $("#confirm").classList.add("hidden"); api("confirm", false); };

/* ---------------- arc reactor core (canvas) ----------------
   Layers: glow, tick ring, segmented rotating rings, radial voice spectrum, orbiting nodes,
   particle sphere and a hex core. ~250 primitives/frame, paused when hidden or off-screen. */
const orb = $("#orb"), ctx = orb.getContext("2d");
let W = 0, H = 0, DPR = 1;
function sizeOrb() { DPR = Math.min(2, window.devicePixelRatio || 1); W = orb.clientWidth; H = orb.clientHeight; orb.width = W * DPR; orb.height = H * DPR; ctx.setTransform(DPR, 0, 0, DPR, 0, 0); }
new ResizeObserver(sizeOrb).observe(orb);
const PTS = Array.from({ length: 110 }, (_, i) => {
  const y = 1 - (i / 109) * 2, r = Math.sqrt(1 - y * y), th = i * 2.39996;
  return [Math.cos(th) * r, y, Math.sin(th) * r];
});
const BARS = 72, spec = new Float32Array(BARS);
const NODES = [{ r: 1.62, s: 0.9, o: 0 }, { r: 1.62, s: 0.9, o: Math.PI }, { r: 1.9, s: -0.55, o: 1.2 }];
let rot = 0, energy = 0, lastT = performance.now(), lastDraw = 0;
function accentRGB() { const c = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim(); const n = parseInt(c.slice(1), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
let RGB = accentRGB();
const PURPLE = [150, 110, 255];

function segRing(cx, cy, rad, segs, gap, a0, width, col) {
  const step = (Math.PI * 2) / segs;
  ctx.lineWidth = width; ctx.strokeStyle = col; ctx.beginPath();
  for (let i = 0; i < segs; i++) { const s = a0 + i * step; ctx.moveTo(cx + Math.cos(s) * rad, cy + Math.sin(s) * rad); ctx.arc(cx, cy, rad, s, s + step * (1 - gap)); }
  ctx.stroke();
}
function frame(t) {
  requestAnimationFrame(frame);
  if (document.hidden || S.view !== "core" || !W) { lastT = t; return; }
  const busy = S.state === "thinking" || S.state === "acting" || S.state === "reasoning";
  // full 60 fps only while something is happening; the slow idle drift looks the same at 20 fps
  // (10 fps while you're in another app), which cuts the window's idle CPU use by ~3x
  const active = busy || S.speaking || S.listening || energy > 0.13;
  const gap = active ? 0 : document.hasFocus() ? 48 : 98;
  if (t - lastDraw < gap) return;
  lastDraw = t;
  const dt = Math.min(110, t - lastT); lastT = t;
  {
    const target = S.speaking ? 0.6 + Math.sin(t / 85) * 0.25 : S.listening ? 0.3 + S.level * 1.7 : busy ? 0.5 : 0.1;
    energy += (target - energy) * 0.1;
    rot += dt * (busy ? 0.0019 : 0.0004 + energy * 0.0011);
    const cx = W / 2, cy = H / 2, R = Math.min(W, H) * 0.22;
    const [r, g, b] = S.state === "reasoning" ? PURPLE : RGB;
    const C = a => `rgba(${r},${g},${b},${a})`;
    ctx.clearRect(0, 0, W, H);

    // glow
    const grd = ctx.createRadialGradient(cx, cy, R * 0.15, cx, cy, R * 2.1);
    grd.addColorStop(0, C(0.2 + energy * 0.28)); grd.addColorStop(0.45, C(0.05)); grd.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = grd; ctx.fillRect(0, 0, W, H);

    // outer tick ring (static) + bearing marks
    ctx.strokeStyle = C(0.22); ctx.lineWidth = 1; ctx.beginPath();
    for (let i = 0; i < 120; i++) {
      const a = (i / 120) * Math.PI * 2, long = i % 10 === 0, r1 = R * 2.08, r2 = R * (long ? 1.98 : 2.03);
      ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1); ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2);
    }
    ctx.stroke();

    // segmented rotating rings
    segRing(cx, cy, R * 1.82, 3, 0.18, -rot * 0.6, 1.4, C(0.45));
    segRing(cx, cy, R * 1.7, 48, 0.45, rot * 1.3, 4, C(0.18 + energy * 0.25));
    segRing(cx, cy, R * 1.45, 6, 0.3, -rot * 2.1, 1.2, C(0.5));
    // sweeping arc (radar)
    ctx.lineWidth = 2; ctx.strokeStyle = C(0.85); ctx.beginPath();
    ctx.arc(cx, cy, R * 1.58, rot * 3, rot * 3 + 0.5 + energy * 1.4); ctx.stroke();

    // radial voice spectrum
    for (let i = 0; i < BARS; i++) {
      const n = Math.abs(Math.sin(i * 1.7 + t / 140) * Math.sin(i * 0.37 - t / 230));
      spec[i] += (n * energy - spec[i]) * 0.3;
    }
    ctx.lineWidth = 2; ctx.strokeStyle = C(0.75); ctx.beginPath();
    for (let i = 0; i < BARS; i++) {
      const a = (i / BARS) * Math.PI * 2 - Math.PI / 2, r1 = R * 1.15, r2 = r1 + 3 + spec[i] * R * 0.38;
      ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1); ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2);
    }
    ctx.stroke();

    // orbiting nodes
    for (const nd of NODES) {
      const a = rot * nd.s * 2 + nd.o, x = cx + Math.cos(a) * R * nd.r, y = cy + Math.sin(a) * R * nd.r;
      ctx.fillStyle = C(0.95); ctx.beginPath(); ctx.arc(x, y, 2.6, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = C(0.18); ctx.beginPath(); ctx.arc(x, y, 7, 0, Math.PI * 2); ctx.fill();
    }

    // particle sphere
    const cr = Math.cos(rot), sr = Math.sin(rot), ct = Math.cos(0.4), st = Math.sin(0.4);
    for (let i = 0; i < PTS.length; i++) {
      const [x, y, z] = PTS[i];
      const wob = 1 + energy * 0.14 * Math.sin(t / 150 + i * 0.7);
      const x1 = x * cr - z * sr; let z1 = x * sr + z * cr;
      const y1 = y * ct - z1 * st; z1 = y * st + z1 * ct;
      const px = cx + x1 * R * 0.95 * wob, py = cy + y1 * R * 0.95 * wob, s = 0.8 + (z1 + 1) * 0.9;
      ctx.fillStyle = C(0.2 + (z1 + 1) * 0.35); ctx.fillRect(px - s / 2, py - s / 2, s, s);
    }

    // hex core
    const hr = R * (0.34 + energy * 0.06);
    ctx.lineWidth = 1.6; ctx.strokeStyle = C(0.9); ctx.fillStyle = C(0.08 + energy * 0.2); ctx.beginPath();
    for (let i = 0; i < 6; i++) { const a = Math.PI / 6 + i * Math.PI / 3 + rot * 0.5; const fn = i ? "lineTo" : "moveTo"; ctx[fn](cx + Math.cos(a) * hr, cy + Math.sin(a) * hr); }
    ctx.closePath(); ctx.fill(); ctx.stroke();
    ctx.fillStyle = C(0.55 + energy * 0.45); ctx.beginPath(); ctx.arc(cx, cy, hr * 0.32, 0, Math.PI * 2); ctx.fill();
  }
}
requestAnimationFrame(frame);

// "calm" mode: while you're in another app and NOVA is idle, decorative CSS animations pause.
// (Any running CSS animation makes the window redraw 60 times a second, which costs CPU.)
setInterval(() => {
  const busy = S.state === "thinking" || S.state === "acting" || S.state === "reasoning";
  const calm = !document.hasFocus() && !busy && !S.speaking && !S.listening;
  if (document.body.classList.contains("calm") !== calm) document.body.classList.toggle("calm", calm);
}, 500);

/* ---------------- interface sounds (synthesised, no files) ---------------- */
let AC = null;
function blip(kind) {
  if (S.settings.ui_sounds === false) return;
  try {
    AC = AC || new AudioContext();
    const o = AC.createOscillator(), gn = AC.createGain(), now = AC.currentTime;
    const p = { send: [880, 1320, 0.05], reply: [660, 990, 0.06], wake: [520, 1040, 0.09], confirm: [440, 330, 0.12], tick: [1500, 1500, 0.02], boot: [220, 880, 0.35] }[kind] || [800, 800, 0.04];
    o.type = kind === "confirm" ? "triangle" : "sine";
    o.frequency.setValueAtTime(p[0], now); o.frequency.exponentialRampToValueAtTime(p[1], now + p[2]);
    gn.gain.setValueAtTime(0.0001, now); gn.gain.exponentialRampToValueAtTime(0.06, now + 0.01); gn.gain.exponentialRampToValueAtTime(0.0001, now + p[2] + 0.06);
    o.connect(gn).connect(AC.destination); o.start(now); o.stop(now + p[2] + 0.08);
  } catch (e) { /* audio not available */ }
}

/* ---------------- vitals ---------------- */
function ring(id, v, label) {
  const el = $(id); if (v == null) { $("b", el).textContent = "AC"; $(".fg", el).style.strokeDashoffset = 0; return; }
  $(".fg", el).style.strokeDashoffset = 100.5 * (1 - v / 100);
  $("b", el).textContent = Math.round(v) + (label || "");
  el.classList.toggle("hot", v > 88);
}
const spark = $("#spark"), sctx = spark.getContext("2d");
function drawSpark() {
  const w = spark.clientWidth, h = 46; spark.width = w * DPR; spark.height = h * DPR; sctx.setTransform(DPR, 0, 0, DPR, 0, 0);
  const d = S.cpuHist; if (d.length < 2) return;
  const [r, g, b] = RGB;
  sctx.beginPath();
  d.forEach((v, i) => { const x = (i / 59) * w, y = h - 3 - (v / 100) * (h - 6); i ? sctx.lineTo(x, y) : sctx.moveTo(x, y); });
  sctx.strokeStyle = `rgba(${r},${g},${b},.9)`; sctx.lineWidth = 1.4; sctx.stroke();
  sctx.lineTo(((d.length - 1) / 59) * w, h); sctx.lineTo(0, h); sctx.closePath();
  sctx.fillStyle = `rgba(${r},${g},${b},.08)`; sctx.fill();
}
async function pollStats() {
  if (!document.hidden) {
    const s = await api("stats");
    if (s) {
      ring("#r-cpu", s.cpu); ring("#r-ram", s.ram); ring("#r-disk", s.disk); ring("#r-bat", s.battery);
      S.cpuHist.push(s.cpu); if (S.cpuHist.length > 60) S.cpuHist.shift(); drawSpark();
      if (S.net) { $("#net-up").textContent = fmtBytes((s.net_sent - S.net.s) / 2); $("#net-down").textContent = fmtBytes((s.net_recv - S.net.r) / 2); }
      S.net = { s: s.net_sent, r: s.net_recv };
      const h = Math.floor(s.uptime / 3600), m = Math.floor(s.uptime % 3600 / 60); $("#uptime").textContent = `${h}h${m}m`;
      if (!S.dragVol) { for (const id of ["vol", "vol2"]) { const el = $("#" + id); el.value = s.volume.level; fillRange(el); $("#" + id + "-v").textContent = s.volume.muted ? "M" : s.volume.level; } }
    }
  }
  setTimeout(pollStats, 2000);
}
let volTimer;
for (const id of ["vol", "vol2"]) {
  const el = $("#" + id);
  el.addEventListener("input", () => {
    S.dragVol = true; $("#" + id + "-v").textContent = el.value;
    clearTimeout(volTimer); volTimer = setTimeout(() => { api("run", "set_volume", { level: +el.value }); S.dragVol = false; }, 120);
  });
}
let briTimer;
$("#bri").addEventListener("input", e => { $("#bri-v").textContent = e.target.value; clearTimeout(briTimer); briTimer = setTimeout(async () => { const r = await api("run", "set_brightness", { level: +e.target.value }); if (r && r.includes("doesn't")) toast(r); }, 200); });

/* ---------------- apps ---------------- */
let APPS = [];
const HUES = [186, 260, 150, 30, 330, 210, 90];
async function loadApps(refresh) {
  if (!APPS.length || refresh) APPS = (await api("apps", !!refresh)) || [];
  renderApps();
}
function renderApps() {
  const q = $("#app-search").value.toLowerCase();
  const list = APPS.filter(a => a.name.toLowerCase().includes(q));
  $("#app-grid").innerHTML = list.map((a, i) => {
    const h = HUES[a.name.charCodeAt(0) % HUES.length];
    const ic = a.icon
      ? `<div class="ic img"><img src="${esc(a.icon)}" alt="" loading="lazy" decoding="async"></div>`
      : `<div class="ic" style="background:hsl(${h} 90% 62%)">${esc(a.name[0].toUpperCase())}</div>`;
    return `<button class="app" data-i="${APPS.indexOf(a)}" title="${esc(a.name)}">${ic}<span>${esc(a.name)}</span></button>`;
  }).join("") || `<div class="muted">No apps match.</div>`;
}
$("#app-search").addEventListener("input", renderApps);
$("#app-search").addEventListener("keydown", e => { if (e.key === "Enter") { const f = $(".app", $("#app-grid")); f && f.click(); } });
$("#app-refresh").onclick = () => loadApps(true);
$("#app-grid").addEventListener("click", e => { const b = e.target.closest(".app"); if (b) { const a = APPS[+b.dataset.i]; api("launch", a.path); log("Launched " + a.name); } });

/* ---------------- files ---------------- */
const FILE_ICON = `<svg class="fi" viewBox="0 0 24 24"><path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/></svg>`;
const DIR_ICON = `<svg class="fi dir" viewBox="0 0 24 24"><path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2h8.5A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/></svg>`;
S.fileView = localStorage.getItem("nova.fileView") || "list";
function fileIcon(f) {
  if (!f.icon) return f.dir ? DIR_ICON : FILE_ICON;
  const thumb = f.icon.includes("/t_");
  return `<img class="fimg${thumb ? " thumb" : ""}" src="${esc(f.icon)}" alt="" loading="lazy" decoding="async">`;
}
async function loadFiles(path, keepScroll) {
  const d = await api("files", path);
  if (!d) return;
  if (d.error) { toast(d.error); return; }
  const box = $("#file-list"), scroll = keepScroll ? box.scrollTop : 0;
  S.cwd = d.path; S.parent = d.parent; S.items = d.items;
  const parts = d.path.split("\\").filter(Boolean);
  $("#crumbs").innerHTML = parts.map((p, i) => `<button data-p="${esc(parts.slice(0, i + 1).join("\\") + (i === 0 ? "\\" : ""))}">${esc(p)}</button>`).join("<i>›</i>");
  box.classList.toggle("grid", S.fileView === "grid");
  $("#file-view").textContent = S.fileView === "grid" ? "▤ List" : "▦ Grid";
  box.innerHTML = d.items.map((f, i) => S.fileView === "grid"
    ? `<div class="ftile" data-i="${i}" title="${esc(f.name)}"><div class="fpic">${fileIcon(f)}</div><span class="n">${esc(f.name)}</span><button class="del" title="Delete">✕</button></div>`
    : `<div class="frow" data-i="${i}">${fileIcon(f)}<span class="n">${esc(f.name)}</span>
    <span class="s">${f.dir ? "" : fmtBytes(f.size)}</span><span class="d">${new Date(f.mtime * 1000).toLocaleDateString()}</span>
    <button class="del" title="Delete">✕</button></div>`).join("") || `<div class="muted" style="padding:14px">This folder is empty.</div>`;
  box.scrollTop = scroll;
}
$("#file-view").onclick = () => {
  S.fileView = S.fileView === "grid" ? "list" : "grid";
  localStorage.setItem("nova.fileView", S.fileView);
  loadFiles(S.cwd);
};
async function loadPlaces() {
  const home = ["Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"];
  const drives = (await api("drives")) || [];
  $("#places").innerHTML = home.map(h => `<button data-p="${h.toLowerCase()}">${h}</button>`).join("") +
    `<div class="sep">DRIVES</div>` + drives.map(d => `<button data-p="${esc(d.path)}">${esc(d.path)} <span class="muted">${fmtBytes(d.free)} free</span></button>`).join("");
}
$("#crumbs").addEventListener("click", e => { const b = e.target.closest("button"); if (b) loadFiles(b.dataset.p); });
$("#places").addEventListener("click", e => { const b = e.target.closest("button"); if (b) loadFiles(b.dataset.p); });
$("#file-list").addEventListener("dblclick", e => {
  const r = e.target.closest("[data-i]"); if (!r) return;
  const f = S.items[+r.dataset.i]; f.dir ? loadFiles(f.path) : api("open_path", f.path);
});
$("#file-list").addEventListener("click", e => {
  if (!e.target.classList.contains("del")) return;
  const f = S.items[+e.target.closest("[data-i]").dataset.i];
  api("send", `delete "${f.path}"`);
  show("core");
});
$("#file-up").onclick = () => S.parent && loadFiles(S.parent);
$("#file-explorer").onclick = () => S.cwd && api("open_path", S.cwd);
$("#file-newfolder").onclick = async () => {
  let n = 1, name = "New folder";
  while (S.items.some(i => i.name === name)) name = `New folder (${++n})`;
  await api("run", "create_folder", { path: S.cwd + "\\" + name }); loadFiles(S.cwd);
};

/* ---------------- skills ---------------- */
async function loadSkills() {
  const d = await api("skills_data"); if (!d) return;
  S.skills = d;
  $("#cmd-count").textContent = d.commands.length + " learned";
  $("#rt-count").textContent = d.schedules.length + " scheduled";
  $("#cmd-list").innerHTML = d.commands.map(c => `
    <div class="skill${c.enabled ? "" : " off"}" data-kind="command" data-id="${c.id}">
      <div class="sk-main"><b>“${esc(c.trigger)}”</b><span>${esc(c.summary)}</span><small>learned ${esc(c.created)} · used ${c.runs || 0}×</small></div>
      <div class="sk-btns"><button data-a="run" title="Run now">▶</button><button data-a="${c.enabled ? "disable" : "enable"}" title="${c.enabled ? "Disable" : "Enable"}">${c.enabled ? "On" : "Off"}</button><button data-a="delete" class="k" title="Delete">✕</button></div>
    </div>`).join("") || `<div class="muted empty">No commands yet. Teach one above: say <b>“when I say …, do …”</b>.</div>`;
  $("#rt-list").innerHTML = d.schedules.map(s => `
    <div class="skill${s.enabled ? "" : " off"}" data-kind="schedule" data-id="${s.id}">
      <div class="sk-main"><b>${esc(s.when)}</b><span>${esc(s.actions)}</span><small>${s.last_run ? "last ran " + esc(s.last_run) : "hasn't run yet"}</small></div>
      <div class="sk-btns"><button data-a="run" title="Run now">▶</button><button data-a="${s.enabled ? "disable" : "enable"}">${s.enabled ? "On" : "Off"}</button><button data-a="delete" class="k" title="Delete">✕</button></div>
    </div>`).join("") || `<div class="muted empty">No routines yet. Try <b>“every morning at 9 tell me the weather”</b>.</div>`;
}
for (const id of ["#cmd-list", "#rt-list"]) {
  $(id).addEventListener("click", async e => {
    const b = e.target.closest("button[data-a]"); if (!b) return;
    const row = b.closest(".skill");
    await api("skill_action", row.dataset.kind, row.dataset.id, b.dataset.a);
    blip("tick"); if (b.dataset.a === "run") show("core"); else loadSkills();
  });
}
$("#skills-undo").onclick = async () => { const r = await api("skill_action", "", "", "undo"); if (r) toast(r); loadSkills(); };
$("#teach-btn").onclick = () => { const t = $("#teach-input").value.trim(); if (!t) return; $("#teach-input").value = ""; send(t); setTimeout(loadSkills, 900); };
$("#teach-input").addEventListener("keydown", e => { if (e.key === "Enter") $("#teach-btn").click(); });
$$("[data-teach]").forEach(b => b.addEventListener("click", () => { $("#teach-input").value = b.dataset.teach; $("#teach-input").focus(); }));

/* ---------------- mind ---------------- */
const MOOD_COLORS = { calm: "var(--ok)", focused: "var(--accent)", strained: "var(--danger)", resting: "var(--accent-2)", tired: "var(--warn)" };
function setMood(m) { const el = $("#mood"); el.textContent = (m || "calm").toUpperCase(); el.style.color = MOOD_COLORS[m] || "var(--ok)"; S.mood = m; }
function addThought(e, live) {
  const box = $("#journal"); if (!box) return;
  const el = document.createElement("div");
  el.className = "jrow " + e.kind;
  const tag = { thought: "THOUGHT", reflection: "REFLECTION", memory: "MEMORY", wake: "WAKE" }[e.kind] || e.kind.toUpperCase();
  el.innerHTML = `<time>${esc((e.t || "").slice(11, 16))}</time><em>${tag}</em><span>${esc(e.text)}</span>`;
  live ? box.prepend(el) : box.appendChild(el);
  if (box.children.length > 120) box.lastChild.remove();
}
async function loadMind() {
  const [st, j] = await Promise.all([api("mind_state"), api("journal", 60)]);
  if (st) {
    setMood(st.mood); $("#cur-thought").textContent = st.thought; $("#initiative").value = st.initiative || "normal";
    const cells = [["Awake", st.awake_minutes + " min"], ["Born", st.born], ["Brain", st.model], ["Runs on", st.device],
      ["Abilities", st.tools], ["Commands", st.commands], ["Routines", st.routines], ["Memories", st.memories],
      ["Conversations", st.conversations], ["My memory use", st.my_memory_mb + " MB"], ["PC memory free", st.ram_free_gb + " GB"], ["You idle", st.user_idle_min + " min"]];
    $("#self-grid").innerHTML = cells.map(([k, v]) => `<div><span>${k}</span><b>${esc(v)}</b></div>`).join("");
  }
  $("#journal").innerHTML = "";
  (j || []).forEach(e => addThought(e, false));
  if (!(j || []).length) $("#journal").innerHTML = `<div class="muted empty">No thoughts yet. NOVA thinks once a minute.</div>`;
}
$("#initiative").addEventListener("change", async e => { S.settings = await api("save_settings", { initiative: e.target.value }) || S.settings; toast("Initiative: " + e.target.selectedOptions[0].text); });
setInterval(() => { if (S.view === "mind" && !document.hidden) api("mind_state").then(st => { if (st) loadMindStats(st); }); }, 10000);
function loadMindStats(st) {
  setMood(st.mood);
  const v = { "Awake": st.awake_minutes + " min", "Conversations": st.conversations, "PC memory free": st.ram_free_gb + " GB", "You idle": st.user_idle_min + " min", "My memory use": st.my_memory_mb + " MB" };
  $$("#self-grid > div").forEach(c => { const k = $("span", c).textContent; if (k in v) $("b", c).textContent = v[k]; });
}

/* ---------------- tasks ---------------- */
async function loadTasks() {
  const [wins, procs] = await Promise.all([api("windows"), api("processes")]);
  $("#win-list").innerHTML = (wins || []).map(w => `<div class="lrow"><span class="n" title="${esc(w.title)}">${esc(w.title)}</span>
    <button data-a="focus">Show</button><button data-a="minimize">Min</button><button class="k" data-a="close">Close</button></div>`).join("");
  $$("#win-list .lrow").forEach((row, i) => row.addEventListener("click", async e => {
    const a = e.target.dataset.a; if (!a) return; await api("window_action", wins[i].title, a); setTimeout(loadTasks, 400);
  }));
  $("#proc-list").innerHTML = (procs || []).map(p => `<div class="lrow"><span class="n">${esc(p.name)}</span><span class="m">${fmtBytes(p.mem)}</span><span class="m">PID ${p.pid}</span><button class="k" data-pid="${p.pid}" data-n="${esc(p.name)}">End</button></div>`).join("");
}
// End = only this one process (by PID), and NOVA asks for confirmation first
$("#proc-list").addEventListener("click", e => { const pid = e.target.dataset.pid; if (pid) { api("send", `end process ${pid}`); setTimeout(loadTasks, 1500); } });
$("#tasks-refresh").onclick = loadTasks;

/* ---------------- system ---------------- */
async function loadSystem() {
  const b = await api("brightness");
  if (b != null) { $("#bri").value = b; fillRange($("#bri")); $("#bri-v").textContent = b; } else { $("#bri-v").textContent = "n/a"; }
  const drives = (await api("drives")) || [];
  $("#drive-list").innerHTML = drives.map(d => `<div class="drive"><div style="display:flex;justify-content:space-between"><span>${esc(d.path)}</span><span class="muted">${fmtBytes(d.free)} free of ${fmtBytes(d.total)}</span></div><div class="bar"><i style="width:${d.percent}%"></i></div></div>`).join("");
}

/* ---------------- settings ---------------- */
const SKEYS = ["user_name", "location", "wake_word", "wake_word_enabled", "voice_reply", "ui_sounds", "tts_voice", "tts_rate", "hearing", "remote_enabled", "engine", "model", "reasoning", "confirm_risky", "camera_index", "gesture_sensitivity", "accent"];
const THEMES = [["#00e5ff", "Cyan"], ["#ff2b4e", "Crimson"], ["#ffb627", "Gold"], ["#a06bff", "Violet"], ["#2bffa0", "Emerald"], ["#e8f4ff", "Ice"]];
$("#swatches").innerHTML = THEMES.map(([c, n]) => `<button class="swatch" title="${n}" data-c="${c}" style="background:${c}"></button>`).join("");
$("#swatches").addEventListener("click", e => {
  const b = e.target.closest(".swatch"); if (!b) return;
  $("#s-accent").value = b.dataset.c; applyAccent(b.dataset.c); blip("tick");
});
async function loadSettings() {
  const st = await api("status"); if (!st) return;
  S.settings = st.settings;
  $("#s-tts_voice").innerHTML = `<option value="">Automatic (natural voice)</option>` + (st.voices || []).map(v => `<option value="${esc(v.id)}">${esc(v.name)}</option>`).join("");
  const models = st.models && st.models.length ? st.models : [st.settings.model];
  if (!models.includes(st.settings.model)) models.unshift(st.settings.model);
  $("#s-model").innerHTML = models.map(m => `<option value="${esc(m)}">${esc(m)}${MODEL_NOTES[m.split(":")[0] + ":" + (m.split(":")[1] || "")] || ""}</option>`).join("");
  for (const k of SKEYS) {
    const el = $("#s-" + k); if (!el) continue;
    if (el.type === "checkbox") el.checked = st.settings[k] !== false && !!st.settings[k]; else el.value = st.settings[k] ?? "";
  }
  brainChip(st.brain);
  $$("input[type=range]").forEach(fillRange);
  showRemote(await api("remote_info"));
}
function showRemote(r) {
  const box = $("#remote-info"); if (!box || !r) return;
  box.innerHTML = r.running
    ? `On your phone (same Wi-Fi), open<br><b class="remote-url">${esc(r.url)}</b><br>PIN <b class="remote-pin">${esc(r.pin)}</b>
       <button class="ghost" id="remote-newpin" style="margin-left:8px">New PIN</button>
       <div class="muted" style="margin-top:6px">If Windows asks about network access, allow it on private networks.</div>`
    : (r.error ? `Couldn't start: ${esc(r.error)}` : `Off. Turn it on and press Save to control NOVA from your phone.`);
  const b = $("#remote-newpin"); if (b) b.onclick = async () => showRemote(await api("remote_new_pin"));
}
const MODEL_NOTES = { "qwen3:1.7b": "  · smart (recommended)", "qwen3:4b": "  · smartest, needs 8 GB+ RAM", "qwen3.5:4b": "  · newest, needs 8 GB+ RAM", "qwen2.5:1.5b": "  · fastest, basic" };
$("#save-settings").onclick = async () => {
  const ch = {};
  for (const k of SKEYS) {
    const el = $("#s-" + k); if (!el) continue;
    ch[k] = el.type === "checkbox" ? el.checked : el.type === "range" || el.type === "number" ? +el.value : el.value;
  }
  S.settings = await api("save_settings", ch) || S.settings;
  setTimeout(async () => showRemote(await api("remote_info")), 400);
  blip("send");
  $("#save-msg").textContent = "Configuration saved."; setTimeout(() => $("#save-msg").textContent = "", 2500);
};
function applyAccent(c) {
  const n = parseInt(c.slice(1), 16);
  document.documentElement.style.setProperty("--accent", c);
  document.documentElement.style.setProperty("--accent-rgb", `${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}`);
  RGB = accentRGB();
  $$(".swatch").forEach(s => s.classList.toggle("on", s.dataset.c.toLowerCase() === c.toLowerCase()));
}
/* filled range tracks */
function fillRange(el) { const p = ((el.value - el.min) / (el.max - el.min)) * 100; el.style.setProperty("--fill", p + "%"); }
document.addEventListener("input", e => { if (e.target.type === "range") fillRange(e.target); });

/* ---------------- boot sequence ---------------- */
const BOOT_LINES = ["Initialising neural core", "Calibrating voice matrix", "Linking system controls", "Loading gesture tracker", "Establishing secure local link"];
async function bootSequence() {
  const log = $("#boot-log"), fill = $("#boot-fill");
  blip("boot");
  for (let i = 0; i < BOOT_LINES.length; i++) {
    const d = document.createElement("div"); d.textContent = BOOT_LINES[i]; log.appendChild(d);
    await new Promise(r => setTimeout(r, 240));
    d.classList.add("ok"); fill.style.width = ((i + 1) / BOOT_LINES.length) * 100 + "%";
  }
  await new Promise(r => setTimeout(r, 250));
  $("#boot").classList.add("done");
}
const booting = bootSequence();

window.addEventListener("pywebviewready", async () => {
  const st = await api("status");
  if (st) {
    S.settings = st.settings; applyAccent(st.settings.accent || "#00e5ff"); brainChip(st.brain);
    if (!st.mic_ok && st.mic_error) chip("#chip-mic", "err", "unavailable");
    else chip("#chip-mic", "ok", `wake: "${st.settings.wake_word}"`);
    await booting;
    const who = st.settings.user_name ? `, ${st.settings.user_name}` : "";
    const h = new Date().getHours(), greet = h < 5 ? "Working late" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
    addMsg("ai", `${greet}${who}. All systems online. Say "${st.settings.wake_word}" and a command, press Ctrl+Space, or type below.`, "NOVA ▸");
  }
  $$("input[type=range]").forEach(fillRange);
  loadPlaces(); pollStats();
});
