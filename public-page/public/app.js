// PM1630 public page (POC). Reads only the aggregated, cached /api/public document.
const $ = (id) => document.getElementById(id);
const tip = $("tip");
let data = null;

// Display units. The device data is in µSv/h and µSv; µR is a display conversion only.
// R_PER_SV: project convention since 2026-12-14 (1 R ≈ 0.01 Gy soft tissue, w_R = 1 for X/gamma →
// 1 Sv ≈ 100 R); a rounded health-physics approximation, not a measurement (docs → Known limitations).
const R_PER_SV = 100;
const UNITS = {
  uSv: { rate: "µSv/h", dose: "µSv", f: 1, dpRate: 3, dpDose: 3 },
  uR:  { rate: "µR/h",  dose: "µR",  f: R_PER_SV, dpRate: 1, dpDose: 1 },
};
let unit = "uSv";
try { const q = new URLSearchParams(location.search).get("units"); const s = q || localStorage.getItem("pm1630-units"); if (UNITS[s]) unit = s; } catch (e) {}
const U = () => UNITS[unit];
function setUnit(u) {
  unit = u;
  try { localStorage.setItem("pm1630-units", u); } catch (e) {}
  document.querySelectorAll("#units button").forEach((b) => { const on = b.dataset.u === u; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
  document.querySelectorAll(".u-rate").forEach((e) => (e.textContent = U().rate));
  document.querySelectorAll(".u-dose").forEach((e) => (e.textContent = U().dose));
  if (data && data.enabled) render();
}
document.querySelectorAll("#units button").forEach((b) => b.addEventListener("click", () => setUnit(b.dataset.u)));
const fu = $("u-factor"); if (fu) fu.textContent = R_PER_SV;
const conv = (v) => (v === null || v === undefined ? null : v * U().f);

const num = (v, dp) => (v === null || v === undefined ? "—" : Number(v).toFixed(dp));
const fmtTime = (d) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const fmtDay = (d) => d.toLocaleDateString([], { month: "short", day: "numeric" });
const fmtDayTime = (d) => `${fmtDay(d)} ${fmtTime(d)}`;
const H = 3600e3, D = 24 * H;
// One entry per chart. bucket = averaging interval; labelStep = [desktop, phone] tick spacing.
const CHARTS = [
  { key: "series_15min", box: "chart-24h", span: D, bucket: 15 * 60e3, labelStep: [4 * H, 8 * H], label: fmtTime, tipTime: fmtTime, name: "last 24 hours", per: 15 },
  { key: "series_30d_1h", box: "chart-30d", cov: "cov-30d", span: 30 * D, bucket: H, labelStep: [5 * D, 10 * D], label: fmtDay, tipTime: fmtDayTime, name: "last 30 days", per: 60 },
  { key: "series_90d_6h", box: "chart-90d", cov: "cov-90d", span: 90 * D, bucket: 6 * H, labelStep: [14 * D, 30 * D], label: fmtDay, tipTime: fmtDayTime, name: "last 3 months", per: 360 },
];
function coverage(pts, c) {
  if (!pts) return "history not available right now";
  if (!pts.length) return "no data yet";
  const first = new Date(pts[0].t);
  return Date.now() - first.getTime() < c.span - 2 * c.bucket ? `data available since ${fmtDay(first)}` : "";
}
function age(s) {
  if (s === null || s === undefined) return "no reading yet";
  if (s < 90) return `last reading ${s} s ago`;
  if (s < 5400) return `last reading ${Math.round(s / 60)} min ago`;
  return `last reading ${(s / 3600).toFixed(1)} h ago`;
}

async function load() {
  try {
    const r = await fetch("/api/public", { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    data = await r.json();
  } catch (e) {
    if (!data) { $("msg").textContent = "The data service is not reachable right now. This page retries every minute."; $("msg").hidden = false; }
    return;
  }
  if (!data.enabled) {
    $("app").hidden = true; $("msg").hidden = false;
    $("msg").textContent = "This monitor is not published at the moment.";
    return;
  }
  $("msg").hidden = true; $("app").hidden = false;
  render();
}

function render() {
  const d = data;
  $("label").textContent = d.label || "PM1630 radiation monitor";
  const st = { online: ["Online", "var(--good)"], stale: ["No recent data", "var(--warning)"], offline: ["Offline", "var(--critical)"] }[d.status] || ["Unknown", "var(--warning)"];
  $("t-status").innerHTML = `<span class="status"><span class="dot" style="background:${st[1]}"></span>${st[0]}</span>`;
  limits(d);
  const rad = d.radiation || {}, ab = $("alarmBanner");
  if (rad.state === "rate_high" && rad.alarm_uSvh != null) {
    const lim = `${(+conv(rad.alarm_uSvh).toFixed(2)).toLocaleString("en-US")} ${U().rate}`;
    ab.innerHTML = `⚠ RADIATION ALARM — dose rate above ${lim}` +
      `<small>Project alarm level for this proof of concept (US NRC unrestricted-area limit, 0.02 mSv in any one hour). ` +
      `Not a calibrated measurement — follow your radiation safety officer's procedures.${d.status !== "online" ? " Last known state; the feed is not online." : ""}</small>`;
    ab.hidden = false;
  } else { ab.hidden = true; }
  const b = d.battery;
  if (b && b.pct != null) {
    const bs = { ok: ["OK", "var(--good)"], low: ["LOW", "var(--warning)"], critical: ["CRITICAL", "var(--critical)"] }[b.state] || ["—", "var(--text-secondary)"];
    $("t-batt").innerHTML = `<span class="status"><span class="dot" style="background:${bs[1]}"></span>${bs[0]} · ${Math.round(b.pct)} %</span>`;
    $("t-battnote").textContent = `alarm: low ≤ ${b.low_pct} %, critical ≤ ${b.critical_pct} %` + (d.status !== "online" ? " · last known value" : "");
  } else { $("t-batt").textContent = "—"; $("t-battnote").textContent = "no battery data"; }
  $("t-age").textContent = age(d.reading_age_s);
  $("t-rate").textContent = num(conv(d.rate_now_uSvh), U().dpRate);
  $("t-today").textContent = num(conv(d.dose_today_uSv), U().dpDose);
  $("t-todaynote").textContent = `since local midnight · ${d.today_minutes} minutes of data`;
  $("gen").textContent = `Generated ${new Date(d.generated_at).toLocaleString()} · aggregated and cached for 1 minute.`;
  for (const c of CHARTS) {
    const pts = d[c.key];
    chart($(c.box), pts === undefined || pts === null ? null : pts, c, {
      warn: d.radiation?.warn_uSvh, alarm: d.radiation?.alarm_uSvh,
      spans: c.key === "series_15min" ? d.anomaly?.spans_24h || [] : [], points: c.key === "series_15min" ? d.anomaly?.points_24h || [] : [] });
    if (c.cov) $(c.cov).textContent = coverage(pts, c);
  }
  hourly($("chart-hourly"), d.series_15min || []);
}

// Dose accumulated per local hour over the last 24 h, summed from the 15-minute buckets.
function hourly(box, pts) {
  box.innerHTML = "";
  if (!pts.length) { box.innerHTML = '<div class="empty">No data in the last 24 hours.</div>'; return; }
  const map = new Map();
  for (const p of pts) {
    const h = new Date(p.t); h.setMinutes(0, 0, 0);
    const k = h.getTime(), b = map.get(k) || { t: k, dose: 0, minutes: 0 };
    b.dose += p.dose_uSv || 0; b.minutes += p.minutes || 0; map.set(k, b);
  }
  const B = [...map.values()].sort((a, b) => a.t - b.t).map((b) => ({ ...b, v: conv(b.dose) }));
  const W = box.clientWidth, Hh = box.clientHeight, m = { l: 48, r: 12, t: 10, b: 26 };
  const t1 = Date.now(), s0 = new Date(t1 - D); s0.setMinutes(0, 0, 0);
  const t0 = s0.getTime(), tEnd = t1 + H;
  const yMax = niceMax(Math.max(...B.map((b) => b.v)) * 1.15);
  const x = (t) => m.l + ((t - t0) / (tEnd - t0)) * (W - m.l - m.r);
  const y = (v) => Hh - m.b - (v / yMax) * (Hh - m.t - m.b);
  const svg = el("svg", { viewBox: `0 0 ${W} ${Hh}`, role: "img", "aria-label": `Dose per hour in ${U().dose}, last 24 hours` }, box);
  const lead = Math.round((yMax / Math.pow(10, Math.floor(Math.log10(yMax)))) * 10) / 10, n = lead === 2 || lead === 2.5 ? 4 : 5;
  const dp = yMax >= 20 ? 0 : yMax >= 2 ? 1 : yMax >= 0.2 ? 2 : yMax >= 0.02 ? 3 : 4;
  for (let i = 0; i <= n; i++) {
    const v = (yMax * i) / n;
    el("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), stroke: i ? css("--grid") : css("--axis") }, svg);
    el("text", { x: m.l - 6, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: css("--text-secondary") }, svg).textContent = v.toFixed(dp);
  }
  const step = W < 520 ? 8 * H : 4 * H, tz = new Date().getTimezoneOffset() * 60e3;
  for (let t = Math.ceil((t0 - tz) / step) * step + tz; t <= t1; t += step)
    el("text", { x: x(t), y: Hh - 8, "text-anchor": "middle", "font-size": 11, fill: css("--text-secondary") }, svg).textContent = fmtTime(new Date(t));
  const bw = Math.max(3, x(t0 + H) - x(t0) - 2);
  for (const b of B) {
    if (b.t < t0) continue;
    const x0 = x(b.t) + 1, y0 = y(b.v), h = Hh - m.b - y0, r = Math.min(3, bw / 2, h);
    const d = h > 0
      ? `M${x0},${Hh - m.b} V${y0 + r} Q${x0},${y0} ${x0 + r},${y0} H${x0 + bw - r} Q${x0 + bw},${y0} ${x0 + bw},${y0 + r} V${Hh - m.b} Z`
      : `M${x0},${Hh - m.b} h${bw}`;
    el("path", { d, fill: css("--series-1"), "fill-opacity": b.minutes >= 55 ? 1 : 0.55 }, svg);
    const hit = el("rect", { x: x0 - 1, y: m.t, width: bw + 2, height: Hh - m.t - m.b, fill: "transparent" }, svg);
    hit.addEventListener("mousemove", (ev) => {
      tip.innerHTML = `<b>${fmtTime(new Date(b.t))}–${fmtTime(new Date(b.t + H))}</b><br>+${num(b.v, U().dpDose + 2)} ${U().dose}<br>${b.minutes} of 60 minutes present`;
      tip.hidden = false; const rr = tip.getBoundingClientRect();
      tip.style.left = `${Math.min(ev.clientX + 14, window.innerWidth - rr.width - 8)}px`; tip.style.top = `${Math.max(8, ev.clientY - rr.height - 10)}px`;
    });
    hit.addEventListener("mouseleave", () => (tip.hidden = true));
  }
}

const NS = "http://www.w3.org/2000/svg";
const css = (v) => getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(v).trim();
function el(n, a, p) { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; }
function niceMax(v) { if (!(v > 0)) return 1; const p = Math.pow(10, Math.floor(Math.log10(v))); const f = v / p; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p; }

function chart(box, pts, c, extra = {}) {
  box.innerHTML = "";
  if (pts === null) { box.innerHTML = '<div class="empty">History is not available right now. This page retries every minute.</div>'; return; }
  if (!pts.length) { box.innerHTML = `<div class="empty">No data in the ${c.name}.</div>`; return; }
  const P = pts.map((p) => ({ ...p, t: new Date(p.t).getTime(), v: conv(p.rate_mean_uSvh) }));
  const W = box.clientWidth, H = box.clientHeight, m = { l: 48, r: 12, t: 10, b: 26 };
  const t1 = Date.now(), t0 = t1 - c.span;
  const yMax = niceMax(Math.max(...P.map((p) => p.v)) * 1.2);
  const x = (t) => m.l + ((t - t0) / (t1 - t0)) * (W - m.l - m.r);
  const y = (v) => H - m.b - (v / yMax) * (H - m.t - m.b);
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Dose rate in ${U().rate}, ${c.name}` }, box);
  const lead = Math.round((yMax / Math.pow(10, Math.floor(Math.log10(yMax)))) * 10) / 10, n = lead === 2 || lead === 2.5 ? 4 : 5;
  for (let i = 0; i <= n; i++) {
    const v = (yMax * i) / n;
    el("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), stroke: i ? css("--grid") : css("--axis") }, svg);
    el("text", { x: m.l - 6, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: css("--text-secondary") }, svg).textContent = v.toFixed(yMax >= 20 ? 0 : yMax >= 2 ? 1 : 2);
  }
  const step = c.labelStep[W < 520 ? 1 : 0];            // fewer time labels on phones
  const tz = new Date().getTimezoneOffset() * 60e3;      // ticks on local midnight / local hours
  for (let t = Math.ceil((t0 - tz) / step) * step + tz; t <= t1; t += step)
    el("text", { x: x(t), y: H - 8, "text-anchor": "middle", "font-size": 11, fill: css("--text-secondary") }, svg).textContent = c.label(new Date(t));
  // anomaly spans (shaded) and one-off counter events (ticks) — 24 h chart only (2026-12-19)
  for (const s of extra.spans || []) {
    const a = Math.max(t0, new Date(s.start).getTime()), b = s.end ? new Date(s.end).getTime() : t1;
    if (b <= t0) continue;
    const r = el("rect", { x: x(a), y: m.t, width: Math.max(2, x(b) - x(a)), height: H - m.t - m.b, fill: css("--warning"), "fill-opacity": 0.18 }, svg);
    el("title", {}, r).textContent = `${s.label}: ${fmtTime(new Date(a))}–${s.end ? fmtTime(new Date(b)) : "now"}`;
  }
  for (const p of extra.points || []) {
    const t = new Date(p.t).getTime(); if (t < t0) continue;
    const ln = el("line", { x1: x(t), x2: x(t), y1: m.t, y2: H - m.b, stroke: css("--warning"), "stroke-width": 2, "stroke-dasharray": "2 3" }, svg);
    el("title", {}, ln).textContent = `${p.label} at ${fmtTime(new Date(t))}`;
  }
  // WARNING / ALARM lines only when the axis reaches them (user choice 2026-12-19)
  for (const [lvl, name, col] of [[extra.warn, "WARNING", "--warning"], [extra.alarm, "ALARM", "--critical"]]) {
    if (lvl == null || conv(lvl) > yMax) continue;
    el("line", { x1: m.l, x2: W - m.r, y1: y(conv(lvl)), y2: y(conv(lvl)), stroke: css(col), "stroke-width": 1.5, "stroke-dasharray": "6 4" }, svg);
    const lbl = `${name} ${(+conv(lvl).toFixed(2)).toLocaleString("en-US")} ${U().rate}`, ly = y(conv(lvl));
    el("rect", { x: m.l + 2, y: ly - 15, width: lbl.length * 6.4 + 8, height: 14, rx: 3, fill: css("--surface-1"), "fill-opacity": 0.85 }, svg);
    el("text", { x: m.l + 6, y: ly - 4, "font-size": 11, "font-weight": 600, fill: css(col) }, svg).textContent = lbl;
  }
  let seg = [];
  const flush = () => {
    if (seg.length === 1) { const [cx, cy] = seg[0].split(","); el("circle", { cx, cy, r: 2.5, fill: css("--series-1") }, svg); }
    else if (seg.length) el("polyline", { points: seg.join(" "), fill: "none", stroke: css("--series-1"), "stroke-width": 2, "stroke-linejoin": "round" }, svg);
    seg = [];
  };
  P.forEach((p, i) => { if (i && p.t - P[i - 1].t > 1.5 * c.bucket) flush(); seg.push(`${x(p.t)},${y(p.v)}`); });
  flush();
  const cross = el("line", { y1: m.t, y2: H - m.b, stroke: css("--axis"), visibility: "hidden" }, svg);
  const dot = el("circle", { r: 4, fill: css("--series-1"), stroke: css("--surface-1"), "stroke-width": 2, visibility: "hidden" }, svg);
  const hit = el("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" }, svg);
  hit.addEventListener("mousemove", (ev) => {
    const bx = svg.getBoundingClientRect(), px = ((ev.clientX - bx.left) / bx.width) * W;
    let best = P[0], bd = Infinity; for (const p of P) { const dd = Math.abs(x(p.t) - px); if (dd < bd) { bd = dd; best = p; } }
    cross.setAttribute("x1", x(best.t)); cross.setAttribute("x2", x(best.t)); cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", x(best.t)); dot.setAttribute("cy", y(best.v)); dot.setAttribute("visibility", "visible");
    tip.innerHTML = `<b>${c.tipTime(new Date(best.t))}–${fmtTime(new Date(best.t + c.bucket))}</b><br>average ${num(best.v, U().dpRate)} ${U().rate}<br>${best.minutes} of ${c.per} minutes present`;
    tip.hidden = false; const r = tip.getBoundingClientRect();
    tip.style.left = `${Math.min(ev.clientX + 14, window.innerWidth - r.width - 8)}px`; tip.style.top = `${Math.max(8, ev.clientY - r.height - 10)}px`;
  });
  hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.hidden = true; });
}

window.addEventListener("resize", () => data && data.enabled && render());
setUnit(unit);
load();
setInterval(load, 60000);

// "How close to the limits" (2026-12-19): log-scale gauge of the 1-min dose rate vs the WARNING / ALARM levels.
function limits(d) {
  const rad = d.radiation || {}, card = $("limitsCard"), box = $("limitsGauge");
  const warn = rad.warn_uSvh, alarm = rad.alarm_uSvh, now = d.rate_now_uSvh;
  if (warn == null && alarm == null) { card.hidden = true; return; }
  card.hidden = false;
  const peak = Math.max(0, ...(d.series_15min || []).map((p) => p.rate_max_uSvh || 0)) || null;
  const f = (v) => (+conv(v).toFixed(v >= 1 ? 1 : 3)).toLocaleString("en-US") + " " + U().rate;
  const times = (a, b) => { const r = a / b; return r >= 10 ? Math.round(r).toLocaleString("en-US") : r.toFixed(1); };
  let sum;
  if (now == null) sum = `No current reading — limits: WARNING above <b class="warn">${f(warn)}</b>, ALARM above <b class="alarm">${f(alarm)}</b>.`;
  else if (alarm != null && now > alarm) sum = `<b class="alarm">Above the ALARM level</b> — ${f(now)} is ${times(now, alarm)}× the ALARM level (${f(alarm)}).`;
  else if (warn != null && now > warn) sum = `<b class="warn">Above the WARNING level</b> — ${f(now)}; ALARM level is ${times(alarm, now)}× higher (${f(alarm)}).`;
  else sum = `<b class="ok">Normal</b> — ${f(now)} is ${times(warn, now)}× below the WARNING level (${f(warn)}) and ${times(alarm, now)}× below the ALARM level (${f(alarm)}).`;
  $("limitsSum").innerHTML = sum;
  const act = d.anomaly?.active || [], al = $("anomalyLine");
  if (act.length) {
    al.innerHTML = `<b>Unusual behaviour</b> — ${act.map((a) => a.label.toLowerCase()).join("; ")}. Compared with this sensor's own normal readings, not a safety limit; shaded on the 24-hour chart.`;
    al.hidden = false;
  } else al.hidden = true;
  $("limitsNote").textContent = "Logarithmic scale (each step = 10×). Levels chosen for this proof of concept: WARNING ≈ 3× normal background (Health Physics Society guidance), ALARM = US NRC unrestricted-area limit (0.02 mSv in any one hour). Not regulatory levels — follow your radiation safety officer." + (d.status !== "online" ? " Last known value; the feed is not online." : "");

  box.innerHTML = "";
  const W = box.clientWidth, Hh = box.clientHeight, m = { l: 8, r: 8 }, barY = 36, barH = 14;
  const lo = 0.05, hi = 100, lx = (v) => m.l + (Math.log10(Math.min(hi, Math.max(lo, v))) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo)) * (W - m.l - m.r);
  const svg = el("svg", { viewBox: `0 0 ${W} ${Hh}`, role: "img", "aria-label": `Dose rate ${now} µSv/h against WARNING ${warn} and ALARM ${alarm} µSv/h, logarithmic scale` }, box);
  const zone = (a, b, c, o) => el("rect", { x: lx(a), y: barY, width: Math.max(0, lx(b) - lx(a)), height: barH, fill: css(c), "fill-opacity": o }, svg);
  zone(lo, warn ?? alarm, "--good", 0.55); if (warn != null && alarm != null) zone(warn, alarm, "--warning", 0.65); zone(alarm ?? warn, hi, "--critical", 0.65);
  for (const t of [0.1, 1, 10, 100]) {
    el("line", { x1: lx(t), x2: lx(t), y1: barY + barH, y2: barY + barH + 4, stroke: css("--axis") }, svg);
    el("text", { x: lx(t), y: barY + barH + 16, "text-anchor": t === 100 ? "end" : "middle", "font-size": 11, fill: css("--text-secondary") }, svg).textContent = (+conv(t).toFixed(1)).toLocaleString("en-US");
  }
  const mark = (v, label, col) => {
    if (v == null) return;
    el("line", { x1: lx(v), x2: lx(v), y1: barY - 4, y2: barY + barH + 4, stroke: css(col), "stroke-width": 2 }, svg);
    el("text", { x: lx(v), y: barY + barH + 30, "text-anchor": lx(v) > W - 70 ? "end" : "middle", "font-size": 11, "font-weight": 600, fill: css(col) }, svg).textContent = label;
  };
  mark(warn, `WARNING ${f(warn)}`, "--warning"); mark(alarm, `ALARM ${f(alarm)}`, "--critical");
  if (peak != null) {
    el("line", { x1: lx(peak), x2: lx(peak), y1: barY, y2: barY + barH, stroke: css("--text-secondary"), "stroke-width": 1.5, "stroke-dasharray": "3 2" }, svg);
    el("title", {}, svg.lastChild).textContent = `Highest reading in the last 24 h: ${f(peak)}`;
  }
  if (now != null) {
    const x = lx(now);
    el("path", { d: `M${x - 7},${barY - 14} L${x + 7},${barY - 14} L${x},${barY - 3} Z`, fill: css("--text-primary") }, svg);
    el("text", { x, y: barY - 18, "text-anchor": x < 60 ? "start" : x > W - 60 ? "end" : "middle", "font-size": 12, "font-weight": 600, fill: css("--text-primary") }, svg).textContent = `now ${f(now)}` + (peak != null ? `  ·  24 h peak ${f(peak)}` : "");
  }
}
