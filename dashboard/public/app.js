// PM1630 private dashboard (POC). Reads Firestore database `pm1630` live. The only write is acknowledging an
// alarm (open item 31), limited by firestore.rules to acknowledged / acknowledged_by / acknowledged_at.
// Firebase config comes from Firebase Hosting's reserved /__/firebase/init.json (nothing project-specific in this repo).
import { initializeApp } from "https://www.gstatic.com/firebasejs/10.12.2/firebase-app.js";
import { getAuth, GoogleAuthProvider, signInWithPopup, signOut, onAuthStateChanged }
  from "https://www.gstatic.com/firebasejs/10.12.2/firebase-auth.js";
import { getFirestore, collection, doc, getDoc, onSnapshot, query, where, orderBy, limit, Timestamp,
  updateDoc, serverTimestamp }
  from "https://www.gstatic.com/firebasejs/10.12.2/firebase-firestore.js";

const $ = (id) => document.getElementById(id);
const STALE_S = 180;            // matches the bridge's "no readings > 180 s" stall rule
const state = { device: null, hours: 3, minutes: [], dev: null, alarms: [], unsub: [] };

const cfg = await fetch("/__/firebase/init.json").then((r) => r.json());
const app = initializeApp(cfg);
const auth = getAuth(app);
const db = getFirestore(app, "pm1630");

// ---------- formatting ----------
const fmtTime = (d) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const fmtDT = (d) => d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
const esc = (v) => String(v ?? "—").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, dp) => (v === null || v === undefined || Number.isNaN(v) ? "—" : Number(v).toFixed(dp));
const toDate = (t) => (t && t.toDate ? t.toDate() : t ? new Date(t) : null);
function ago(d) {
  if (!d) return "never";
  const s = Math.max(0, Math.round((Date.now() - d.getTime()) / 1000));
  if (s < 90) return `${s} s ago`;
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  return `${(s / 3600).toFixed(1)} h ago`;
}
function msg(text) { $("msg").textContent = text; $("msg").hidden = !text; }
function clearSubs() { state.unsub.forEach((u) => u()); state.unsub = []; }

// ---------- auth ----------
$("signin").onclick = () => signInWithPopup(auth, new GoogleAuthProvider()).catch((e) => msg(`Sign-in failed: ${e.code || e.message}`));
$("signout").onclick = () => signOut(auth);

onAuthStateChanged(auth, async (user) => {
  clearSubs();
  $("app").hidden = true;
  $("signin").hidden = !!user;
  $("signout").hidden = !user;
  $("user").textContent = user ? user.email : "";
  if (!user) { msg("Sign in to view the dashboard. Access is limited to listed accounts."); return; }
  try {
    const a = await getDoc(doc(db, "access", user.email));
    if (!a.exists()) throw new Error("not listed");
  } catch (e) {
    msg(`${user.email} is not authorised for this dashboard.`); return;
  }
  msg("");
  $("app").hidden = false;
  start();
});

// ---------- data ----------
function start() {
  state.unsub.push(onSnapshot(collection(db, "devices"), (snap) => {
    const ids = snap.docs.map((d) => d.id).filter((id) => id !== "test-device").sort();
    const sel = $("device");
    const current = state.device || ids[0] || null;
    sel.innerHTML = ids.map((id) => `<option${id === current ? " selected" : ""}>${esc(id)}</option>`).join("");
    if (current !== state.device) selectDevice(current);
  }, (e) => msg(`Devices: ${e.code}`)));
  state.unsub.push(onSnapshot(query(collection(db, "alarms"), orderBy("ts", "desc"), limit(20)), (snap) => {
    state.alarms = snap.docs.map((d) => ({ id: d.id, ...d.data() }));
    renderAlarms();
  }, (e) => msg(`Alarms: ${e.code}`)));
}

