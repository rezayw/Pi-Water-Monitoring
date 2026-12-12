"use strict";

/* ------------------------------------------------------------------ state */
const CIRC = 2 * Math.PI * 52;
const PALETTE = ["#4dd6c1", "#5aa9ff", "#a78bfa", "#f5b642", "#ff8fab"];
const PULL_LABEL = { pu: "Pull-up", pd: "Pull-down", pn: "Tanpa pull", "--": "—" };
const DEV_ICONS = { sensor: "1W", i2c: "I2C", spi: "SPI", gpio: "GPIO", hat: "HAT" };

const S = {
  latest: null,
  ticks: [],
  lastTickAt: 0,
  status: "connecting",
  statusError: "",
  summary: null,
  history: null,
  historyHours: 6,
  procMode: "cpu",
  drawQueued: false,
  lastProcSig: "",
  lastThrottleSig: "",
  view: "overview",
  gpio: null,
  gpioTimer: null,
  selectedPhys: null,
  pinFilter: "all",
  testConfig: null,
  testStatus: null,
  testTimer: null,
  testTempTimer: null,
  testLoadTimer: null,
  testBusy: false,
  testRelayActiveLow: true,
  testRelayUntil: {},
  testLoadStart: null,
  log: { items: [], total: 0, limit: 100, timer: null, loading: false, searchTimer: null },
  users: { items: [], roles: [], editing: null, scanToken: "", scanning: false, saving: false, authEnabled: true },
};

const $ = (id) => document.getElementById(id);

/* ------------------------------------------------------------- formatters */
function fmtBytes(n, decimals) {
  if (n === null || n === undefined || isNaN(n)) return "—";
  const neg = n < 0;
  n = Math.abs(n);
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  const d = decimals !== undefined ? decimals : (i === 0 ? 0 : (n >= 100 ? 0 : 1));
  return (neg ? "−" : "") + n.toFixed(d) + " " + units[i];
}

function fmtRate(n) {
  return fmtBytes(n) + "/s";
}

function fmtFreq(mhz) {
  if (!mhz) return "—";
  return mhz >= 1000 ? (mhz / 1000).toFixed(mhz % 1000 === 0 ? 0 : 2) + " GHz" : mhz + " MHz";
}

function fmtUptime(s) {
  if (s === null || s === undefined) return "—";
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return d + " hari " + h + " jam";
  if (h > 0) return h + " jam " + m + " mnt";
  return m + " mnt";
}

function fmtSpanHours(h) {
  if (h === null || h === undefined) return "—";
  if (h < 0.02) return "< 1 mnt";
  if (h < 1) return Math.round(h * 60) + " mnt";
  if (h < 48) return (h < 10 ? h.toFixed(1) : Math.round(h)) + " jam";
  return (h / 24).toFixed(1) + " hari";
}

function fmtDays(days) {
  if (days === null || days === undefined) return "—";
  if (days < 1) return Math.max(1, Math.round(days * 24)) + " jam";
  if (days < 45) return Math.round(days) + " hari";
  if (days < 730) return (days / 30).toFixed(1) + " bln";
  return (days / 365).toFixed(1) + " thn";
}

function fmtClock(ts) {
  return new Date(ts).toLocaleTimeString("id-ID", { hour12: false });
}

function fmtAxisTime(ts) {
  return new Date(ts).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit", hour12: false });
}

function fmtAxisDate(ts) {
  return new Date(ts).toLocaleDateString("id-ID", { day: "numeric", month: "short" });
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function usageColor(pct, warn, crit) {
  if (pct >= crit) return "var(--red)";
  if (pct >= warn) return "var(--amber)";
  return "var(--teal)";
}

/* ---------------------------------------------------------------- canvas */
function setupCanvas(canvas) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (!w || !h) return null;
  if (canvas._w !== w || canvas._h !== h || canvas._dpr !== dpr) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    canvas._w = w;
    canvas._h = h;
    canvas._dpr = dpr;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h };
}

function niceMax(v) {
  if (!v || v <= 0) return 1;
  const exp = Math.floor(Math.log10(v));
  const f = v / Math.pow(10, exp);
  const nf = f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10;
  return nf * Math.pow(10, exp);
}

function drawEmpty(canvas, text) {
  const sc = setupCanvas(canvas);
  if (!sc) return;
  const { ctx, w, h } = sc;
  ctx.fillStyle = "rgba(143,161,183,.55)";
  ctx.font = "11px 'Segoe UI', system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(text, w / 2, h / 2);
}

/**
 * cfg: {
 *   series: [{data:[{t,v}], color, fill, axis:'l'|'r', width}],
 *   xStart, xEnd (ms), yLeft:{min,max,fmt}, yRight (optional), xFmt, xTicks,
 *   threshold:{v,color,label}
 * }
 */
