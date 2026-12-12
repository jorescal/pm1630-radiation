// PM1630 public page (POC). Reads only the aggregated, cached /api/public document.
const $ = (id) => document.getElementById(id);
const tip = $("tip");
let data = null;

const num = (v, dp) => (v === null || v === undefined ? "—" : Number(v).toFixed(dp));
const fmtTime = (d) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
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
  $("t-age").textContent = age(d.reading_age_s);
  $("t-rate").textContent = num(d.rate_now_uSvh, 3);
  $("t-today").textContent = num(d.dose_today_uSv, 3);
  $("t-todaynote").textContent = `since local midnight · ${d.today_minutes} minutes of data`;
  $("gen").textContent = `Generated ${new Date(d.generated_at).toLocaleString()} · aggregated and cached for 1 minute.`;
  chart(d.series_15min || []);
}

const NS = "http://www.w3.org/2000/svg";
const css = (v) => getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(v).trim();
function el(n, a, p) { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; }
function niceMax(v) { if (!(v > 0)) return 1; const p = Math.pow(10, Math.floor(Math.log10(v))); const f = v / p; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p; }

function chart(pts) {
  const box = $("chart"); box.innerHTML = "";
  if (!pts.length) { box.innerHTML = '<div class="empty">No data in the last 24 hours.</div>'; return; }
  const P = pts.map((p) => ({ ...p, t: new Date(p.t).getTime() }));
  const W = box.clientWidth, H = box.clientHeight, m = { l: 48, r: 12, t: 10, b: 26 };
  const t1 = Date.now(), t0 = t1 - 24 * 3600e3;
  const yMax = niceMax(Math.max(...P.map((p) => p.rate_mean_uSvh)) * 1.2);
  const x = (t) => m.l + ((t - t0) / (t1 - t0)) * (W - m.l - m.r);
  const y = (v) => H - m.b - (v / yMax) * (H - m.t - m.b);
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Dose rate, 15-minute averages, last 24 hours" }, box);
  const lead = Math.round((yMax / Math.pow(10, Math.floor(Math.log10(yMax)))) * 10) / 10, n = lead === 2 || lead === 2.5 ? 4 : 5;
  for (let i = 0; i <= n; i++) {
    const v = (yMax * i) / n;
    el("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), stroke: i ? css("--grid") : css("--axis") }, svg);
    el("text", { x: m.l - 6, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: css("--text-secondary") }, svg).textContent = v.toFixed(2);
  }
  const step = (W < 520 ? 8 : 4) * 3600e3;               // fewer time labels on phones
  for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step)
    el("text", { x: x(t), y: H - 8, "text-anchor": "middle", "font-size": 11, fill: css("--text-secondary") }, svg).textContent = fmtTime(new Date(t));
  let seg = [];
  const flush = () => { if (seg.length) el("polyline", { points: seg.join(" "), fill: "none", stroke: css("--series-1"), "stroke-width": 2, "stroke-linejoin": "round" }, svg); seg = []; };
  P.forEach((p, i) => { if (i && p.t - P[i - 1].t > 20 * 60e3) flush(); seg.push(`${x(p.t)},${y(p.rate_mean_uSvh)}`); });
  flush();
  const cross = el("line", { y1: m.t, y2: H - m.b, stroke: css("--axis"), visibility: "hidden" }, svg);
  const dot = el("circle", { r: 4, fill: css("--series-1"), stroke: css("--surface-1"), "stroke-width": 2, visibility: "hidden" }, svg);
  const hit = el("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" }, svg);
  hit.addEventListener("mousemove", (ev) => {
    const bx = svg.getBoundingClientRect(), px = ((ev.clientX - bx.left) / bx.width) * W;
    let best = P[0], bd = Infinity; for (const p of P) { const dd = Math.abs(x(p.t) - px); if (dd < bd) { bd = dd; best = p; } }
    cross.setAttribute("x1", x(best.t)); cross.setAttribute("x2", x(best.t)); cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", x(best.t)); dot.setAttribute("cy", y(best.rate_mean_uSvh)); dot.setAttribute("visibility", "visible");
    tip.innerHTML = `<b>${fmtTime(new Date(best.t))}–${fmtTime(new Date(best.t + 15 * 60e3))}</b><br>average ${num(best.rate_mean_uSvh, 3)} µSv/h<br>${best.minutes} of 15 minutes present`;
    tip.hidden = false; const r = tip.getBoundingClientRect();
    tip.style.left = `${Math.min(ev.clientX + 14, window.innerWidth - r.width - 8)}px`; tip.style.top = `${Math.max(8, ev.clientY - r.height - 10)}px`;
  });
  hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.hidden = true; });
}

window.addEventListener("resize", () => data && data.enabled && render());
load();
setInterval(load, 60000);