let devUnsub = [];
function selectDevice(id) {
  devUnsub.forEach((u) => u()); devUnsub = [];
  state.device = id; state.minutes = []; state.dev = null;
  if (!id) return;
  devUnsub.push(onSnapshot(doc(db, "devices", id), (d) => { state.dev = d.data() || null; renderTiles(); }));
  subscribeMinutes();
}
function subscribeMinutes() {
  if (devUnsub[1]) { devUnsub[1](); devUnsub.length = 1; }
  const since = Timestamp.fromDate(new Date(Date.now() - state.hours * 3600e3));
  const q = query(collection(db, "devices", state.device, "minutes"), where("ts", ">=", since), orderBy("ts"), limit(2000));
  devUnsub[1] = onSnapshot(q, (snap) => {
    state.minutes = snap.docs.map((d) => { const m = d.data(); return { ...m, t: toDate(m.ts) }; });
    renderTiles(); renderCharts(); renderTable();
  }, (e) => msg(`Minutes: ${e.code}`));
}

$("device").onchange = (e) => selectDevice(e.target.value);
document.querySelectorAll(".seg button").forEach((b) => (b.onclick = () => {
  document.querySelectorAll(".seg button").forEach((x) => x.classList.toggle("on", x === b));
  state.hours = Number(b.dataset.h);
  if (state.device) subscribeMinutes();
}));
$("tableToggle").onclick = () => {
  const card = $("tableCard"); card.hidden = !card.hidden;
  $("tableToggle").textContent = card.hidden ? "Show table" : "Hide table";
};
window.addEventListener("resize", () => renderCharts());
setInterval(renderTiles, 15000);

// ---------- tiles ----------
function renderTiles() {
  const d = state.dev;
  if (!d) return;
  const seen = toDate(d.last_seen);
  const age = seen ? (Date.now() - seen.getTime()) / 1000 : Infinity;
  let label = "Online", color = "var(--good)";
  if (d.status === "offline") { label = "Offline"; color = "var(--critical)"; }
  else if (age > STALE_S) { label = "Stale — no data"; color = "var(--warning)"; }
  $("t-status").innerHTML = `<span class="status"><span class="dot" style="background:${color}"></span>${label}</span>`;
  $("t-seen").textContent = `last batch ${ago(seen)}${d.clock_suspect ? " · device clock suspect" : ""}`;
  $("t-rate").textContent = num(d.last_rate_uSvh, 3);
  $("t-rate1m").textContent = `1-min mean ${num(d.rate_mean_1m_uSvh, 3)} µSv/h · uncertainty ±${num(d.dr_statistics_pct, 0)} %`;
  $("t-dose").textContent = num(d.last_dose_uSv, 3);
  const inc = state.minutes.reduce((s, m) => s + (m.dose_increment_uSv || 0), 0);
  $("t-inc").textContent = `+${num(inc, 4)} µSv in the last ${state.hours} h`;
  $("t-batt").textContent = `Battery ${num(d.battery_pct, 0)} %`;
  $("t-alarm").textContent = `Alarm state: ${d.alarm_state || "normal"} · via ${d.collector || "—"}`;
  $("sub").textContent = `Private dashboard · ${state.device} · updated ${ago(seen)}`;
}

// ---------- charts (inline SVG, hover tooltips) ----------
const NS = "http://www.w3.org/2000/svg";
const css = (v) => getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(v).trim();
function niceMax(v) {
  if (!(v > 0)) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v))); const f = v / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
}
function el(name, attrs, parent) {
  const e = document.createElementNS(NS, name);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(e);
  return e;
}
function frame(box, yMax, yFmt, t0, t1) {
  box.innerHTML = "";
  const W = box.clientWidth, H = box.clientHeight, m = { l: 52, r: 12, t: 10, b: 26 };
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" }, box);
  const x = (t) => m.l + ((t - t0) / (t1 - t0 || 1)) * (W - m.l - m.r);
  const y = (v) => H - m.b - (v / yMax) * (H - m.t - m.b);
  const lead = Math.round(yMax / Math.pow(10, Math.floor(Math.log10(yMax))) * 10) / 10;
  const n = lead === 2 || lead === 2.5 ? 4 : 5;            // keep tick steps on round numbers
  for (let i = 0; i <= n; i++) {
    const v = (yMax * i) / n;
    el("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), stroke: i ? css("--grid") : css("--axis"), "stroke-width": 1 }, svg);
    el("text", { x: m.l - 6, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: css("--text-secondary") }, svg).textContent = yFmt(v);
  }
  const span = t1 - t0, step = span <= 2 * 3600e3 ? 15 * 60e3 : span <= 6 * 3600e3 ? 3600e3 : span <= 13 * 3600e3 ? 2 * 3600e3 : 4 * 3600e3;
  for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) {
    el("text", { x: x(t), y: H - 8, "text-anchor": "middle", "font-size": 11, fill: css("--text-secondary") }, svg).textContent = fmtTime(new Date(t));
  }
  return { svg, x, y, W, H, m };
}
const tip = $("tip");
function showTip(ev, html) {
  tip.innerHTML = html; tip.hidden = false;
  const r = tip.getBoundingClientRect();
  let left = ev.clientX + 14, top = ev.clientY - r.height - 10;
  if (left + r.width > window.innerWidth - 8) left = ev.clientX - r.width - 14;
  if (top < 8) top = ev.clientY + 16;
  tip.style.left = `${left}px`; tip.style.top = `${top}px`;
}
const hideTip = () => (tip.hidden = true);