function drawLineChart(canvas, cfg) {
  const sc = setupCanvas(canvas);
  if (!sc) return;
  const { ctx, w, h } = sc;
  const hasRight = !!cfg.yRight;
  const m = { l: 40, r: hasRight ? 42 : 10, t: 8, b: 17 };
  const pw = w - m.l - m.r;
  const ph = h - m.t - m.b;
  if (pw < 20 || ph < 14) return;

  const xStart = cfg.xStart;
  const xEnd = cfg.xEnd;
  const span = xEnd - xStart;
  if (!span || span <= 0) return;

  const series = cfg.series.map((s) => ({
    ...s,
    pts: (s.data || []).filter((p) => p.t >= xStart && p.t <= xEnd),
  }));
  const visible = series.reduce((n, s) => n + s.pts.length, 0);
  if (visible < 2) {
    ctx.fillStyle = "rgba(143,161,183,.55)";
    ctx.font = "11px 'Segoe UI', system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(cfg.emptyText || "Mengumpulkan data…", w / 2, h / 2);
    return;
  }

  const valsFor = (axis) => series.filter((s) => (s.axis || "l") === axis).flatMap((s) => s.pts.map((p) => p.v));
  const leftVals = valsFor("l");
  const rightVals = valsFor("r");
  const yl = Object.assign({ min: 0 }, cfg.yLeft || {});
  if (yl.min === null || yl.min === undefined) yl.min = 0;
  if (yl.max === null || yl.max === undefined) {
    const mx = leftVals.length ? Math.max(...leftVals) : 0;
    yl.max = niceMax(Math.max(mx * 1.12, yl.floor || 1));
  }
  const yr = cfg.yRight ? Object.assign({ min: 0 }, cfg.yRight) : null;
  if (yr && (yr.max === null || yr.max === undefined)) {
    const mx = rightVals.length ? Math.max(...rightVals) : 0;
    yr.max = niceMax(Math.max(mx * 1.12, 1));
  }

  const xs = (t) => m.l + ((t - xStart) / span) * pw;
  const ysL = (v) => m.t + ph - ((v - yl.min) / (yl.max - yl.min)) * ph;
  const ysR = (v) => m.t + ph - ((v - yr.min) / (yr.max - yr.min)) * ph;

  ctx.font = "9px 'SFMono-Regular', ui-monospace, monospace";
  ctx.textBaseline = "middle";

  // grid + left labels
  for (let i = 0; i <= 4; i++) {
    const y = m.t + (ph * i) / 4;
    ctx.strokeStyle = "rgba(148,163,184,.075)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(m.l, y + 0.5);
    ctx.lineTo(m.l + pw, y + 0.5);
    ctx.stroke();
    const val = yl.max - ((yl.max - yl.min) * i) / 4;
    ctx.fillStyle = "rgba(143,161,183,.72)";
    ctx.textAlign = "right";
    ctx.fillText((yl.fmt || ((v) => Math.round(v)))(val), m.l - 6, y);
    if (yr) {
      const rv = yr.max - ((yr.max - yr.min) * i) / 4;
      ctx.textAlign = "left";
      ctx.fillStyle = "rgba(143,161,183,.55)";
      ctx.fillText((yr.fmt || ((v) => Math.round(v)))(rv), m.l + pw + 6, y);
    }
  }

  // threshold
  if (cfg.threshold && cfg.threshold.v >= yl.min && cfg.threshold.v <= yl.max) {
    const ty = ysL(cfg.threshold.v);
    ctx.save();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = cfg.threshold.color || "rgba(255,93,93,.4)";
    ctx.beginPath();
    ctx.moveTo(m.l, ty);
    ctx.lineTo(m.l + pw, ty);
    ctx.stroke();
    ctx.restore();
    if (cfg.threshold.label) {
      ctx.fillStyle = cfg.threshold.color || "rgba(255,93,93,.55)";
      ctx.textAlign = "left";
      ctx.fillText(cfg.threshold.label, m.l + 4, ty - 6);
    }
  }

  // x labels
  ctx.fillStyle = "rgba(143,161,183,.6)";
  const xTicks = cfg.xTicks || 3;
  for (let i = 0; i < xTicks; i++) {
    const t = xStart + (span * i) / (xTicks - 1);
    ctx.textAlign = i === 0 ? "left" : i === xTicks - 1 ? "right" : "center";
    ctx.fillText((cfg.xFmt || fmtAxisTime)(t), m.l + (pw * i) / (xTicks - 1), m.t + ph + 10);
  }

  // series
  ctx.save();
  ctx.beginPath();
  ctx.rect(m.l, m.t - 2, pw, ph + 4);
  ctx.clip();

  for (const s of series) {
    if (s.pts.length < 2) continue;
    const yFn = (s.axis === "r" && yr) ? ysR : ysL;
    const path = new Path2D();
    path.moveTo(xs(s.pts[0].t), yFn(s.pts[0].v));
    for (let i = 1; i < s.pts.length; i++) {
      path.lineTo(xs(s.pts[i].t), yFn(s.pts[i].v));
    }
    if (s.fill !== false) {
      const area = new Path2D(path);
      const lastX = xs(s.pts[s.pts.length - 1].t);
      const firstX = xs(s.pts[0].t);
      area.lineTo(lastX, m.t + ph);
      area.lineTo(firstX, m.t + ph);
      area.closePath();
      const grad = ctx.createLinearGradient(0, m.t, 0, m.t + ph);
      grad.addColorStop(0, s.color + "2e");
      grad.addColorStop(1, s.color + "00");
      ctx.fillStyle = grad;
      ctx.fill(area);
    }
    ctx.strokeStyle = s.color;
    ctx.lineWidth = s.width || 1.6;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.stroke(path);
  }

  // last value dots
  for (const s of series) {
    if (!s.pts.length) continue;
    const last = s.pts[s.pts.length - 1];
    const x = xs(last.t);
    const y = (s.axis === "r" && yr) ? ysR(last.v) : ysL(last.v);
    ctx.fillStyle = s.color;
    ctx.beginPath();
    ctx.arc(x, y, 2.6, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = s.color + "33";
    ctx.beginPath();
    ctx.arc(x, y, 6, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

/* ------------------------------------------------------------------ charts */
function drawLiveCharts() {
  const ticks = S.ticks;
  if (!ticks.length) {
    ["chart-cpuram", "chart-temp", "chart-net", "chart-io"].forEach((id) =>
      drawEmpty($(id), "Menunggu data…"));
    return;
  }
  const end = ticks[ticks.length - 1].t;
  const start = Math.max(end - 120000, ticks[0].t - 1000);
  const relFmt = (t) => {
    const d = Math.round((t - end) / 1000);
    return d === 0 ? "sekarang" : d + "s";
  };

  drawLineChart($("chart-cpuram"), {
    series: [
      { data: ticks.map((p) => ({ t: p.t, v: p.cpu })), color: "#4dd6c1" },
      { data: ticks.map((p) => ({ t: p.t, v: p.memPct })), color: "#5aa9ff" },
    ],
    xStart: start, xEnd: end, xFmt: relFmt,
    yLeft: { min: 0, max: 100, fmt: (v) => Math.round(v) + "%" },
    emptyText: "Menunggu data CPU…",
  });

  drawLineChart($("chart-temp"), {
    series: [{ data: ticks.filter((p) => p.temp != null).map((p) => ({ t: p.t, v: p.temp })), color: "#f5b642" }],
    xStart: start, xEnd: end, xFmt: relFmt,
    yLeft: { min: 20, max: 100, fmt: (v) => Math.round(v) + "°" },
    threshold: { v: 80, color: "rgba(255,93,93,.4)", label: "80°" },
  });

  drawLineChart($("chart-net"), {
    series: [
      { data: ticks.map((p) => ({ t: p.t, v: p.rx })), color: "#5aa9ff" },
      { data: ticks.map((p) => ({ t: p.t, v: p.tx })), color: "#a78bfa" },
    ],
    xStart: start, xEnd: end, xFmt: relFmt,
    yLeft: { min: 0, floor: 1024, fmt: (v) => v === 0 ? "0" : fmtBytes(v, v < 1024 ? 0 : v < 10240 ? 1 : 0).replace(" ", "") },
    emptyText: "Menunggu data jaringan…",
  });

  drawLineChart($("chart-io"), {
    series: [
      { data: ticks.map((p) => ({ t: p.t, v: p.rd })), color: "#4dd6c1" },
      { data: ticks.map((p) => ({ t: p.t, v: p.wr })), color: "#f5b642" },
    ],
    xStart: start, xEnd: end, xFmt: relFmt,
    yLeft: { min: 0, floor: 1024, fmt: (v) => v === 0 ? "0" : fmtBytes(v, v < 1024 ? 0 : v < 10240 ? 1 : 0).replace(" ", "") },
    emptyText: "Menunggu data disk…",
  });
}

function drawHistory() {
  const h = S.history;
  const canvas = $("chart-history");
  if (!h || !h.samples || h.samples.length < 2) {
    drawEmpty(canvas, "Belum ada riwayat — data terkumpul tiap 15 detik");
    drawEmpty($("chart-disk-history"), "Belum ada riwayat disk");
    $("cap-diskhist").textContent = "—";
    return;
  }
  const rows = h.samples;
  const lastTs = rows[rows.length - 1][0] * 1000;
  const end = Math.max(lastTs, Date.now());
  const start = Math.max(rows[0][0] * 1000, end - h.hours * 3600 * 1000);
  const spanH = (end - start) / 3600000;
  const xFmt = spanH > 48 ? fmtAxisDate : fmtAxisTime;
  const tempMax = Math.max(...rows.map((r) => r[4] || 0));
  const tempCeil = Math.max(100, Math.ceil((tempMax + 5) / 10) * 10);

  drawLineChart(canvas, {
    series: [
      { data: rows.map((r) => ({ t: r[0] * 1000, v: r[1] })), color: "#4dd6c1" },
      { data: rows.map((r) => ({ t: r[0] * 1000, v: r[2] })), color: "#5aa9ff" },
      { data: rows.map((r) => ({ t: r[0] * 1000, v: r[4] })), color: "#f5b642", axis: "r", fill: false },
    ],
    xStart: start, xEnd: end, xFmt,
    yLeft: { min: 0, max: 100, fmt: (v) => Math.round(v) + "%" },
    yRight: { min: 20, max: tempCeil, fmt: (v) => Math.round(v) + "°" },
  });

  const diskCanvas = $("chart-disk-history");
  const disks = (h.disks || []).filter((d) => d.size > 0 && d.points.length > 1);
  if (!disks.length) {
    drawEmpty(diskCanvas, "Belum ada riwayat disk");
    $("cap-diskhist").textContent = "—";
    return;
  }
  drawLineChart(diskCanvas, {
    series: disks.map((d, i) => ({
      data: d.points.map(([ts, used]) => ({ t: ts * 1000, v: (used / d.size) * 100 })),
      color: PALETTE[i % PALETTE.length],
      fill: false,
    })),
    xStart: start, xEnd: end, xFmt,
    yLeft: { min: 0, max: 100, fmt: (v) => Math.round(v) + "%" },
  });
  $("cap-diskhist").innerHTML = disks.map((d, i) => {
    const last = d.points[d.points.length - 1];
    const pct = (last[1] / d.size) * 100;
    return `<span style="color:${PALETTE[i % PALETTE.length]}">●</span> ${esc(d.mount)} ${pct.toFixed(1)}%`;
  }).join(" &nbsp; ");
}

function requestDraw() {
  if (S.drawQueued) return;
  S.drawQueued = true;
  requestAnimationFrame(() => {
    S.drawQueued = false;
    drawLiveCharts();
    drawHistory();
  });
}

/* ----------------------------------------------------------------- status */
const STATUS_TEXT = {
  connecting: "Menghubungkan",
  online: "Realtime",
  reconnecting: "Menyambung ulang",
  offline: "Offline",
};

function setStatus(status, error) {
  S.status = status;
  S.statusError = error || "";
  const el = $("conn");
  el.classList.toggle("online", status === "online");
  el.classList.toggle("offline", status === "offline");
  $("conn-text").textContent = STATUS_TEXT[status] || status;
  updateBanner();
}

function updateBanner() {
  const banner = $("banner");
  const latest = S.latest;
  const now = Date.now();
  let text = "";
  let warn = false;

  if (S.status === "offline") {
    text = "Koneksi ke Raspberry Pi terputus." + (S.statusError ? " " + S.statusError : "");
  } else if (latest && latest.throttle && latest.throttle.now && latest.throttle.now.length) {
    text = "Peringatan: " + latest.throttle.now.join(" · ") + " — cek catu daya dan suhu Pi.";
  } else if (S.status === "online" && S.lastTickAt && now - S.lastTickAt > 8000) {
    text = "Data tertunda: tidak ada pembaruan dalam " + Math.round((now - S.lastTickAt) / 1000) + " detik.";
    warn = true;
  }

  if (text) {
    banner.classList.remove("hidden");
    banner.classList.toggle("warn", warn);
    $("banner-text").textContent = text;
  } else {
    banner.classList.add("hidden");
  }
}

/* ----------------------------------------------------------------- gauges */
function setRing(id, pct) {
  const c = $(id);
  const p = Math.max(0, Math.min(100, pct || 0));
  c.style.strokeDashoffset = (CIRC * (1 - p / 100)).toFixed(2);
}

function updateGauges(d) {
  const memPct = d.mem.total ? (d.mem.used / d.mem.total) * 100 : 0;
  const root = d.disks.find((x) => x.mount === "/") || d.disks[0] || null;
  const tempPct = d.temp != null ? (d.temp / 85) * 100 : 0;

  // CPU
  $("gauge-cpu").style.setProperty("--g", usageColor(d.cpu.pct, 65, 85));
  $("val-cpu").innerHTML = Math.round(d.cpu.pct) + "<small>%</small>";
  $("sub-cpu").textContent = d.nproc + " core · " + fmtFreq(d.cpu.freq);
  setRing("ring-cpu", d.cpu.pct);
  const coresEl = $("cores");
  const cores = d.cpu.cores || [];
  if (coresEl.children.length !== cores.length) {
    coresEl.innerHTML = cores.map(() => '<div class="core"><span></span></div>').join("");
  }
  cores.forEach((c, i) => {
    const span = coresEl.children[i] && coresEl.children[i].firstElementChild;
    if (span) span.style.width = Math.max(2, c) + "%";
  });

  // Mem
  $("gauge-mem").style.setProperty("--g", usageColor(memPct, 75, 90));
  $("val-mem").innerHTML = Math.round(memPct) + "<small>%</small>";
  $("sub-mem").textContent = fmtBytes(d.mem.used, 2) + " / " + fmtBytes(d.mem.total, 2);
  $("sub-swap").textContent = "swap " + fmtBytes(d.mem.swap_used, 2) + " / " + fmtBytes(d.mem.swap_total, 2);
  setRing("ring-mem", memPct);

  // Disk
  if (root) {
    const diskPct = root.pct;
    $("gauge-disk").style.setProperty("--g", usageColor(diskPct, 75, 90));
    $("val-disk").innerHTML = Math.round(diskPct) + "<small>%</small>";
    $("disk-mount").textContent = root.mount;
    $("sub-disk").textContent = "gratis " + fmtBytes(root.avail) + " dari " + fmtBytes(root.size);
    $("sub-disk2").textContent = "terpakai " + fmtBytes(root.used);
    setRing("ring-disk", diskPct);
  }

  // Temp
  const tempColor = d.temp >= 75 ? "var(--red)" : d.temp >= 60 ? "var(--amber)" : "var(--teal)";
  $("gauge-temp").style.setProperty("--g", tempColor);
  $("val-temp").innerHTML = (d.temp != null ? Math.round(d.temp) : "—") + "<small>°</small>";
  setRing("ring-temp", tempPct);

  const sum = S.summary;
  $("sub-temp").textContent = sum && sum.temp && sum.temp.max_24h
    ? "maks 24 jam " + Math.round(sum.temp.max_24h) + " °C"
    : "batas 85 °C";
  $("sub-temp2").textContent = d.cpu.load
    ? "load " + d.cpu.load.map((x) => x.toFixed(2)).join(" · ")
    : "";

  // header
  $("host-line").textContent = (d.model || "Raspberry Pi") + " · " + (d.host || "") +
    " · " + d.nproc + " core";
  $("chip-uptime").innerHTML = "uptime <b>" + fmtUptime(d.uptime) + "</b>";
  $("chip-load").innerHTML = "load <b>" + d.cpu.load.map((x) => x.toFixed(2)).join(" · ") + "</b>";
  $("chip-freq").innerHTML = "freq <b>" + fmtFreq(d.cpu.freq) + "</b>";

  // live captions
  $("cap-cpuram").textContent = "CPU " + d.cpu.pct.toFixed(1) + "% · RAM " + memPct.toFixed(1) + "%";
  $("cap-temp").textContent = d.temp != null ? d.temp.toFixed(1) + " °C" : "—";
  $("cap-net").textContent = "↓ " + fmtRate(d.net.rx_bps) + " ↑ " + fmtRate(d.net.tx_bps);
  $("cap-io").textContent = "R " + fmtRate(d.io.read_bps) + " · W " + fmtRate(d.io.write_bps);
}

/* ------------------------------------------------------------------ procs */
function renderProcs(d) {
  const mode = S.procMode;
  const list = (d.procs && d.procs[mode]) || [];
  const sig = mode + ":" + list.map((p) => p.pid + ":" + Math.round(p.cpu) + ":" + Math.round(p.rss / 1e5)).join(",");
  if (sig === S.lastProcSig) return;
  S.lastProcSig = sig;
  const body = $("proc-body");
  if (!list.length) {
    body.innerHTML = '<tr><td colspan="4" style="color:var(--dim)">Tidak ada proses aktif</td></tr>';
    return;
  }
  body.innerHTML = list.map((p) => {
    const cpuCls = p.cpu >= 50 ? "color:var(--red)" : p.cpu >= 15 ? "color:var(--amber)" : "";
    const nameColor = mode === "cpu" ? "var(--teal)" : "var(--blue)";
    return `<tr title="${esc(p.name)} · pid ${p.pid}">
      <td class="pid">${p.pid}</td>
      <td><span class="proc-name"><i style="background:${nameColor}"></i><span>${esc(p.name)}</span></span></td>
      <td class="num" style="${cpuCls}">${p.cpu.toFixed(1)}%</td>
      <td class="num">${p.rss ? fmtBytes(p.rss) : "kernel"}</td>
    </tr>`;
  }).join("");
}

function renderSystemInfo(d) {
  const sum = S.summary;
  const ifaces = (d.net.ifaces || []).filter((i) => i.rx_bps > 0 || i.tx_bps > 0 || i.name === "eth0");
  const netLine = ifaces.length
    ? ifaces.map((i) => `${esc(i.name)} ↓${fmtRate(i.rx_bps)} ↑${fmtRate(i.tx_bps)}`).join(" · ")
    : "tidak ada trafik";
  const swap = d.mem.swap_total
    ? ` · swap ${fmtBytes(d.mem.swap_used)} / ${fmtBytes(d.mem.swap_total)}`
    : "";
  $("system-info").innerHTML = `
    <div><b>${esc(d.model || "Raspberry Pi")}</b> · ${d.nproc} core · ${esc(fmtFreq(d.cpu.freq))}</div>
    <div>kernel ${esc(d.kernel)} · uptime ${fmtUptime(d.uptime)}${swap}</div>
    <div>${netLine}</div>
    <div>throttled ${esc(d.throttled || "0x0")}${sum && sum.oom ? ` · OOM ${sum.oom}` : ""}</div>`;
}

/* --------------------------------------------------------------- capacity */
function renderSummary(s) {
  S.summary = s;
  if (s) renderSummaryDisks(s);
  updateSummaryPill(s);
  updateHealth(s);
  updateBanner();
}

function renderSummaryDisks(s) {
  const block = $("disk-block");
  if (!s.disks || !s.disks.length) {
    block.innerHTML = '<div class="hint">Menunggu sampel disk pertama…</div>';
    return;
  }
  block.innerHTML = s.disks.map((d) => {
    const pct = Math.max(0, Math.min(100, d.pct || 0));
    const cls = pct >= 90 ? "crit" : pct >= 75 ? "warn" : "";
    let trendTxt = "stabil";
    let trendCls = "";
    const learning = !d.reliable && (d.span_h || 0) < 2;
    if (learning) {
      trendTxt = "—";
    } else if (d.growth_day > 2 * 1024 * 1024) {
      trendTxt = "+" + fmtBytes(d.growth_day) + "/hari";
      trendCls = "up";
    } else if (d.growth_day < -2 * 1024 * 1024) {
      trendTxt = "−" + fmtBytes(-d.growth_day) + "/hari";
      trendCls = "down";
    }
    let etaTxt = "—";
    let etaCls = "muted";
    if (d.avail <= 0) {
      etaTxt = "PENUH";
      etaCls = "crit";
    } else if (learning) {
      etaTxt = "butuh ≥2 jam data";
    } else if (d.days_left !== null && d.days_left !== undefined) {
      etaTxt = (d.reliable ? "≈ " : "≈ ") + fmtDays(d.days_left) + (d.reliable ? "" : "*");
      etaCls = d.days_left < 7 ? "crit" : d.days_left < 30 ? "warn" : "ok";
    } else if (d.growth_day <= 2 * 1024 * 1024) {
      etaTxt = "stabil";
      etaCls = "ok";
    }
    return `<div class="disk-row">
      <div class="disk-top">
        <span class="disk-mount">${esc(d.mount)}</span>
        <span class="disk-num">${fmtBytes(d.used)} / ${fmtBytes(d.size)} (${pct.toFixed(0)}%)</span>
      </div>
      <div class="bar"><span class="${cls}" style="width:${pct}%"></span></div>
      <div class="disk-meta">
        <span>gratis <b>${fmtBytes(d.avail)}</b></span>
        <span class="trend ${trendCls}">${trendTxt}</span>
        <span class="eta ${etaCls}" title="perkiraan waktu sampai disk penuh">${etaTxt}</span>
      </div>
    </div>`;
  }).join("");
}

function updateSummaryPill(s) {
  const pill = $("summary-pill");
  if (!s || !s.samples) {
    pill.textContent = "belum ada riwayat";
    pill.classList.add("learning");
    return;
  }
  const span = s.sample_span_h || 0;
  pill.textContent = "riwayat " + fmtSpanHours(span);
  pill.classList.toggle("learning", span < 2);
}

function updateHealth(s) {
  if (!s) return;
  const memTotal = (s.mem && s.mem.total) || (S.latest && S.latest.mem.total) || 0;
  const memTxt = (v) => v === null || v === undefined ? "—" : fmtBytes(v, 2);
  const memPct = (v) => v !== null && v !== undefined && memTotal ? Math.round((v / memTotal) * 100) + "%" : "";

  $("tile-ram24").innerHTML = memTxt(s.mem && s.mem.peak_24h) +
    (memPct(s.mem && s.mem.peak_24h) ? ` <small>${memPct(s.mem && s.mem.peak_24h)}</small>` : "");
  $("tile-ram7").innerHTML = memTxt(s.mem && s.mem.peak_7d) +
    (memPct(s.mem && s.mem.peak_7d) ? ` <small>${memPct(s.mem && s.mem.peak_7d)}</small>` : "");
  $("tile-cpu95").innerHTML = (s.cpu && s.cpu.p95_7d !== null && s.cpu.p95_7d !== undefined)
    ? Math.round(s.cpu.p95_7d) + "<small>%</small>" : "—";
  $("tile-temp24").innerHTML = (s.temp && s.temp.max_24h)
    ? Math.round(s.temp.max_24h) + "<small>°C</small>" : "—";
  const oom = $("tile-oom");
  oom.innerHTML = s.oom !== undefined && s.oom !== null ? String(s.oom) : "—";
  oom.style.color = s.oom > 0 ? "var(--red)" : s.oom !== undefined ? "var(--teal)" : "";
  $("tile-span").innerHTML = s.samples
    ? fmtSpanHours(s.sample_span_h) + ` <small>${s.samples} sampel</small>`
    : "—";

  const hint = $("capacity-hint");
  if (!s.samples) {
    hint.textContent = "Riwayat mulai terkumpul. Tren dan estimasi akan muncul setelah beberapa menit.";
  } else if (s.sample_span_h < 2) {
    hint.textContent = "Data baru " + fmtSpanHours(s.sample_span_h) +
      ". Estimasi bertanda * belum akurat — butuh minimal 2 jam data untuk regresi tren.";
  } else {
    hint.textContent = "Estimasi penuh dari regresi linear tren pemakaian disk 14 hari terakhir. Retensi riwayat 90 hari.";
  }
}

function renderThrottle(d) {
  const tags = $("throttle-tags");
  const info = d.throttle || { now: [], occurred: [] };
  const sig = JSON.stringify(info);
  if (sig === S.lastThrottleSig) return;
  S.lastThrottleSig = sig;
  const parts = [];
  (info.now || []).forEach((t) => parts.push(`<span class="tag crit">${esc(t)}</span>`));
  (info.occurred || []).forEach((t) => parts.push(`<span class="tag warn">${esc(t)}</span>`));
  if (!parts.length) parts.push('<span class="tag ok">Tidak ada throttling / under-voltage</span>');
  tags.innerHTML = parts.join("");
}

/* ------------------------------------------------------------------- gpio */
function pinAssignment(p) {
  if (!S.gpio || !S.gpio.assignments || p.bcm === null || p.bcm === undefined) return null;
  return S.gpio.assignments[String(p.bcm)] || null;
}

function pinDisplayState(p) {
  if (p.type === "power") return "power";
  if (p.type === "ground") return "ground";
  if (p.status === "used") return "used";
  if (pinAssignment(p)) return "assigned";
  if (p.status === "free") return "free";
  return "unknown";
}

function pinStatusText(p) {
  if (p.type === "power") return "Daya";
  if (p.type === "ground") return "Ground";
  if (p.status === "used") return "Dipakai";
  if (pinAssignment(p)) return "Terpasang";
  if (p.status === "free") return "Bebas";
  if (p.status === "unknown") return "Tidak diketahui";
  return "—";
}

function pinTagClass(p) {
  if (p.type === "power" || p.type === "ground") return "neutral";
  if (p.status === "used") return "info";
  if (pinAssignment(p)) return "assigned";
  if (p.status === "free") return "ok";
  return "warn";
}

function pinStatusClass(p) {
  if (p.type === "power") return "status-power";
  if (p.type === "ground") return "status-ground";
  if (p.status === "used") return "status-used";
  if (pinAssignment(p)) return "status-assigned";
  if (p.status === "free") return "status-free";
  return "status-ground";
}

function levelText(v) {
  return v === 1 ? "HIGH" : v === 0 ? "LOW" : "—";
}

function levelHtml(v) {
  const cls = v === 1 ? "hi" : v === 0 ? "lo" : "";
  return `<span class="level-dot ${cls}"></span>${levelText(v)}`;
}

function renderGpioError(msg) {
  const text = `<div class="hint">${esc(msg)}</div>`;
  $("gpio-board").innerHTML = text;
  $("pin-detail-body").innerHTML = text;
  $("device-list").innerHTML = text;
  $("gpio-config").innerHTML = text;
  $("pin-table-body").innerHTML = `<tr><td colspan="6" class="hint">${esc(msg)}</td></tr>`;
  ["stat-free", "stat-total", "stat-used", "stat-devices", "stat-buses"].forEach((id) => {
    $(id).textContent = "—";
  });
  $("stat-used-list").textContent = "—";
  $("stat-bus-list").textContent = "—";
  $("device-count").textContent = "—";
  $("gpio-updated").textContent = "tidak tersedia";
  $("gpio-updated").classList.add("learning");
  $("gpio-age").textContent = "—";
  $("gpio-source").textContent = "—";
}

function updateGpioStats(g) {
  const assignments = g.assignments || {};
  const gpioPins = g.pins.filter((p) => p.type === "gpio");
  const usedPins = gpioPins.filter((p) => p.status === "used");
  const assignedIdle = gpioPins.filter((p) => p.status !== "used" && assignments[String(p.bcm)]);
  const freePins = gpioPins.filter((p) => p.status === "free" && !assignments[String(p.bcm)]);
  $("stat-free").textContent = freePins.length;
  $("stat-total").textContent = gpioPins.length;
  $("stat-used").textContent = usedPins.length + assignedIdle.length;
  const parts = [];
  if (usedPins.length) parts.push(usedPins.length + " diklaim");
  if (assignedIdle.length) parts.push(assignedIdle.length + " terpasang");
  $("stat-used-list").textContent = parts.join(" · ") || "tidak ada pin dipakai";
  $("stat-used-list").title = usedPins.map((p) => "GP" + p.bcm).join(" · ");
  const groups = new Set(Object.values(assignments).map((a) => a.type));
  const unmappedUsed = usedPins.filter((p) => !assignments[String(p.bcm)]).length;
  $("stat-devices").textContent = groups.size || g.devices.length;
  $("stat-device-sub").textContent = groups.size
    ? g.devices.length + " driver · " + Object.keys(assignments).length + " pin mapping" +
      (unmappedUsed ? " · " + unmappedUsed + " pin bus" : "")
    : "1-Wire · I2C · SPI · HAT";
  $("stat-buses").textContent = g.counts.buses_active;
  const active = g.buses.filter((b) => b.status === "aktif").map((b) => b.name);
  $("stat-bus-list").textContent = active.length ? active.join(" · ") : "tidak ada bus aktif";
  $("device-count").textContent = g.devices.length + " driver";
}

function updateGpioAge(g) {
  const age = g.age_s === null || g.age_s === undefined ? null : Number(g.age_s);
  const offline = g.status && g.status !== "online";
  let text;
  if (offline) {
    text = "SSH " + g.status + (age !== null ? " · " + (age < 2 ? "baru saja" : Math.round(age) + " dtk lalu") : "");
  } else if (age === null) {
    text = "menunggu data…";
  } else {
    text = age < 2 ? "baru saja" : Math.round(age) + " dtk lalu";
  }
  const pill = $("gpio-updated");
  pill.textContent = text;
  pill.classList.toggle("learning", offline || age === null || age > 12);
  $("gpio-age").textContent = text;
  $("gpio-source").textContent = g.source === "pinctrl" ? "pinctrl + gpioinfo" : "gpioinfo";
}

function boardPinHtml(p) {
  const assign = pinAssignment(p);
  let cls = p.type === "gpio" ? (p.status === "used" ? "used" : assign ? "assigned" : p.status) : p.type;
  const selected = S.selectedPhys === p.phys ? " selected" : "";
  let label, func;
  if (p.type === "gpio") {
    label = "GP" + p.bcm;
    if (p.status === "used") func = p.device || (assign && assign.short) || p.consumer || p.func_label || "dipakai";
    else if (assign) func = assign.short;
    else if (p.status === "free") func = "bebas";
    else func = p.func_label || "?";
  } else {
    label = p.name;
    func = p.type === "power" ? "daya" : "ground";
  }
  const lvl = p.type === "gpio"
    ? `<span class="lvl ${p.level === 1 ? "hi" : p.level === 0 ? "lo" : ""}"></span>`
    : "";
  const title = `Pin ${p.phys} · ${p.type === "gpio" ? "GPIO" + p.bcm : p.name} · ${pinStatusText(p)}` +
    (p.type === "gpio" ? " · " + (p.func_label || "") + (p.consumer ? " · " + p.consumer : "") + (assign ? " · " + assign.label : "") : "");
  return `<button type="button" class="hpin ${cls}${selected}" data-phys="${p.phys}" title="${esc(title)}">
    <span class="pn">${p.phys}</span>
    <span class="pl">${esc(label)}</span>
    <span class="pf">${esc(func)}</span>
    ${lvl}
  </button>`;
}

function renderBoard(g) {
  let html = "";
  for (let row = 0; row < 20; row++) {
    const left = g.pins.find((p) => p.phys === row * 2 + 1);
    const right = g.pins.find((p) => p.phys === row * 2 + 2);
    if (left) html += boardPinHtml(left);
    if (right) html += boardPinHtml(right);
  }
  $("gpio-board").innerHTML = html;
}

function renderPinDetail(g) {
  const p = g.pins.find((x) => x.phys === S.selectedPhys);
  if (!p) {
    $("pin-badge").textContent = "pilih pin";
    $("pin-detail-body").innerHTML = '<div class="hint">Pilih salah satu pin pada header 40-pin.</div>';
    return;
  }
  $("pin-badge").textContent = "pin " + p.phys;
  const row = (k, v, cls) => `<div class="pin-row"><span class="k">${k}</span><span class="v ${cls || ""}">${v}</span></div>`;
  const assign = pinAssignment(p);
  let rows;
  if (p.type === "gpio") {
    rows = row("Fungsi", esc(p.func_label || p.func || "—")) +
      row("Level", levelHtml(p.level), "mono") +
      row("Pull", esc(PULL_LABEL[p.pull] || p.pull || "—")) +
      row("Consumer", p.consumer ? `<span class="mono">${esc(p.consumer)}</span>` : "—") +
      row("Perangkat", p.device ? esc(p.device) : "—") +
      (assign ? row("Terpasang", esc(assign.label)) : "") +
      row("Kemampuan", esc(p.alt || "—"));
    if (p.note) rows += row("Catatan", esc(p.note));
  } else {
    rows = row("Tegangan", esc(p.name)) + row("Keterangan", esc(p.note || "—"));
  }
  let note = "";
  if (p.status === "used") {
    note = `<p class="hint pin-note">Pin sedang dipakai oleh ${esc(p.device || p.consumer || p.func_label || "peripheral")}.</p>`;
  } else if (assign) {
    note = `<p class="hint pin-note">Perangkat terpasang menurut konfigurasi testing (${esc(assign.label)}), tetapi pin belum diklaim driver.</p>`;
  } else if (p.status === "free") {
    note = '<p class="hint pin-note">Tidak ada driver yang mengklaim pin ini. Pin tersedia untuk dipakai.</p>';
  } else if (p.status === "unknown") {
    note = '<p class="hint pin-note">Status tidak bisa dipastikan karena data pinctrl/gpioinfo tidak lengkap.</p>';
  }
  $("pin-detail-body").innerHTML = `
    <div class="pin-hero">
      <div>
        <div class="pin-name">${p.type === "gpio" ? "GPIO" + p.bcm : esc(p.name)}</div>
        <div class="pin-sub">Pin fisik ${p.phys} · ${p.type === "gpio" ? "header GPIO" : "pin daya"}</div>
      </div>
      <span class="tag ${pinTagClass(p)}">${pinStatusText(p)}</span>
    </div>
    <div class="pin-rows">${rows}</div>
    ${note}`;
}

function renderDevices(g) {
  if (!g.devices.length) {
    $("device-list").innerHTML = '<div class="empty-state"><div class="device-name">Tidak ada perangkat yang terdeteksi</div><div class="device-meta">Tidak ada sensor 1-Wire, perangkat I2C/SPI berdriver, HAT, atau consumer GPIO di header.</div></div>';
    return;
  }
  $("device-list").innerHTML = g.devices.map((d) => {
    const pins = (d.pins || []).filter((x) => x !== null && x !== undefined);
    const meta = [d.bus, pins.length ? "pin " + pins.join(", ") : "", d.detail].filter(Boolean).join(" · ");
    return `<div class="device-row">
      <div class="dev-ic ${esc(d.type || "gpio")}">${esc(DEV_ICONS[d.type] || "IO")}</div>
      <div class="device-info">
        <div class="device-name">${esc(d.name)}</div>
        <div class="device-meta">${esc(meta)}</div>
      </div>
      ${d.value ? `<div class="device-val">${esc(d.value)}</div>` : ""}
    </div>`;
  }).join("");
}

function renderConfig(g) {
  const busRows = (g.buses || []).map((b) => `<div class="bus-row">
    <span class="bus-name"><i class="bus-dot ${b.status === "aktif" ? "on" : "off"}"></i>${esc(b.name)}</span>
    <span class="bus-detail">${esc(b.detail || "")}</span>
    <span class="bus-pins">${(b.pins || []).map((p) => `<span class="pchip">${p}</span>`).join("")}</span>
  </div>`).join("");

  const chips = (g.overlays || []).map((o) => `<span class="chip-code">dtoverlay=${esc(o)}</span>`)
    .concat((g.dtparams || []).map((o) => `<span class="chip-code">dtparam=${esc(o)}</span>`));

  let hat = '<div class="hint">Tidak ada HAT EEPROM terdeteksi.</div>';
  if (g.hat) {
    hat = `<div class="device-row">
      <div class="dev-ic hat">HAT</div>
      <div class="device-info">
        <div class="device-name">${esc(g.hat.product || "HAT")}</div>
        <div class="device-meta">${esc(g.hat.vendor || "")}${g.hat.uuid ? " · " + esc(g.hat.uuid) : ""}</div>
      </div>
    </div>`;
  }

  $("gpio-config").innerHTML = `
    <div class="subhead-sm">Bus</div>
    ${busRows || '<div class="hint">Tidak ada data bus.</div>'}
    <div class="subhead-sm">Overlay / parameter</div>
    <div class="chips">${chips.join("") || '<span class="hint">Tidak ada overlay terdeteksi.</span>'}</div>
    <div class="subhead-sm">HAT</div>
    ${hat}
    <div class="subhead-sm">Di luar header</div>
    <div class="hint">GPIO42 = LED aktivitas; GPIO34–39 = SD card; GPIO28–29 &amp; 46–57 = Ethernet RGMII; GPIO30–33 = UART internal; gpiochip1 = kontrol firmware (BT/WiFi/daya). Tidak dihitung sebagai pin header.</div>
    <div class="subhead-sm">Sumber</div>
    <div class="hint">pinctrl (fungsi, pull, level) + gpioinfo (consumer) + sysfs (1-Wire/I2C/SPI). Node spidev hanya menandakan bus siap, belum tentu ada perangkat fisik.</div>`;
}

function renderPinTable(g) {
  const filter = S.pinFilter;
  let pins = g.pins;
  if (filter === "free") {
    pins = pins.filter((p) => p.type === "gpio" && pinDisplayState(p) === "free");
  } else if (filter === "used") {
    pins = pins.filter((p) => p.type === "gpio" && (pinDisplayState(p) === "used" || pinDisplayState(p) === "assigned"));
  }
  $("pin-table-body").innerHTML = pins.map((p) => {
    const func = p.type === "gpio" ? (p.func_label || p.func || "—") : p.name;
    const gpio = p.type === "gpio" ? "GPIO" + p.bcm : "—";
    const lvl = p.type === "gpio" ? levelText(p.level) : "—";
    const assign = pinAssignment(p);
    const device = p.type === "gpio" ? (p.device || (assign && assign.label) || p.consumer || "—") : (p.note || "—");
    return `<tr data-phys="${p.phys}" class="${S.selectedPhys === p.phys ? "selected" : ""}">
      <td class="num">${p.phys}</td>
      <td class="gpio-cell">${gpio}</td>
      <td>${esc(func)}</td>
      <td class="num">${lvl}</td>
      <td><span class="status-pill ${pinStatusClass(p)}">${pinStatusText(p)}</span></td>
      <td class="dim">${esc(device)}</td>
    </tr>`;
  }).join("") || '<tr><td colspan="6" class="hint">Tidak ada pin pada filter ini.</td></tr>';

  const labels = { all: "Semua", free: "Bebas", used: "Dipakai" };
  document.querySelectorAll("#pin-filter button").forEach((btn) => {
    const key = btn.dataset.filter;
    let count;
    if (key === "all") count = g.pins.length;
    else if (key === "free") count = g.pins.filter((p) => p.type === "gpio" && pinDisplayState(p) === "free").length;
    else count = g.pins.filter((p) => p.type === "gpio" && (pinDisplayState(p) === "used" || pinDisplayState(p) === "assigned")).length;
    btn.textContent = labels[key] + " (" + count + ")";
    btn.classList.toggle("active", key === filter);
  });
}

function renderGpio() {
  const g = S.gpio;
  if (!g || g.available === false) {
    renderGpioError((g && (g.error || "Data GPIO tidak tersedia.")) || "Menunggu data GPIO dari Raspberry Pi…");
    return;
  }
  if (S.selectedPhys === null || !g.pins.some((p) => p.phys === S.selectedPhys)) {
    const preferred = g.pins.find((p) => p.type === "gpio" && p.status === "used") ||
      g.pins.find((p) => p.type === "gpio");
    S.selectedPhys = preferred ? preferred.phys : null;
  }
  updateGpioStats(g);
  renderBoard(g);
  renderPinDetail(g);
  renderDevices(g);
  renderConfig(g);
  renderPinTable(g);
  updateGpioAge(g);
}

function selectPin(phys) {
  S.selectedPhys = Number(phys);
  if (!S.gpio) return;
  renderBoard(S.gpio);
  renderPinDetail(S.gpio);
  renderPinTable(S.gpio);
}

async function loadGpio() {
  try {
    const res = await fetch("/api/gpio", { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    S.gpio = await res.json();
    renderGpio();
  } catch (err) {
    if (S.gpio) {
      $("gpio-updated").textContent = "server tidak tersedia";
      $("gpio-updated").classList.add("learning");
    } else {
      renderGpioError("Tidak bisa mengambil data GPIO: " + err.message);
    }
  }
}

function startGpioPolling() {
  stopGpioPolling();
  S.gpioTimer = setInterval(() => {
    if (!document.hidden && S.view === "gpio") loadGpio();
  }, 3000);
}

function stopGpioPolling() {
  if (S.gpioTimer) {
    clearInterval(S.gpioTimer);
    S.gpioTimer = null;
  }
}

/* --------------------------------------------------------------------- log */
const LOG_CAT = { auth: "Auth", connection: "Koneksi", hardware: "Hardware", server: "Server", user: "Akun", other: "Lain" };

function fmtLogTime(ts) {
  const d = new Date(ts * 1000);
  if (isNaN(d.getTime())) return "—";
  return d.toLocaleString("id-ID", {
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}

function logQuery() {
  const params = new URLSearchParams();
  const category = $("log-category").value;
  const level = $("log-level").value;
  const hours = $("log-hours").value;
  const q = $("log-search").value.trim();
  if (category) params.set("category", category);
  if (level) params.set("level", level);
  if (hours !== "") params.set("hours", hours);
  if (q) params.set("q", q);
  params.set("limit", String(S.log.limit));
  return params;
}

async function loadLogs() {
  if (S.log.loading) return;
  S.log.loading = true;
  try {
    const res = await fetch("/api/logs?" + logQuery().toString(), { cache: "no-store" });
    if (!res.ok) return;
    const data = await res.json();
    S.log.items = data.items || [];
    S.log.total = data.total || 0;
    renderLogs();
  } catch { /* diamkan */ }
  finally {
    S.log.loading = false;
  }
}

function renderLogs() {
  const body = $("log-body");
  if (!body) return;
  if (!S.log.items.length) {
    body.innerHTML = '<tr><td colspan="6" class="log-empty">Belum ada log untuk filter ini.</td></tr>';
  } else {
    body.innerHTML = S.log.items.map((row) => {
      const detail = row.detail ? '<div class="log-detail">' + esc(row.detail) + "</div>" : "";
      return "<tr>" +
        '<td class="log-time">' + esc(fmtLogTime(row.ts)) + "</td>" +
        '<td><span class="log-badge ' + esc(row.level) + '">' + esc(row.level) + "</span></td>" +
        '<td class="log-cat">' + esc(LOG_CAT[row.category] || row.category) + "</td>" +
        '<td class="log-msg">' + esc(row.message) + detail + "</td>" +
        '<td class="log-actor">' + esc(row.actor || "—") + "</td>" +
        '<td class="log-ip">' + esc(row.ip || "—") + "</td>" +
        "</tr>";
    }).join("");
  }
  $("log-total").textContent = S.log.total + " entri";
  $("log-hint").textContent = S.log.items.length + " dari " + S.log.total + " entri";
  $("log-more").classList.toggle("hidden", S.log.items.length >= S.log.total);
}

function startLogPolling() {
  stopLogPolling();
  S.log.timer = setInterval(() => {
    if (!document.hidden && S.view === "log") loadLogs();
  }, 8000);
}

function stopLogPolling() {
  if (S.log.timer) {
    clearInterval(S.log.timer);
    S.log.timer = null;
  }
}

/* ------------------------------------------------------------------- users */
const ROLE_LABEL = { observer: "Observer", tester: "Tester", admin: "Admin" };

function setUserMsg(text, tone) {
  const el = $("user-form-msg");
  if (!el) return;
  el.textContent = text || "";
  el.className = "hint" + (tone ? " " + tone : "");
}

function userRoleLabel(role) {
  return ROLE_LABEL[role] || role;
}

async function fetchJSON(url, payload) {
  const opts = payload === undefined
    ? { cache: "no-store" }
    : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      cache: "no-store",
    };
  const res = await fetch(url, opts);
  let data = {};
  try {
    data = await res.json();
  } catch { /* biarkan kosong */ }
  return { res, data };
}

async function loadUsers() {
  try {
    const { res, data } = await fetchJSON("/api/users");
    if (!res.ok) return;
    S.users.items = data.items || [];
    S.users.roles = data.roles || [];
    S.users.authEnabled = data.auth_enabled !== false;
    renderUsers();
  } catch { /* diamkan */ }
}

function renderUsers() {
  const body = $("users-body");
  if (!body) return;
  const me = Auth.user ? Auth.user.id : null;
  if (!S.users.items.length) {
    body.innerHTML = '<tr><td colspan="7" class="log-empty">Belum ada akun.</td></tr>';
  } else {
    body.innerHTML = S.users.items.map((u) => {
      const self = u.id === me;
      const status = u.active
        ? '<span class="log-badge info">Aktif</span>'
        : '<span class="log-badge error">Nonaktif</span>';
      const last = u.last_login ? fmtLogTime(u.last_login) : "—";
      return "<tr>" +
        "<td>" + esc(u.name) + (self ? ' <span class="user-self">(Anda)</span>' : "") + "</td>" +
        '<td class="log-actor">' + esc(u.email || "—") + "</td>" +
        '<td><span class="role-badge ' + esc(u.role) + '">' + esc(userRoleLabel(u.role)) + "</span></td>" +
        '<td class="log-actor">' + esc(u.uid) + "</td>" +
        "<td>" + status + "</td>" +
        '<td class="log-time">' + esc(last) + "</td>" +
        '<td><div class="user-actions">' +
        '<button type="button" class="btn ghost small" data-user-edit="' + u.id + '">Edit</button>' +
        '<button type="button" class="btn ghost small" data-user-toggle="' + u.id + '">' +
        (u.active ? "Nonaktifkan" : "Aktifkan") + "</button>" +
        "</div></td>" +
        "</tr>";
    }).join("");
  }
  $("users-total").textContent = S.users.items.length + " akun";
}

function resetUserForm() {
  S.users.editing = null;
  S.users.scanToken = "";
  $("user-form").reset();
  $("user-uid").value = "";
  $("user-scan").classList.remove("hidden");
  $("user-scan").disabled = false;
  $("user-save").textContent = "Daftarkan akun";
  $("user-save").disabled = false;
  $("user-cancel").classList.add("hidden");
  setUserMsg("Scan kartu user, isi nama/email, lalu simpan.", "");
}

function editUser(id) {
  const user = S.users.items.find((item) => item.id === id);
  if (!user) return;
  S.users.editing = id;
  S.users.scanToken = "";
  $("user-uid").value = user.uid;
  $("user-name").value = user.name;
  $("user-email").value = user.email;
  $("user-role").value = user.role;
  $("user-scan").classList.add("hidden");
  $("user-save").textContent = "Simpan perubahan";
  $("user-cancel").classList.remove("hidden");
  setUserMsg("Mengedit " + user.name + ".", "");
  $("user-name").focus();
}

async function scanUserCard() {
  if (S.users.scanning) return;
  S.users.scanning = true;
  $("user-scan").disabled = true;
  setUserMsg("Menunggu kartu RFID…", "");
  try {
    const { res, data } = await fetchJSON("/api/users/scan", {});
    if (res.ok && data.ok) {
      $("user-uid").value = data.uid;
      S.users.scanToken = data.scan_token;
      setUserMsg("Kartu terbaca: " + data.uid + ". Isi nama, email, dan role.", "ok");
    } else {
      setUserMsg(data.error || "Gagal membaca kartu", "err");
    }
  } catch {
    setUserMsg("Server tidak merespons", "err");
  } finally {
    S.users.scanning = false;
    $("user-scan").disabled = false;
  }
}

async function submitUserForm(ev) {
  ev.preventDefault();
  if (S.users.saving) return;
  const name = $("user-name").value.trim();
  const email = $("user-email").value.trim();
  const role = $("user-role").value;
  if (!name || !email) {
    setUserMsg("Nama dan email wajib diisi.", "err");
    return;
  }
  let url;
  let payload;
  if (S.users.editing) {
    const existing = S.users.items.find((item) => item.id === S.users.editing);
    url = "/api/users/update";
    payload = {
      id: S.users.editing, name, email, role,
      active: !!(existing && existing.active),
    };
  } else {
    if (!S.users.scanToken) {
      setUserMsg("Scan kartu RFID dulu.", "err");
      return;
    }
    url = "/api/users";
    payload = { scan_token: S.users.scanToken, name, email, role };
  }
  S.users.saving = true;
  $("user-save").disabled = true;
  setUserMsg("Menyimpan…", "");
  try {
    const { res, data } = await fetchJSON(url, payload);
    if (res.ok && data.ok) {
      const editingSelf = S.users.editing && Auth.user && Auth.user.id === S.users.editing;
      resetUserForm();
      await loadUsers();
      if (editingSelf) {
        location.reload();
        return;
      }
      setUserMsg("Akun " + (data.user ? data.user.name : "") + " tersimpan.", "ok");
    } else {
      setUserMsg(data.error || "Gagal menyimpan akun", "err");
    }
  } catch {
    setUserMsg("Server tidak merespons", "err");
  } finally {
    S.users.saving = false;
    $("user-save").disabled = false;
  }
}

async function toggleUser(id) {
  const user = S.users.items.find((item) => item.id === id);
  if (!user) return;
  const active = !user.active;
  if (!window.confirm((active ? "Aktifkan" : "Nonaktifkan") + " akun " + user.name + "?")) return;
  try {
    const { res, data } = await fetchJSON("/api/users/update", {
      id: user.id, name: user.name, email: user.email, role: user.role, active,
    });
    if (res.ok && data.ok) {
      if (Auth.user && Auth.user.id === user.id) {
        location.reload();
        return;
      }
      await loadUsers();
    } else {
      window.alert(data.error || "Gagal mengubah status akun");
    }
  } catch {
    window.alert("Server tidak merespons");
  }
}

function setView(view, updateHash = true) {
  let blocked = false;
  if (!canView(view)) {
    view = "overview";
    blocked = true;
  }
  const prev = S.view;
  S.view = view;
  $("view-overview").classList.toggle("hidden", view !== "overview");
  $("view-gpio").classList.toggle("hidden", view !== "gpio");
  $("view-testing").classList.toggle("hidden", view !== "testing");
  $("view-log").classList.toggle("hidden", view !== "log");
  $("view-users").classList.toggle("hidden", view !== "users");
  document.querySelectorAll("#nav button").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  if (view === "gpio") {
    if (S.gpio) renderGpio();
    loadGpio();
    startGpioPolling();
  } else {
    stopGpioPolling();
  }
  if (view === "testing") {
    startTestPolling();
  } else {
    stopTestPolling();
    if (prev === "testing") sendAllOffKeepalive();
  }
  if (view === "log") {
    loadLogs();
    startLogPolling();
  } else {
    stopLogPolling();
  }
  if (view === "users") loadUsers();
  if (updateHash || blocked) {
    const hash = view === "gpio" ? "#gpio" : view === "testing" ? "#testing"
      : view === "log" ? "#log" : view === "users" ? "#users" : "";
    history.replaceState(null, "", location.pathname + location.search + hash);
  }
  if (view === "overview") requestAnimationFrame(requestDraw);
}


/* ----------------------------------------------------------------- testing */
function setTestMsg(text, kind) {
  const el = $("test-msg");
  el.textContent = text || "";
  el.className = "test-msg" + (kind ? " " + kind : "");
}

function sendAllOffKeepalive() {
  try {
    fetch("/api/test/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "all_off" }),
      keepalive: true,
    }).catch(() => {});
  } catch { /* ignore */ }
}

async function postTestJSON(url, payload) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  let data;
  try {
    data = await res.json();
  } catch {
    throw new Error("HTTP " + res.status);
  }
  if (!res.ok || !data.ok) throw new Error(data.error || "HTTP " + res.status);
  return data;
}

function renderTestMapping() {
  const cfg = S.testConfig;
  if (!cfg) return;
  const d = cfg.devices || {};
  const groups = [];
  const add = (label, items) => {
    if (items.length) groups.push({ label, items });
  };
  add("Tombol", (d.buttons || []).map((b) => `${b.name} · GP${b.pin}`));
  add("LED", (d.leds || []).map((l) => `${l.name} · GP${l.pin}`));
  add("Relay", (d.relays || []).map((r) => `${r.label || r.name} · GP${r.pin}`));
  add("Buzzer", d.buzzer ? [`GP${d.buzzer.pin}`] : []);
  add("HX711", d.hx711 ? [`DT GP${d.hx711.dt_pin}`, `SCK GP${d.hx711.sck_pin}`] : []);
  add("RFID", d.rfid ? ["SPI0 CE0", `RST GP${d.rfid.rst_pin}`] : []);
  add("1-Wire", d.thermometer ? [`GP${d.thermometer.pin}`] : []);

  $("test-mapping").innerHTML = groups.map((g) => `<div class="map-group">
    <span class="map-label">${esc(g.label)}</span>
    <span class="map-chips">${g.items.map((x) => `<span class="pchip">${esc(x)}</span>`).join("")}</span>
  </div>`).join("") || '<div class="hint">Konfigurasi tidak tersedia.</div>';
  $("test-map-source").textContent = "devices.json";
  $("test-source-label").textContent = (d.source || "devices.json");
}

function setTestAgent(online, error) {
  const pill = $("test-agent-pill");
  pill.textContent = online ? "Agent online" : "Agent offline";
  pill.classList.toggle("learning", !online);
  pill.classList.toggle("offline", !online);
  pill.classList.toggle("online", online);
  pill.title = error || "";
}

function renderTestLists() {
  const cfg = S.testConfig;
  const st = S.testStatus;
  if (!cfg || !st) return;
  const devices = cfg.devices || {};
  const outputs = st.outputs || {};
  const leds = devices.leds || [];
  const relays = devices.relays || [];
  const buttons = devices.buttons || [];
  const ledsOn = outputs.leds || {};
  const relaysOn = outputs.relays || {};

  $("led-list").innerHTML = leds.map((led) => {
    const on = !!ledsOn[led.name];
    const color = led.color || "#4dd6c1";
    return `<div class="test-row">
      <span class="test-dot ${on ? "on" : ""}" style="background:${on ? color : "rgba(148,163,184,.22)"}"></span>
      <span class="test-name">${esc(led.name)} <small>GP${led.pin}</small></span>
      <span class="test-state ${on ? "on" : ""}">${on ? "ON" : "OFF"}</span>
      <span class="test-btns">
        <button type="button" class="btn small ${on ? "" : "primary"}" data-test="led-on" data-name="${esc(led.name)}">ON</button>
        <button type="button" class="btn small ghost" data-test="led-off" data-name="${esc(led.name)}">OFF</button>
      </span>
    </div>`;
  }).join("");
  const ledCount = leds.filter((l) => ledsOn[l.name]).length;
  $("led-summary").textContent = ledCount ? ledCount + " ON" : "semua OFF";

  $("relay-list").innerHTML = relays.map((relay) => {
    const on = !!relaysOn[relay.name];
    const until = S.testRelayUntil[relay.name] || 0;
    const left = on && until ? Math.max(0, Math.ceil((until - Date.now()) / 1000)) : 0;
    if (!on && until) delete S.testRelayUntil[relay.name];
    const stateText = on ? (left ? "ON " + left + "s" : "ON") : "OFF";
    return `<div class="test-row">
      <span class="test-dot ${on ? "on" : ""}"></span>
      <span class="test-name">${esc(relay.label || relay.name)} <small>GP${relay.pin}</small></span>
      <span class="test-state ${on ? "on" : ""}">${stateText}</span>
      <span class="test-btns">
        <button type="button" class="btn small primary" data-test="relay-pulse" data-name="${esc(relay.name)}">Pulse 20s</button>
        <button type="button" class="btn small ghost" data-test="relay-off" data-name="${esc(relay.name)}">OFF</button>
      </span>
    </div>`;
  }).join("");
  $("relay-summary").textContent = outputs.relay_ready ? "siap" : "belum disiapkan";
  $("relay-mode").textContent = "Logika: aktif " + (st.relay_active_low ? "LOW" : "HIGH");

  $("buzzer-summary").textContent = outputs.buzzer ? "ON" : "off";
  $("buzzer-summary").classList.toggle("learning", false);

  const pressedCount = buttons.filter((b) => (st.buttons[b.name] || {}).pressed).length;
  $("button-summary").textContent = pressedCount ? pressedCount + " ditekan" : buttons.length + " tombol";
  $("button-list").innerHTML = buttons.map((btn) => {
    const info = st.buttons[btn.name] || {};
    const pressed = !!info.pressed;
    return `<div class="test-row">
      <span class="test-dot ${pressed ? "pressed" : ""}"></span>
      <span class="test-name">${esc(btn.name)} <small>GP${btn.pin}</small></span>
      <span class="test-state ${pressed ? "pressed" : ""}">${pressed ? "DITEKAN" : "LEPAS"}</span>
      <span class="test-state">${info.events || 0}×</span>
    </div>`;
  }).join("");
}

async function loadTestConfig() {
  try {
    const res = await fetch("/api/test/config", { cache: "no-store" });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || "Konfigurasi testing tidak tersedia");
    S.testConfig = data;
    S.testRelayActiveLow = !!data.relay_active_low;
    renderTestMapping();
    if (data.error) setTestMsg(data.error, "err");
    if (S.testStatus) renderTestLists();
  } catch (err) {
    setTestMsg("Konfigurasi testing gagal: " + err.message, "err");
  }
}

async function loadTestStatus(force = false) {
  if (S.view !== "testing") return;
  if (S.testBusy && !force) return;
  try {
    const res = await fetch("/api/test/status", { cache: "no-store" });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || "Agent GPIO belum siap");
    S.testStatus = data.agent;
    S.testRelayActiveLow = !!data.relay_active_low;
    setTestAgent(true, "");
    renderTestLists();
  } catch (err) {
    setTestAgent(false, err.message);
    if (!S.testStatus) setTestMsg("Agent testing offline: " + err.message, "err");
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForTestIdle(maxMs = 3000) {
  const end = Date.now() + maxMs;
  while (S.testBusy && Date.now() < end) {
    await sleep(100);
  }
  return !S.testBusy;
}

async function testAction(payload, opts = {}) {
  if (!opts.fast && S.testBusy && !(await waitForTestIdle(3000))) {
    setTestMsg("Perangkat masih sibuk, coba lagi…", "busy");
    return false;
  }
  S.testBusy = true;
  if (opts.busy) setTestMsg(opts.busy, "busy");
  const started = performance.now();
  let ok = false;
  try {
    const data = await postTestJSON("/api/test/action", payload);
    const elapsed = Math.round(performance.now() - started);
    const agentMs = data && data.agent_ms !== undefined ? data.agent_ms : null;
    const suffix = opts.timing
      ? " · " + elapsed + " ms" + (agentMs !== null ? " (agent " + agentMs + " ms)" : "")
      : "";
    setTestMsg((opts.done || "Perintah berhasil.") + suffix, "ok");
    ok = true;
  } catch (err) {
    setTestMsg("Gagal: " + err.message, "err");
  } finally {
    S.testBusy = false;
  }
  if (!opts.fast) await loadTestStatus(true);
  return ok;
}

async function readTemperature() {
  if (S.testBusy || S.view !== "testing" || document.hidden) return;
  S.testBusy = true;
  if ($("temp-value").textContent === "—") $("temp-state").textContent = "membaca…";
  try {
    const data = await postTestJSON("/api/test/read", { sensor: "thermometer" });
    $("temp-value").textContent = data.temp_c.toFixed(2) + " °C";
    $("temp-id").textContent = data.sensor || "DS18B20";
    $("temp-state").textContent = "ok";
  } catch (err) {
    $("temp-state").textContent = "error";
    $("temp-value").textContent = "—";
    $("temp-id").textContent = err.message;
  } finally {
    S.testBusy = false;
  }
}

async function readLoadcell() {
  if (S.testBusy || S.view !== "testing" || document.hidden) return;
  S.testBusy = true;
  if ($("loadcell-raw").textContent === "—") $("loadcell-state").textContent = "membaca…";
  try {
    const data = await postTestJSON("/api/test/read", { sensor: "loadcell" });
    $("loadcell-raw").textContent = data.raw == null ? "—" : Math.round(data.raw).toLocaleString("id-ID");
    $("loadcell-grams").textContent = data.grams == null ? "—" : data.grams.toFixed(1) + " g";
    $("loadcell-ml").textContent = data.water_ml == null ? "—" : data.water_ml.toFixed(0) + " mL";
    $("loadcell-state").textContent = "ok";
    const capText = data.capacity_ml == null ? "—" : Math.round(data.capacity_ml) + " mL";
    const volText = data.water_ml == null ? "—" : Math.round(data.water_ml) + " mL";
    let note = "GPIO" + data.pins.dt_pin + "/" + data.pins.sck_pin + " · " + volText + " / " + capText + " · dibaca tiap 5 detik";
    const cp = data.calibration_pins || {};
    if (data.calibrated && (cp.dt_pin !== data.pins.dt_pin || cp.sck_pin !== data.pins.sck_pin)) {
      note += " · kalibrasi lama GPIO" + cp.dt_pin + "/" + cp.sck_pin + ", verifikasi";
    }
    if (data.capacity_ml && data.water_ml != null && data.water_ml > data.capacity_ml) {
      note += " · melebihi kapasitas " + data.capacity_ml + " mL";
    }
    $("loadcell-note").textContent = note;
  } catch (err) {
    $("loadcell-state").textContent = "error";
    $("loadcell-note").textContent = err.message;
  } finally {
    S.testBusy = false;
  }
}

async function readRfid() {
  const btn = $("rfid-read");
  if (btn.disabled) return;
  btn.disabled = true;
  if (S.testBusy && !(await waitForTestIdle(5000))) {
    setTestMsg("Perangkat masih sibuk, coba lagi…", "busy");
    btn.disabled = false;
    return;
  }
  S.testBusy = true;
  $("rfid-result").textContent = "Mencari kartu selama 5 detik…";
  setTestMsg("RFID membaca… tempelkan kartu.", "busy");
  try {
    const data = await postTestJSON("/api/test/read", { sensor: "rfid" });
    $("rfid-version").textContent = data.version || "—";
    if (data.detected) {
      $("rfid-result").innerHTML = `Kartu terdeteksi<br>UID <span class="uid">${esc(data.uid)}</span>`;
      setTestMsg("RFID: kartu terbaca.", "ok");
    } else {
      $("rfid-result").innerHTML = `Firmware ${esc(data.version || "—")} · ${esc(data.message || "tidak ada kartu")}`;
      setTestMsg("RFID: tidak ada kartu dalam 5 detik.", "err");
    }
  } catch (err) {
    $("rfid-result").textContent = "Error: " + err.message;
    setTestMsg("RFID gagal: " + err.message, "err");
  } finally {
    S.testBusy = false;
    btn.disabled = false;
  }
  await loadTestStatus(true);
}

function startTestPolling() {
  stopTestPolling();
  loadTestConfig();
  loadTestStatus(true);
  readTemperature();
  S.testTimer = setInterval(() => {
    if (!document.hidden) loadTestStatus();
  }, 1000);
  S.testTempTimer = setInterval(() => {
    if (!document.hidden) readTemperature();
  }, 5000);
  S.testLoadStart = setTimeout(() => {
    if (S.view !== "testing") return;
    readLoadcell();
    S.testLoadTimer = setInterval(() => {
      if (!document.hidden) readLoadcell();
    }, 5000);
  }, 3000);
}

function stopTestPolling() {
  [S.testTimer, S.testTempTimer, S.testLoadTimer, S.testLoadStart].forEach((timer) => {
    if (timer) {
      clearInterval(timer);
      clearTimeout(timer);
    }
  });
  S.testTimer = null;
  S.testTempTimer = null;
  S.testLoadTimer = null;
  S.testLoadStart = null;
}

function onTick(d) {
  if (!d || !d.mem || !d.cpu) return;
  S.latest = d;
  S.lastTickAt = Date.now();
  const memPct = d.mem.total ? (d.mem.used / d.mem.total) * 100 : 0;
  S.ticks.push({
    t: d.t,
    cpu: d.cpu.pct,
    memPct,
    temp: d.temp,
    rx: d.net.rx_bps,
    tx: d.net.tx_bps,
    rd: d.io.read_bps,
    wr: d.io.write_bps,
    load1: d.cpu.load[0],
  });
  if (S.ticks.length > 900) S.ticks.splice(0, S.ticks.length - 900);

  setStatus("online");
  updateGauges(d);
  renderProcs(d);
  renderSystemInfo(d);
  renderThrottle(d);
  $("footer-updated").textContent = fmtClock(Date.now());
  requestDraw();
}

function connect() {
  const es = new EventSource("/api/stream");
  es.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    if (msg.type === "hello") {
      setStatus(msg.status || "connecting", msg.error);
      if (msg.latest) onTick(msg.latest);
    } else if (msg.type === "tick") {
      onTick(msg.data);
    } else if (msg.type === "status") {
      setStatus(msg.status, msg.error);
    }
  };
  es.onerror = () => {
    if (S.status !== "offline") setStatus("reconnecting", "EventSource gagal, mencoba lagi…");
  };
}

/* --------------------------------------------------------------- fetchers */
async function loadSummary() {
  try {
    const r = await fetch("/api/summary", { cache: "no-store" });
    if (!r.ok) return;
    renderSummary(await r.json());
  } catch { /* server sementara tidak tersedia */ }
}

async function loadHistory(hours) {
  S.historyHours = hours;
  document.querySelectorAll("#range-tabs button").forEach((b) => {
    b.classList.toggle("active", Number(b.dataset.hours) === hours);
  });
  try {
    const r = await fetch("/api/history?hours=" + hours, { cache: "no-store" });
    if (!r.ok) return;
    S.history = await r.json();
    drawHistory();
  } catch { /* diamkan */ }
}

/* ---------------------------------------------------------------- auth RFID */
const Auth = {
  enabled: false, authenticated: true, started: false, busy: false, timer: null, error: "",
  user: null, permissions: { testing: true, logs: true, users: false },
};
const nativeFetch = window.fetch.bind(window);

window.fetch = async function (...args) {
  const res = await nativeFetch(...args);
  if (res.status === 401) {
    const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
    if (!url.includes("/api/auth/")) {
      Auth.authenticated = false;
      showLoginGate();
    }
  }
  return res;
};

function setLoginStatus(text, tone) {
  const el = $("login-status");
  if (!el) return;
  el.textContent = text;
  el.className = "login-status" + (tone ? " " + tone : "");
}

function setLoginSpinner(on) {
  const el = $("login-spinner");
  if (el) el.classList.toggle("hidden", !on);
}

function hideLoginGate() {
  const gate = $("login-gate");
  if (gate) gate.hidden = true;
  document.body.classList.remove("locked");
  if (Auth.timer) {
    clearTimeout(Auth.timer);
    Auth.timer = null;
  }
  const out = $("logout-btn");
  if (out) out.classList.toggle("hidden", !Auth.enabled);
}

function defaultPermissions() {
  return { testing: true, logs: true, users: false };
}

function canView(view) {
  if (view === "testing") return !!Auth.permissions.testing;
  if (view === "log") return !!Auth.permissions.logs;
  if (view === "users") return !!Auth.permissions.users;
  return true;
}

function applyAuthUI() {
  const perms = Auth.permissions || defaultPermissions();
  document.querySelectorAll("#nav button").forEach((btn) => {
    const view = btn.dataset.view;
    const allowed = view === "testing" ? !!perms.testing
      : view === "log" ? !!perms.logs
        : view === "users" ? !!perms.users : true;
    btn.classList.toggle("hidden", !allowed);
  });
  const chip = $("user-chip");
  if (!chip) return;
  if (Auth.user) {
    chip.classList.remove("hidden");
    $("user-chip-name").textContent = Auth.user.name || "—";
    const roleEl = $("user-chip-role");
    roleEl.textContent = Auth.user.role || "";
    roleEl.className = "role-badge" + (Auth.user.role ? " " + Auth.user.role : "");
  } else {
    chip.classList.add("hidden");
  }
}

function showLoginGate() {
  const gate = $("login-gate");
  if (!gate || !gate.hidden) return;
  gate.hidden = false;
  document.body.classList.add("locked");
  const out = $("logout-btn");
  if (out) out.classList.add("hidden");
  setLoginStatus(Auth.error || "Tempelkan kartu RFID…", Auth.error ? "err" : "");
  authPoll();
}

async function authPoll() {
  if (Auth.busy) return;
  if (Auth.timer) {
    clearTimeout(Auth.timer);
    Auth.timer = null;
  }
  Auth.busy = true;
  setLoginSpinner(true);
  try {
    const res = await nativeFetch("/api/auth/rfid", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      cache: "no-store",
    });
    const data = await res.json().catch(() => ({}));
    if (data.authenticated) {
      Auth.authenticated = true;
      Auth.enabled = data.enabled !== false;
      Auth.user = data.user || null;
      Auth.permissions = data.permissions || defaultPermissions();
      applyAuthUI();
      setLoginStatus("Kartu diterima. Membuka dashboard…", "ok");
      setLoginSpinner(false);
      if (Auth.started) {
        location.reload();
        return;
      }
      startDashboard();
      return;
    }
    if (data.reason === "unregistered") {
      setLoginStatus("Kartu belum terdaftar. Minta admin mendaftarkan akun.", "err");
    } else if (data.reason === "inactive") {
      setLoginStatus("Akun nonaktif. Hubungi admin.", "err");
    } else if (data.reason === "no_card") {
      setLoginStatus("Tempelkan kartu RFID…", "");
    } else if (data.detected) {
      setLoginStatus("Kartu tidak dikenal: " + (data.uid || "—"), "err");
    } else if (data.error) {
      setLoginStatus(data.error, "err");
    } else {
      setLoginStatus("Tempelkan kartu RFID…", "");
    }
  } catch (err) {
    setLoginStatus("Server tidak merespons. Mencoba lagi…", "err");
  } finally {
    Auth.busy = false;
    setLoginSpinner(false);
    const gate = $("login-gate");
    if (gate && !gate.hidden) Auth.timer = setTimeout(authPoll, 600);
  }
}

function startDashboard() {
  hideLoginGate();
  applyAuthUI();
  if (Auth.started) return;
  Auth.started = true;
  initDashboard();
}

async function checkSession() {
  if (!Auth.enabled || !Auth.started || document.hidden) return;
  try {
    const res = await nativeFetch("/api/auth/status", { cache: "no-store" });
    const data = await res.json();
    if (!data.authenticated) {
      Auth.authenticated = false;
      showLoginGate();
      return;
    }
    Auth.user = data.user || null;
    Auth.permissions = data.permissions || defaultPermissions();
    applyAuthUI();
  } catch (err) { /* server sedang offline */ }
}

async function logout() {
  try {
    await nativeFetch("/api/auth/logout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
  } catch (err) { /* tetap reload */ }
  location.reload();
}

async function init() {
  const retry = $("login-retry");
  if (retry) retry.addEventListener("click", () => { if (!Auth.busy) authPoll(); });
  const out = $("logout-btn");
  if (out) out.addEventListener("click", logout);

  let state = { enabled: false, authenticated: true };
  try {
    const res = await nativeFetch("/api/auth/status", { cache: "no-store" });
    state = await res.json();
  } catch (err) { /* biarkan dashboard tampil offline */ }

  Auth.enabled = !!state.enabled;
  Auth.authenticated = state.authenticated !== false;
  Auth.error = state.error || "";
  Auth.user = state.user || null;
  Auth.permissions = state.permissions || (Auth.enabled ? {} : defaultPermissions());
  applyAuthUI();

  if (Auth.enabled && !Auth.authenticated) {
    showLoginGate();
    return;
  }
  startDashboard();
  if (Auth.enabled) setInterval(checkSession, 60000);
}

function initDashboard() {
  document.querySelectorAll("#range-tabs button").forEach((btn) => {
    btn.addEventListener("click", () => loadHistory(Number(btn.dataset.hours)));
  });
  document.querySelectorAll("#proc-tabs button").forEach((btn) => {
    btn.addEventListener("click", () => {
      S.procMode = btn.dataset.mode;
      document.querySelectorAll("#proc-tabs button").forEach((b) =>
        b.classList.toggle("active", b === btn));
      S.lastProcSig = "";
      if (S.latest) renderProcs(S.latest);
    });
  });

  document.querySelectorAll("#nav button").forEach((btn) => {
    btn.addEventListener("click", () => setView(btn.dataset.view));
  });

  $("log-category").addEventListener("change", () => { S.log.limit = 100; loadLogs(); });
  $("log-level").addEventListener("change", () => { S.log.limit = 100; loadLogs(); });
  $("log-hours").addEventListener("change", () => { S.log.limit = 100; loadLogs(); });
  $("log-search").addEventListener("input", () => {
    if (S.log.searchTimer) clearTimeout(S.log.searchTimer);
    S.log.searchTimer = setTimeout(() => { S.log.limit = 100; loadLogs(); }, 350);
  });
  $("log-refresh").addEventListener("click", loadLogs);
  $("log-more").addEventListener("click", () => { S.log.limit += 100; loadLogs(); });
  $("log-export").addEventListener("click", () => {
    const params = logQuery();
    params.delete("limit");
    const link = document.createElement("a");
    link.href = "/api/logs/export.csv?" + params.toString();
    document.body.appendChild(link);
    link.click();
    link.remove();
  });

  $("user-scan").addEventListener("click", scanUserCard);
  $("user-cancel").addEventListener("click", resetUserForm);
  $("user-form").addEventListener("submit", submitUserForm);
  $("users-body").addEventListener("click", (ev) => {
    const edit = ev.target.closest("button[data-user-edit]");
    if (edit) {
      editUser(Number(edit.dataset.userEdit));
      return;
    }
    const toggle = ev.target.closest("button[data-user-toggle]");
    if (toggle) toggleUser(Number(toggle.dataset.userToggle));
  });
  $("gpio-board").addEventListener("click", (ev) => {
    const btn = ev.target.closest(".hpin");
    if (btn) selectPin(btn.dataset.phys);
  });
  $("pin-table-body").addEventListener("click", (ev) => {
    const tr = ev.target.closest("tr[data-phys]");
    if (tr) selectPin(tr.dataset.phys);
  });
  document.querySelectorAll("#pin-filter button").forEach((btn) => {
    btn.addEventListener("click", () => {
      S.pinFilter = btn.dataset.filter;
      if (S.gpio) renderPinTable(S.gpio);
    });
  });

  $("test-all-off").addEventListener("click", () => testAction(
    { action: "all_off" },
    { busy: "Mematikan semua output…", done: "Semua output OFF.", fast: true },
  ));
  $("led-list").addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-test]");
    if (!btn) return;
    const name = btn.dataset.name;
    if (btn.dataset.test !== "led-on" && btn.dataset.test !== "led-off") return;
    const on = btn.dataset.test === "led-on";
    testAction({ action: "led", name, on }, { done: "LED " + name + (on ? " ON." : " OFF."), fast: true })
      .then((ok) => {
        if (!ok) return;
        if (S.testStatus && S.testStatus.outputs) {
          S.testStatus.outputs.leds = { ...(S.testStatus.outputs.leds || {}), [name]: on };
          renderTestLists();
        }
      });
  });
  $("relay-list").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-test]");
    if (!btn) return;
    const name = btn.dataset.name;
    const relay = ((S.testConfig && S.testConfig.devices.relays) || []).find((r) => r.name === name);
    const label = (relay && relay.label) || name;
    if (btn.dataset.test === "relay-pulse") {
      const ms = 20000;
      if (!window.confirm("Aktifkan relay " + label + " selama " + (ms / 1000) + " detik? Pastikan beban aman.")) return;
      const ok = await testAction(
        { action: "relay", name, on: true, confirm: true, duration_ms: ms },
        { busy: "Relay " + label + " ON…", done: "Pulse relay " + label + " dimulai (20 detik, auto-off).", fast: true, timing: true },
      );
      if (ok) {
        // Hitung mundur mulai saat perintah benar-benar diterima agent,
        // jadi angka 20 muncul bersama klik relay.
        S.testRelayUntil[name] = Date.now() + ms;
        if (S.testStatus && S.testStatus.outputs) {
          S.testStatus.outputs.relays = { ...(S.testStatus.outputs.relays || {}), [name]: true };
        }
      }
      renderTestLists();
    } else if (btn.dataset.test === "relay-off") {
      delete S.testRelayUntil[name];
      testAction({ action: "relay", name, on: false }, { done: "Relay " + label + " OFF.", fast: true })
        .then((ok) => {
          if (!ok) return;
          if (S.testStatus && S.testStatus.outputs) {
            S.testStatus.outputs.relays = { ...(S.testStatus.outputs.relays || {}), [name]: false };
            renderTestLists();
          }
        });
    }
  });
  $("relay-mode").addEventListener("click", () => {
    if (!window.confirm("Ubah logika relay? Semua relay akan dimatikan dulu.")) return;
    testAction(
      { action: "relay_mode", active_low: !S.testRelayActiveLow },
      { busy: "Mengubah logika relay…", done: "Logika relay diubah.", fast: true },
    );
  });
  $("buzzer-beep").addEventListener("click", () => testAction(
    { action: "buzzer", on: true, duration_ms: 400 },
    { busy: "Buzzer berbunyi…", done: "Beep 0,4 detik dimulai.", fast: true },
  ));
  $("buzzer-beep-long").addEventListener("click", () => testAction(
    { action: "buzzer", on: true, duration_ms: 1500 },
    { busy: "Buzzer berbunyi…", done: "Beep 1,5 detik dimulai.", fast: true },
  ));
  $("buzzer-off").addEventListener("click", () => testAction(
    { action: "buzzer", on: false },
    { done: "Buzzer OFF.", fast: true },
  ));
  $("button-reset").addEventListener("click", () => testAction(
    { action: "reset_buttons" },
    { done: "Hitungan tombol direset.", fast: true },
  ));
  $("rfid-read").addEventListener("click", readRfid);

  window.addEventListener("beforeunload", () => {
    if (S.view !== "testing") return;
    sendAllOffKeepalive();
  });

  window.addEventListener("hashchange", () => {
    const target = location.hash === "#gpio" ? "gpio" : location.hash === "#testing" ? "testing" : location.hash === "#log" ? "log" : location.hash === "#users" ? "users" : "overview";
    if (target !== S.view) setView(target, false);
  });
  if (location.hash === "#gpio") setView("gpio", false);
  else if (location.hash === "#testing") setView("testing", false);
  else if (location.hash === "#log") setView("log", false);
  else if (location.hash === "#users") setView("users", false);

  connect();
  loadSummary();
  loadHistory(6);
  [6000, 20000, 40000].forEach((ms) => setTimeout(() => {
    if (!document.hidden) { loadSummary(); loadHistory(S.historyHours); }
  }, ms));

  setInterval(() => {
    if (document.hidden) return;
    loadSummary();
    loadHistory(S.historyHours);
  }, 60000);

  setInterval(() => {
    updateBanner();
    if (S.status === "online" && S.lastTickAt && Date.now() - S.lastTickAt > 8000) {
      $("conn").classList.remove("online");
      $("conn").classList.add("offline");
      $("conn-text").textContent = "Data tertunda";
    }
  }, 2000);

  window.addEventListener("resize", requestDraw);
  if (window.ResizeObserver) {
    const ro = new ResizeObserver(() => requestDraw());
    document.querySelectorAll("canvas").forEach((c) => ro.observe(c));
  }
}

document.addEventListener("DOMContentLoaded", init);