function renderCharts() {
  const pts = state.minutes.filter((m) => m.t);
  const t1 = Date.now(), t0 = t1 - state.hours * 3600e3;
  // --- rate chart
  const rbox = $("rateChart");
  if (!pts.length) { rbox.innerHTML = `<div class="empty">No minute data in this range yet.</div>`; }
  else {
    const yMax = niceMax(Math.max(...pts.map((p) => p.rate_max_uSvh || 0)) * 1.1);
    const f = frame(rbox, yMax, (v) => v.toFixed(yMax < 1 ? 2 : 1), t0, t1);
    const segs = []; let cur = [];
    pts.forEach((p, i) => {
      if (i && p.t - pts[i - 1].t > 150e3) { segs.push(cur); cur = []; }   // gap > 2.5 min = no data, don't bridge it
      cur.push(p);
    });
    segs.push(cur);
    for (const s of segs) {
      const top = s.map((p) => `${f.x(p.t)},${f.y(p.rate_max_uSvh)}`);
      const bot = s.slice().reverse().map((p) => `${f.x(p.t)},${f.y(p.rate_min_uSvh)}`);
      el("polygon", { points: top.concat(bot).join(" "), fill: css("--series-1-band") }, f.svg);
      el("polyline", { points: s.map((p) => `${f.x(p.t)},${f.y(p.rate_mean_uSvh)}`).join(" "), fill: "none", stroke: css("--series-1"), "stroke-width": 2, "stroke-linejoin": "round" }, f.svg);
    }
    const cross = el("line", { y1: f.m.t, y2: f.H - f.m.b, stroke: css("--axis"), "stroke-width": 1, visibility: "hidden" }, f.svg);
    const dot = el("circle", { r: 4, fill: css("--series-1"), stroke: css("--surface-1"), "stroke-width": 2, visibility: "hidden" }, f.svg);
    const hit = el("rect", { x: f.m.l, y: f.m.t, width: f.W - f.m.l - f.m.r, height: f.H - f.m.t - f.m.b, fill: "transparent" }, f.svg);
    hit.addEventListener("mousemove", (ev) => {
      const bx = f.svg.getBoundingClientRect(); const px = ((ev.clientX - bx.left) / bx.width) * f.W;
      let best = pts[0], bd = Infinity;
      for (const p of pts) { const d = Math.abs(f.x(p.t) - px); if (d < bd) { bd = d; best = p; } }
      cross.setAttribute("x1", f.x(best.t)); cross.setAttribute("x2", f.x(best.t)); cross.setAttribute("visibility", "visible");
      dot.setAttribute("cx", f.x(best.t)); dot.setAttribute("cy", f.y(best.rate_mean_uSvh)); dot.setAttribute("visibility", "visible");
      showTip(ev, `<b>${fmtDT(best.t)}</b><br>mean ${num(best.rate_mean_uSvh, 3)} µSv/h<br>min ${num(best.rate_min_uSvh, 3)} · max ${num(best.rate_max_uSvh, 3)}<br>${best.n_readings} readings`);
    });
    hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); hideTip(); });
  }
  // --- hourly increment chart
  const ibox = $("incChart");
  const buckets = new Map();
  for (const p of pts) {
    const h = new Date(p.t); h.setMinutes(0, 0, 0);
    const k = h.getTime(); const b = buckets.get(k) || { t: k, inc: 0, n: 0 };
    b.inc += p.dose_increment_uSv || 0; b.n += 1; buckets.set(k, b);
  }
  const bars = [...buckets.values()].sort((a, b) => a.t - b.t);
  if (!bars.length) { ibox.innerHTML = `<div class="empty">No minute data in this range yet.</div>`; return; }
  const hStart = new Date(t0); hStart.setMinutes(0, 0, 0);
  const yMax = niceMax(Math.max(...bars.map((b) => b.inc)) * 1.1);
  const f = frame(ibox, yMax, (v) => v.toFixed(yMax < 0.01 ? 4 : 3), hStart.getTime(), t1 + 3600e3);
  const bw = Math.max(4, f.x(hStart.getTime() + 3600e3) - f.x(hStart.getTime()) - 2);
  for (const b of bars) {
    const x0 = f.x(b.t) + 1, y0 = f.y(b.inc), h = f.H - f.m.b - y0;
    const r = Math.min(4, bw / 2, h);
    const path = h > 0
      ? `M${x0},${f.H - f.m.b} V${y0 + r} Q${x0},${y0} ${x0 + r},${y0} H${x0 + bw - r} Q${x0 + bw},${y0} ${x0 + bw},${y0 + r} V${f.H - f.m.b} Z`
      : `M${x0},${f.H - f.m.b} h${bw}`;
    el("path", { d: path, fill: css("--series-1") }, f.svg);
    const hit = el("rect", { x: x0 - 1, y: f.m.t, width: bw + 2, height: f.H - f.m.t - f.m.b, fill: "transparent" }, f.svg);
    hit.addEventListener("mousemove", (ev) => showTip(ev, `<b>${fmtTime(new Date(b.t))}–${fmtTime(new Date(b.t + 3600e3))}</b><br>+${num(b.inc, 5)} µSv<br>${b.n} of 60 minutes present`));
    hit.addEventListener("mouseleave", hideTip);
  }
}

// ---------- tables ----------
function renderTable() {
  const rows = state.minutes.slice().reverse().map((m) =>
    `<tr><td>${fmtDT(m.t)}</td><td>${num(m.rate_mean_uSvh, 3)}</td><td>${num(m.rate_min_uSvh, 3)}</td><td>${num(m.rate_max_uSvh, 3)}</td><td>${num(m.dose_increment_uSv, 6)}</td><td>${m.n_readings ?? "—"}</td><td>${num(m.battery_pct, 0)}</td></tr>`);
  $("minTable").tBodies[0].innerHTML = rows.join("") || `<tr><td colspan="7">No data</td></tr>`;
}
function renderAlarms() {
  const list = state.alarms.filter((a) => !state.device || a.device_id === state.device);
  const open = list.filter((a) => !a.acknowledged).length;
  $("alarmCount").textContent = open ? `· ${open} unacknowledged` : "· all acknowledged";
  $("alarmTable").tBodies[0].innerHTML = list.map((a) => {
    const ack = a.acknowledged
      ? `<span class="acked" title="${esc(a.acknowledged_at ? fmtDT(toDate(a.acknowledged_at)) : "")}">${esc(a.acknowledged_by || "yes")}${a.acknowledged_at ? `<br><small>${esc(fmtDT(toDate(a.acknowledged_at)))}</small>` : ""}</span>`
      : `<button class="btn small" data-ack="${esc(a.id)}">Acknowledge</button>`;
    return `<tr${a.acknowledged ? "" : ' class="unacked"'}><td>${fmtDT(toDate(a.ts))}</td><td>${esc(a.type)}</td><td>${esc(a.details ?? a.value)}</td><td>${esc(a.threshold)}</td><td>${esc(a.source)}</td><td>${ack}</td></tr>`;
  }).join("") || `<tr><td colspan="6">No alarms recorded.</td></tr>`;
}
$("alarmTable").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button[data-ack]");
  if (!b) return;
  b.disabled = true; b.textContent = "Saving…";
  try {
    await updateDoc(doc(db, "alarms", b.dataset.ack), {
      acknowledged: true, acknowledged_by: auth.currentUser.email, acknowledged_at: serverTimestamp(),
    });   // the live snapshot re-renders the row
  } catch (e) {
    b.disabled = false; b.textContent = "Acknowledge";
    msg(`Acknowledge failed: ${e.code || e.message}`);
  }
});
