/* Turbo SMC dashboard — zero-build, dependency-free. */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = {
  tab: "overview",
  overview: null,
  signals: [],
  scannerRows: [],
  positions: [],
  settings: null,
  chart: null,
  chartSymbol: null,
  chartTf: "M15",
  chartLimit: 320,
  chartView: null,
  chartFollow: true,
  chartHover: null,
  chartPinch: null,
  chartLoadingOlder: false,
  symbolsLoaded: false,
  refreshing: false,
  backtest: null,
  kill: false,
  lastSignalRefresh: 0,
};

/* ------------------------------------------------------------------ */
/* helpers                                                             */
/* ------------------------------------------------------------------ */
const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const money = (v) =>
  v == null || Number.isNaN(Number(v)) ? "—" : Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const num = (v, d = 2) => (v == null || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d));
const pct = (v) => (v == null ? "—" : `${Number(v).toFixed(2)}%`);

const price = (v) => {
  if (v == null || Number.isNaN(Number(v))) return "—";
  const a = Math.abs(Number(v));
  return Number(v).toFixed(a >= 1000 ? 2 : a >= 10 ? 3 : 5);
};

const time = (v) => {
  if (!v) return "—";
  const d = typeof v === "number" ? new Date(v * 1000) : new Date(v);
  if (Number.isNaN(d.getTime())) return esc(v);
  return d.toLocaleString([], { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" });
};

const clock = (ts) => {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}:${String(d.getUTCSeconds()).padStart(2, "0")} UTC`;
};

const ago = (ts) => {
  if (!ts) return "never";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  return `${Math.floor(s / 3600)}h ago`;
};

const chip = (value, extra = "") => `<span class="chip ${esc(String(value).toLowerCase())} ${extra}">${esc(value)}</span>`;

const STATUS_LABEL = {
  PROPOSED: "Awaiting approval",
  APPROVED: "Approved",
  EXECUTING: "Executing",
  OPEN: "Open",
  REJECTED: "Rejected",
  EXPIRED: "Expired",
  STALE: "Stale",
  FAILED: "Failed",
  CLOSED: "Closed",
  waiting_retracement: "Waiting retracement",
  waiting_confirmation: "Waiting confirmation",
  waiting_engulf: "Waiting engulf",
  valid_setup: "Valid setup",
  no_trend: "No 1H trend",
  no_setup: "No setup",
};

function toast(message, kind = "") {
  const el = $("#toast");
  el.textContent = message;
  el.className = `toast show ${kind}`;
  clearTimeout(el._t);
  el._t = setTimeout(() => (el.className = "toast"), 4200);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let body = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) {
    throw new Error((body && (body.detail || body.message)) || `${res.status} ${res.statusText}`);
  }
  return body;
}

/* ------------------------------------------------------------------ */
/* tabs                                                               */
/* ------------------------------------------------------------------ */
$("#tabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab");
  if (!btn) return;
  showTab(btn.dataset.tab);
  if (btn.dataset.tab === "chart") {
    const sym = btn.dataset.symbol;
    if (sym) $("#chartSymbol").value = sym;
    loadChart();
  }
});

document.addEventListener("click", (e) => {
  const go = e.target.closest("[data-goto]");
  if (go) showTab(go.dataset.goto);
});

function showTab(name) {
  state.tab = name;
  $$(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${name}`));
  if (name === "chart") loadChart();
  if (name === "risk") loadSettings();
  if (name === "backtest") loadBacktests();
  if (name === "scanner" || name === "chart") loadScannerSymbols();
  if (name === "positions") loadPositions();
  if (name === "logs") loadAudit();
  if (name === "signals") loadSignals();
  refresh();
}

/* ------------------------------------------------------------------ */
/* overview                                                           */
/* ------------------------------------------------------------------ */
async function loadOverview() {
  const data = await api("/api/overview");
  state.overview = data;
  state.kill = !!data.kill_switch;

  const mode = $("#modeBadge");
  mode.textContent = data.simulated ? "SIMULATED DEMO" : `${data.mode.toUpperCase()} · ${data.broker.toUpperCase()}`;
  mode.className = `badge ${data.simulated ? "badge-muted" : data.mode === "live" ? "badge-bad" : "badge-warn"}`;

  const conn = $("#connBadge");
  conn.textContent = data.connected ? "CONNECTED" : "DISCONNECTED";
  conn.className = `badge ${data.connected ? "badge-good" : "badge-bad"}`;

  const clockEl = $("#clockBadge");
  if (data.sim_clock) {
    const speed = data.sim_speed ? `${data.sim_speed}× ` : "";
    clockEl.textContent = `SIM ${speed}${data.sim_paused ? "PAUSED " : ""}${clock(data.sim_clock)}`;
    clockEl.title = data.sim_paused
      ? "Simulated clock frozen while a proposal awaits approval."
      : `Simulated time advances ${data.sim_speed}× real time (one H1 bar every ${num(3600 / (data.sim_speed || 1), 1)}s).`;
  } else {
    clockEl.textContent = clock(Math.floor(Date.now() / 1000));
    clockEl.title = "Broker server time";
  }

  const killBtn = $("#killBtn");
  killBtn.textContent = state.kill ? "KILL SWITCH ON" : "KILL SWITCH";
  killBtn.className = `btn ${state.kill ? "btn-danger" : "btn-ghost"}`;

  $("#ovEquity").textContent = `$${money(data.equity)}`;
  $("#ovBalance").textContent = `balance $${money(data.balance)} · ${data.account.currency}`;
  $("#ovDrawdown").textContent = `${num(data.drawdown_pct)}%`;
  $("#ovPositions").textContent = data.open_positions;
  $("#ovInstruments").textContent = `${data.instruments} instruments monitored`;
  $("#ovRisk").textContent = `$${money(data.aggregate_risk)}`;
  const riskPct = data.risk_budget > 0 ? Math.min(100, (data.aggregate_risk / data.risk_budget) * 100) : 0;
  $("#ovRiskBar").style.width = `${riskPct}%`;
  $("#ovRiskBudget").textContent = `budget $${money(data.risk_budget)} (${num(riskPct, 0)}% used)`;
  $("#ovPending").textContent = data.pending_approvals;
  $("#ovActiveSignals").textContent = `${data.active_signals} active signal(s)`;
  $("#ovEngine").textContent = data.engine_running ? "RUNNING" : "STOPPED";
  $("#ovEngine").style.color = data.engine_running ? "var(--green)" : "var(--red)";
  $("#ovScan").textContent = `last scan ${ago(data.last_scan)} · hash ${data.config_hash}`;

  $("#signalCount").textContent = data.pending_approvals;
  $("#signalCount").classList.toggle("hot", data.pending_approvals > 0);

  const sys = [
    ["Broker", data.broker], ["Mode", data.mode], ["Live execution", data.live_enabled ? "ENABLED" : "disabled"],
    ["AutoTrading", data.trade_allowed == null ? "—"
      : data.trade_allowed ? "allowed" : "DISABLED in MT5 terminal"],
    ["Kill switch", data.kill_switch ? "ON" : "off"], ["Instruments", data.instruments],
    ["Simulation", data.simulated
      ? `${data.sim_speed}× clock · ${data.sim_paused ? "paused for approval" : "running"}`
      : "real broker data"],
    ["Uptime", `${Math.floor(data.uptime_seconds / 60)}m`], ["Config hash", data.config_hash],
    ["Last error", data.last_error || "none"],
  ];
  $("#ovSystem").innerHTML = sys.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("");

  const proposals = (await api("/api/signals?status=PROPOSED&limit=3")).signals || [];
  $("#ovSignals").innerHTML = proposals.length
    ? proposals.map(renderSignalCard).join("")
    : `<p class="empty">No proposals awaiting approval. The scanner is monitoring ${data.instruments} instruments.</p>`;
}

/* ------------------------------------------------------------------ */
/* signals                                                            */
/* ------------------------------------------------------------------ */
async function loadSignals() {
  const filter = $("#signalFilter").value;
  const q = filter ? `?status=${encodeURIComponent(filter)}&limit=100` : "?limit=100";
  const data = await api(`/api/signals${q}`);
  state.signals = data.signals || [];
  const el = $("#signalList");
  el.innerHTML = state.signals.length
    ? state.signals.map(renderSignalCard).join("")
    : `<p class="empty">No signals for this filter.</p>`;
  updateCountdowns();
}

function renderSignalCard(row) {
  const p = row.payload || {};
  const ob = p.ob || {};
  const conf = p.confirmation || {};
  const vol = p.volatility || {};
  const status = row.status;
  const pending = status === "PROPOSED";
  const dir = row.direction;
  const dirClass = dir === "BULL" ? "bull" : "bear";
  const actions = pending
    ? `<div class="signal-actions">
         <button class="btn btn-approve" data-action="approve" data-id="${esc(row.id)}">Approve &amp; execute</button>
         <button class="btn btn-reject" data-action="reject" data-id="${esc(row.id)}">Reject</button>
       </div>`
    : row.status === "OPEN"
      ? `<div class="signal-actions"><button class="btn btn-reject" data-action="close-signal" data-ticket="${esc(row.ticket)}">Close position</button></div>`
      : "";
  const expiry = pending
    ? `<span class="countdown" data-expires="${esc(row.expires_at)}">…</span>`
    : row.closed_at ? `closed ${time(row.closed_at)}` : "";
  return `
    <article class="signal">
      <div class="signal-head">
        <div>
          <div class="signal-title">${esc(row.symbol)} ${chip(dir, dirClass)} ${chip(STATUS_LABEL[status] || status)}</div>
          <div class="signal-sub">
            ${esc(p.bias || "—")} 1H bias · ${esc(p.tp_source || "—")} target ·
            1H OB ${price(ob.low)} – ${price(ob.high)} · created ${time(row.created_at)}
          </div>
        </div>
        <div class="signal-meta">${expiry}${row.ticket ? ` · ticket ${esc(row.ticket)}` : ""}${row.pnl != null ? ` · P/L ${row.pnl >= 0 ? "+" : ""}${money(row.pnl)}` : ""}</div>
      </div>
      <div class="signal-grid">
        <div><label>Entry</label><strong>${price(row.entry)}</strong></div>
        <div><label>Stop loss</label><strong style="color:var(--red)">${price(row.sl)}</strong></div>
        <div><label>Take profit</label><strong style="color:var(--green)">${price(row.tp)}</strong></div>
        <div><label>Volume</label><strong>${num(row.volume, 2)}</strong></div>
        <div><label>Risk</label><strong>$${money(row.risk_money)} (${num(p.risk_pct)}%)</strong></div>
        <div><label>Reward</label><strong>$${money(p.reward_money)}</strong></div>
        <div><label>R:R</label><strong>${num(row.rr)}</strong></div>
        <div><label>ATR / mult</label><strong>${price(p.atr)} · ${num(p.atr_mult)}</strong></div>
        <div><label>Volatility</label><strong>${num(vol.ratio)} ${esc(vol.regime || "")}</strong></div>
        <div><label>Spread</label><strong>${num(p.spread_points, 0)} pts</strong></div>
      </div>
      <div class="signal-meta">
        Confirmation: ${esc(conf.type || "rejection + engulfing")}
        ${conf.engulfing ? ` · engulf close ${price(conf.engulfing.close)} at ${time(conf.engulf_close_time)}` : ""}
      </div>
      ${row.error ? `<div class="alert alert-bad"><strong>${esc(STATUS_LABEL[status] || status)}:</strong> ${esc(row.error)}</div>` : ""}
      ${actions}
    </article>`;
}

function updateCountdowns() {
  const now = Date.now();
  $$("[data-expires]").forEach((el) => {
    const target = new Date(el.dataset.expires).getTime();
    const diff = Math.max(0, Math.floor((target - now) / 1000));
    el.textContent = diff > 0 ? `expires in ${String(Math.floor(diff / 60)).padStart(2, "0")}:${String(diff % 60).padStart(2, "0")}` : "expired";
  });
}
setInterval(updateCountdowns, 1000);

document.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-action]");
  if (!btn) return;
  const action = btn.dataset.action;
  const id = btn.dataset.id;
  if (action === "approve") {
    if (!confirm("Execute this trade now?\n\nThe signal will be revalidated (price, spread, risk capacity, bias) before the order is sent.")) return;
    btn.disabled = true;
    try {
      const res = await api(`/api/signals/${id}/approve`, { method: "POST", body: "{}" });
      toast(res.ok ? res.message : `Not executed: ${res.message}`, res.ok ? "ok" : "err");
    } catch (err) {
      toast(`Approval failed: ${err.message}`, "err");
    }
    await Promise.allSettled([loadSignals(), loadOverview()]);
  }
  if (action === "reject") {
    if (!confirm("Reject this proposal?")) return;
    btn.disabled = true;
    try {
      const res = await api(`/api/signals/${id}/reject`, { method: "POST", body: "{}" });
      toast(res.ok ? "Signal rejected" : res.message, res.ok ? "ok" : "err");
    } catch (err) {
      toast(err.message, "err");
    }
    await Promise.allSettled([loadSignals(), loadOverview()]);
  }
  if (action === "close-signal" && btn.dataset.ticket) {
    if (!confirm("Close this position at market?")) return;
    await closePosition(btn.dataset.ticket);
  }
  if (action === "select-symbol") {
    const symbol = btn.dataset.symbol;
    state.chartSymbol = symbol;
    $("#chartSymbol").value = symbol;
    showTab("chart");
    loadChart();
  }
});

/* ------------------------------------------------------------------ */
/* scanner                                                            */
/* ------------------------------------------------------------------ */
async function loadScanner() {
  const data = await api("/api/scanner");
  state.scannerRows = data.rows || [];
  renderScanner();
  populateChartSymbols();
}

function loadScannerSymbols() {
  if (!state.symbolsLoaded) {
    loadScanner().then(() => (state.symbolsLoaded = true)).catch(() => {});
  }
}

function renderScanner() {
  const q = $("#scanSearch").value.trim().toLowerCase();
  const filter = $("#scanFilter").value;
  let rows = state.scannerRows;
  if (q) rows = rows.filter((r) => r.symbol.toLowerCase().includes(q));
  if (filter === "bullish") rows = rows.filter((r) => r.bias === "BULL");
  else if (filter === "bearish") rows = rows.filter((r) => r.bias === "BEAR");
  else if (filter) rows = rows.filter((r) => r.status === filter);

  $("#scanSummary").textContent = `${rows.length} of ${state.scannerRows.length} instruments`;
  $("#scanBody").innerHTML = rows.length
    ? rows.map((r) => {
        const ob = r.active_ob;
        const obText = ob ? `${price(ob.low)} – ${price(ob.high)}` : "—";
        const obSub = ob ? `${ob.state} · ${time(ob.formed_time)}` : "";
        return `<tr class="clickable" data-action="select-symbol" data-symbol="${esc(r.symbol)}">
          <td><strong>${esc(r.symbol)}</strong><div class="signal-meta">${r.bars} bars</div></td>
          <td class="num mono">${price(r.price)}</td>
          <td>${chip(r.bias)}</td>
          <td class="num mono">${price(r.atr)}</td>
          <td>${r.regime ? chip(r.regime) : "—"}<div class="signal-meta">${num(r.volatility_ratio)}</div></td>
          <td class="mono">${obText}<div class="signal-meta">${esc(obSub)}</div></td>
          <td>${chip(STATUS_LABEL[r.status] || r.status, r.status)}${r.pending_signals ? ` <span class="pill hot">${r.pending_signals}</span>` : ""}</td>
        </tr>`;
      }).join("")
    : `<tr><td colspan="7" class="empty">No instruments match this filter.</td></tr>`;
}

$("#scanSearch").addEventListener("input", renderScanner);
$("#scanFilter").addEventListener("change", renderScanner);
$("#signalFilter").addEventListener("change", () => loadSignals().catch((e) => toast(e.message, "err")));

/* ------------------------------------------------------------------ */
/* chart                                                              */
/* ------------------------------------------------------------------ */
function populateChartSymbols() {
  const select = $("#chartSymbol");
  if (select.options.length && state.chartSymbol) return;
  const current = state.chartSymbol || select.value;
  select.innerHTML = state.scannerRows
    .map((r) => `<option value="${esc(r.symbol)}">${esc(r.symbol)}</option>`)
    .join("");
  if (current && state.scannerRows.some((r) => r.symbol === current)) select.value = current;
  else if (state.scannerRows.length) select.value = state.scannerRows[0].symbol;
  state.chartSymbol = select.value || null;
}

$("#chartSymbol")?.addEventListener("change", () => {
  state.chartSymbol = $("#chartSymbol").value;
  state.chartLimit = 320;
  state.chartView = null;
  loadChart();
});
$("#chartTf").addEventListener("click", (e) => {
  const btn = e.target.closest(".seg-btn");
  if (!btn) return;
  $$("#chartTf .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
  state.chartTf = btn.dataset.tf;
  state.chartLimit = 320;
  state.chartView = null;
  loadChart();
});
$("#chartReset").addEventListener("click", () => {
  const n = state.chart?.candles?.length || 0;
  if (!n) return;
  state.chartView = { right: n - 1, count: n };
  state.chartFollow = true;
  drawChart(state.chart);
});
$("#chartLatest").addEventListener("click", () => {
  const n = state.chart?.candles?.length || 0;
  if (!n || !state.chartView) return;
  state.chartView.right = n - 1;
  state.chartFollow = true;
  drawChart(state.chart);
});

function initChartView(n) {
  state.chartView = { right: n - 1, count: Math.max(1, Math.min(120, n)) };
  state.chartFollow = true;
  state.chartHover = null;
}

function clampView(view, n) {
  if (!n) return { right: 0, count: 1 };
  const count = Math.max(1, Math.min(Math.round(view.count), n));
  const right = Math.max(count - 1, Math.min(Math.round(view.right), n - 1));
  return { right, count };
}

async function loadChart(options = {}) {
  if (!state.chartSymbol) {
    await loadScanner();
    populateChartSymbols();
  }
  const symbol = $("#chartSymbol").value || state.chartSymbol;
  if (!symbol) return;
  const previous = state.chart;
  const sameSeries = previous
    && previous.symbol === symbol
    && previous.timeframe === state.chartTf.toUpperCase();
  state.chartSymbol = symbol;
  try {
    const data = await api(`/api/chart/${encodeURIComponent(symbol)}?timeframe=${state.chartTf}&limit=${state.chartLimit}`);
    const n = data.candles.length;
    if (!sameSeries || !state.chartView) {
      initChartView(n);
    } else {
      const oldN = previous.candles.length;
      if (options.preserveView && n > oldN) state.chartView.right += n - oldN;
      else if (state.chartFollow) state.chartView.right = n - 1;
      state.chartView = clampView(state.chartView, n);
    }
    state.chart = data;
    const o = data.overlays || {};
    const sim = state.overview?.simulated
      ? ` · SIM ${state.overview.sim_speed}×${state.overview.sim_paused ? " (paused)" : ""}`
      : "";
    $("#chartMeta").textContent = `${symbol} · ${data.timeframe}${sim} · bias ${o.bias || "—"} · ${data.candles.length} candles`;
    drawChart(data);
  } catch (err) {
    toast(`Chart failed: ${err.message}`, "err");
  }
}

async function maybeLoadOlder() {
  const view = state.chartView;
  if (state.chartLoadingOlder || !view || state.chartLimit >= 1000) return;
  if (view.right - view.count + 1 > 3) return;
  state.chartLoadingOlder = true;
  state.chartLimit = Math.min(1000, state.chartLimit + 320);
  try {
    await loadChart({ preserveView: true });
  } finally {
    state.chartLoadingOlder = false;
  }
}

function chartLayout(canvas) {
  const wrap = canvas.parentElement;
  const W = Math.max(200, wrap.clientWidth - 16);
  const H = Math.max(200, wrap.clientHeight - 16);
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(W * dpr);
  canvas.height = Math.floor(H * dpr);
  canvas.style.width = `${W}px`;
  canvas.style.height = `${H}px`;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, W, H, padL: 8, padR: 78, padT: 14, padB: 24 };
}

const chartStamp = (ts) => {
  const d = new Date(ts * 1000);
  return `${String(d.getUTCDate()).padStart(2, "0")}/${d.toLocaleString("en", { month: "short" })} ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
};

function drawChart(data) {
  const canvas = $("#chartCanvas");
  if (!canvas) return;
  const { ctx, W, H, padL, padR, padT, padB } = chartLayout(canvas);
  ctx.clearRect(0, 0, W, H);

  const candles = data.candles || [];
  if (!candles.length) {
    ctx.fillStyle = "#61748a";
    ctx.font = "13px Segoe UI";
    ctx.fillText("No candles yet — warming up the scanner.", 20, 30);
    return;
  }

  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const view = clampView(
    state.chartView || { right: candles.length - 1, count: candles.length },
    candles.length,
  );
  state.chartView = view;
  const first = view.right - view.count + 1;
  const last = view.right;
  const visible = candles.slice(first, last + 1);

  const o = data.overlays || {};
  const latestSignal = (data.signals || [])[data.signals.length - 1];
  const levels = [];
  if (o.active_ob) levels.push(o.active_ob.high, o.active_ob.low);
  if (latestSignal) levels.push(latestSignal.entry, latestSignal.stop, latestSignal.target);
  (o.swings || []).forEach((s) => levels.push(s.price));

  let lo = Math.min(...visible.map((c) => c.low), ...levels);
  let hi = Math.max(...visible.map((c) => c.high), ...levels);
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || lo === hi) {
    lo -= 1; hi += 1;
  }
  const pad = (hi - lo) * 0.06;
  lo -= pad; hi += pad;
  const step = plotW / view.count;
  const x = (i) => padL + (i - first + 0.5) * step;
  const y = (p) => padT + ((hi - p) / (hi - lo)) * plotH;
  const idxByTime = (t) => candles.findIndex((c) => c.time >= t);

  ctx.strokeStyle = "rgba(34,48,63,0.65)";
  ctx.fillStyle = "#61748a";
  ctx.font = "10px SFMono-Regular, Consolas, monospace";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const yy = padT + (plotH * i) / 4;
    ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(padL + plotW, yy); ctx.stroke();
    const value = hi - ((hi - lo) * i) / 4;
    ctx.fillText(price(value), padL + plotW + 8, yy + 3);
  }
  for (let i = 0; i <= 4; i++) {
    const idx = Math.min(last, first + Math.round(((view.count - 1) * i) / 4));
    const xx = x(idx);
    ctx.beginPath(); ctx.moveTo(xx, padT); ctx.lineTo(xx, padT + plotH); ctx.stroke();
    ctx.fillText(chartStamp(candles[idx].time), Math.min(xx - 18, padL + plotW - 62), H - 8);
  }

  // order blocks
  (o.order_blocks || []).forEach((ob) => {
    const idx = idxByTime(ob.formed_time);
    if (idx < 0 || idx > last) return;
    const x0 = Math.max(padL, x(idx));
    const x1 = padL + plotW;
    const yTop = y(Math.max(ob.high, ob.low));
    const yBot = y(Math.min(ob.high, ob.low));
    const active = ob.state === "TOUCHED" || ob.state === "REJECTION" || ob.state === "FRESH";
    ctx.fillStyle = active ? "rgba(74,163,255,0.13)" : "rgba(74,163,255,0.05)";
    ctx.fillRect(x0, yTop, x1 - x0, Math.max(2, yBot - yTop));
    ctx.strokeStyle = active ? "rgba(74,163,255,0.55)" : "rgba(74,163,255,0.18)";
    ctx.strokeRect(x0, yTop, x1 - x0, Math.max(2, yBot - yTop));
  });

  // candles
  const bodyW = Math.max(1, Math.min(12, step * 0.62));
  visible.forEach((c, j) => {
    const i = first + j;
    const up = c.close >= c.open;
    const color = up ? "#23c48b" : "#ef5b5b";
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(x(i), y(c.high));
    ctx.lineTo(x(i), y(c.low));
    ctx.stroke();
    const yo = y(c.open), yc = y(c.close);
    const top = Math.min(yo, yc);
    const hgt = Math.max(1, Math.abs(yc - yo));
    ctx.fillRect(x(i) - bodyW / 2, top, bodyW, hgt);
  });

  // confirmed 1H swings
  (o.swings || []).forEach((s) => {
    const idx = idxByTime(s.time);
    if (idx < first || idx > last) return;
    const cx = x(idx), cy = y(s.price);
    ctx.fillStyle = "#a78bfa";
    ctx.beginPath();
    if (s.kind === "high") {
      ctx.moveTo(cx, cy - 3); ctx.lineTo(cx - 4, cy - 10); ctx.lineTo(cx + 4, cy - 10);
    } else {
      ctx.moveTo(cx, cy + 3); ctx.lineTo(cx - 4, cy + 10); ctx.lineTo(cx + 4, cy + 10);
    }
    ctx.closePath();
    ctx.fill();
  });

  // latest signal levels
  if (latestSignal) {
    const drawLevel = (value, color, label, dash) => {
      if (value < lo || value > hi) return;
      ctx.strokeStyle = color;
      ctx.setLineDash(dash);
      ctx.beginPath(); ctx.moveTo(padL, y(value)); ctx.lineTo(padL + plotW, y(value)); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = color;
      ctx.font = "10px SFMono-Regular, Consolas, monospace";
      ctx.fillText(`${label} ${price(value)}`, padL + plotW + 6, y(value) + 3);
    };
    drawLevel(latestSignal.entry, "#4aa3ff", "ENTRY", [4, 3]);
    drawLevel(latestSignal.stop, "#ef5b5b", "SL", [5, 4]);
    drawLevel(latestSignal.target, "#23c48b", "TP", [5, 4]);
  }

  // last visible price
  const lastCandle = candles[last];
  ctx.fillStyle = "#e6edf5";
  ctx.font = "11px SFMono-Regular, Consolas, monospace";
  ctx.fillText(price(lastCandle.close), padL + plotW + 6, y(lastCandle.close) + 14);

  // crosshair inspection
  const hover = state.chartHover;
  if (hover && hover.x >= padL && hover.x <= padL + plotW
      && hover.y >= padT && hover.y <= padT + plotH) {
    const idx = first + Math.floor((hover.x - padL) / step);
    if (idx >= first && idx <= last) {
      const cx = x(idx);
      ctx.strokeStyle = "rgba(230,237,245,0.35)";
      ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(cx, padT); ctx.lineTo(cx, padT + plotH); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(padL, hover.y); ctx.lineTo(padL + plotW, hover.y); ctx.stroke();
      ctx.setLineDash([]);
      const c = candles[idx];
      const label = `${chartStamp(c.time)}  O ${price(c.open)} H ${price(c.high)} L ${price(c.low)} C ${price(c.close)}`;
      ctx.font = "10px SFMono-Regular, Consolas, monospace";
      const tw = ctx.measureText(label).width;
      const bx = Math.min(Math.max(padL, hover.x + 12), padL + plotW - tw - 12);
      ctx.fillStyle = "rgba(10,16,24,0.88)";
      ctx.fillRect(bx, padT + 4, tw + 12, 18);
      ctx.fillStyle = "#e6edf5";
      ctx.fillText(label, bx + 6, padT + 17);
    }
  }
}

let resizeTimer = null;
let chartDrawQueued = false;

function scheduleChartDraw() {
  if (chartDrawQueued) return;
  chartDrawQueued = true;
  requestAnimationFrame(() => {
    chartDrawQueued = false;
    if (state.chart && state.tab === "chart") drawChart(state.chart);
  });
}

window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(scheduleChartDraw, 120);
});

/* --- chart navigation: drag, wheel zoom, pinch zoom, crosshair --------- */
const chartCanvas = $("#chartCanvas");
const chartPointers = new Map();
let chartDrag = null;

function chartFraction(clientX) {
  const rect = chartCanvas.getBoundingClientRect();
  const plotW = Math.max(1, rect.width - 8 - 78);
  return Math.max(0, Math.min(1, (clientX - rect.left - 8) / plotW));
}

function zoomChart(fraction, newCount) {
  const view = state.chartView;
  const n = state.chart?.candles?.length || 0;
  if (!view || !n) return;
  const anchor = (view.right - view.count + 1) + fraction * view.count;
  const count = Math.max(20, Math.min(n, Math.round(newCount)));
  const firstIndex = anchor - fraction * count;
  state.chartView = clampView({ count, right: Math.round(firstIndex + count - 1) }, n);
  state.chartFollow = false;
  maybeLoadOlder();
  scheduleChartDraw();
}

chartCanvas.addEventListener("pointerdown", (e) => {
  try {
    chartCanvas.setPointerCapture(e.pointerId);
  } catch { /* synthetic or already-released pointer */ }
  chartPointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
  if (chartPointers.size === 1 && state.chartView) {
    chartDrag = { x: e.clientX, right: state.chartView.right };
  }
  if (chartPointers.size === 2) {
    chartDrag = null;
    const [a, b] = [...chartPointers.values()];
    state.chartPinch = {
      dist: Math.hypot(a.x - b.x, a.y - b.y) || 1,
      count: state.chartView?.count || 120,
      fraction: chartFraction((a.x + b.x) / 2),
    };
  }
});

chartCanvas.addEventListener("pointermove", (e) => {
  if (chartPointers.has(e.pointerId)) {
    chartPointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
  }
  const rect = chartCanvas.getBoundingClientRect();
  state.chartHover = { x: e.clientX - rect.left, y: e.clientY - rect.top };

  if (chartPointers.size === 2 && state.chartPinch) {
    const [a, b] = [...chartPointers.values()];
    const dist = Math.hypot(a.x - b.x, a.y - b.y) || 1;
    zoomChart(state.chartPinch.fraction, state.chartPinch.count * (state.chartPinch.dist / dist));
  } else if (chartDrag && chartPointers.size === 1 && state.chartView) {
    const plotW = Math.max(1, rect.width - 8 - 78);
    const step = plotW / state.chartView.count;
    const shift = Math.round((e.clientX - chartDrag.x) / step);
    const n = state.chart?.candles?.length || 0;
    state.chartView = clampView({ ...state.chartView, right: chartDrag.right - shift }, n);
    state.chartFollow = false;
    maybeLoadOlder();
    scheduleChartDraw();
  } else {
    scheduleChartDraw();
  }
});

function endChartPointer(e) {
  chartPointers.delete(e.pointerId);
  if (chartPointers.size < 2) state.chartPinch = null;
  if (chartPointers.size === 0) chartDrag = null;
}
chartCanvas.addEventListener("pointerup", endChartPointer);
chartCanvas.addEventListener("pointercancel", endChartPointer);
chartCanvas.addEventListener("pointerleave", (e) => {
  endChartPointer(e);
  state.chartHover = null;
  scheduleChartDraw();
});
chartCanvas.addEventListener("wheel", (e) => {
  if (!state.chartView) return;
  e.preventDefault();
  zoomChart(chartFraction(e.clientX), state.chartView.count * (e.deltaY > 0 ? 1.15 : 1 / 1.15));
}, { passive: false });

/* ------------------------------------------------------------------ */
/* positions                                                          */
/* ------------------------------------------------------------------ */
async function loadPositions() {
  const data = await api("/api/positions");
  state.positions = data.positions || [];
  $("#posBody").innerHTML = state.positions.length
    ? state.positions.map((p) => `
      <tr>
        <td class="mono">${esc(p.ticket)}</td>
        <td>${esc(p.symbol)}</td>
        <td>${chip(p.direction, p.direction === "BULL" ? "bull" : "bear")}</td>
        <td class="num mono">${num(p.volume, 2)}</td>
        <td class="num mono">${price(p.entry)}</td>
        <td class="num mono">${price(p.current_price)}</td>
        <td class="num mono" style="color:var(--red)">${price(p.sl)}</td>
        <td class="num mono" style="color:var(--green)">${price(p.tp)}</td>
        <td class="num mono" style="color:${p.profit >= 0 ? "var(--green)" : "var(--red)"}">${p.profit >= 0 ? "+" : ""}${money(p.profit)}</td>
        <td><button class="btn btn-sm btn-reject" data-action="close-position" data-ticket="${esc(p.ticket)}">Close</button></td>
      </tr>`).join("")
    : `<tr><td colspan="10" class="empty">No open positions.</td></tr>`;
}

async function closePosition(ticket) {
  try {
    const res = await api(`/api/positions/${ticket}/close`, { method: "POST", body: "{}" });
    toast(res.ok ? "Close submitted" : res.message, res.ok ? "ok" : "err");
  } catch (err) {
    toast(err.message, "err");
  }
  await Promise.allSettled([loadPositions(), loadOverview()]);
}

document.addEventListener("click", (e) => {
  const btn = e.target.closest('[data-action="close-position"]');
  if (!btn) return;
  if (!confirm("Close this position at market?")) return;
  closePosition(btn.dataset.ticket);
});

/* ------------------------------------------------------------------ */
/* settings                                                           */
/* ------------------------------------------------------------------ */
const FIELD_LABELS = {
  kill_switch: "Kill switch (block new executions)",
  risk_per_trade_pct: "Risk per trade (%)",
  max_aggregate_risk_pct: "Maximum aggregate open risk (%)",
  max_concurrent_trades: "Maximum concurrent trades",
  max_trades_per_symbol: "Maximum trades per instrument",
  atr_period: "ATR period",
  atr_sl_mult: "ATR stop-loss multiplier",
  atr_vol_filter_enabled: "ATR volatility filter (gate signals)",
  atr_sl_buffer_enabled: "ATR stop-loss buffer (else min safety buffer)",
  reject_min_penetration: "Minimum order-block penetration (0–1)",
  swing_k_m15: "15M swing confirmation (k bars)",
  min_rr: "Minimum reward-to-risk",
  max_spread_pct: "Maximum spread (% of price)",
  max_spread_points: "Maximum spread (points, 0 = off)",
  vol_low_threshold: "Low volatility threshold",
  vol_high_threshold: "Elevated volatility threshold",
  allowed_volatility: "Allowed volatility regimes",
  max_sl_atr: "Maximum SL distance (× ATR)",
  min_sl_atr: "Minimum SL distance (× ATR)",
  ob_max_age_bars: "Order block expiry (15M bars)",
  signal_ttl_minutes: "Signal approval TTL (minutes)",
  monitored_symbols: "Monitored instruments (blank = all discovered)",
  session_enabled: "Trading session filter",
  session_start_utc: "Session start (UTC hour)",
  session_end_utc: "Session end (UTC hour)",
  max_price_drift_atr: "Max approval price drift (× ATR)",
  disp_body_atr: "Displacement body (× ATR)",
  disp_leg_atr: "Displacement leg (× ATR)",
  max_confirm_bars: "Engulfing window (5M bars after rejection)",
  require_with_trend: "Require 1H trend alignment",
  sim_bar_seconds: "Simulated seconds per 1H (demo clock speed)",
  sim_pause_on_pending: "Freeze simulated clock while approval is pending",
};

async function loadSettings() {
  const data = await api("/api/settings");
  state.settings = data;
  $("#configHash").textContent = `config ${data.readonly.config_hash}`;
  const form = $("#settingsForm");
  form.innerHTML = Object.entries(data.values).map(([key, value]) => fieldHtml(key, value)).join("");
}

function fieldHtml(key, value) {
  const label = FIELD_LABELS[key] || key.replaceAll("_", " ");
  if (typeof value === "boolean") {
    return `<label class="field"><span>${esc(label)}</span>
      <span class="check"><input type="checkbox" data-key="${esc(key)}" data-type="bool" ${value ? "checked" : ""} />
      <small>${value ? "enabled" : "disabled"}</small></span></label>`;
  }
  if (Array.isArray(value)) {
    return `<label class="field"><span>${esc(label)}</span>
      <input class="input" data-key="${esc(key)}" data-type="array" value="${esc(value.join(", "))}" />
      <small>comma separated</small></label>`;
  }
  if (typeof value === "number") {
    return `<label class="field"><span>${esc(label)}</span>
      <input class="input" type="number" step="any" data-key="${esc(key)}" data-type="number" value="${esc(value)}" /></label>`;
  }
  return `<label class="field"><span>${esc(label)}</span>
    <input class="input" data-key="${esc(key)}" value="${esc(value)}" /></label>`;
}

$("#saveSettings").addEventListener("click", async () => {
  const values = {};
  $$("#settingsForm [data-key]").forEach((el) => {
    const key = el.dataset.key;
    if (el.dataset.type === "bool") values[key] = el.checked;
    else if (el.dataset.type === "number") values[key] = Number(el.value);
    else if (el.dataset.type === "array") values[key] = el.value.split(",").map((s) => s.trim()).filter(Boolean);
    else values[key] = el.value;
  });
  try {
    await api("/api/settings", { method: "POST", body: JSON.stringify(values) });
    toast("Settings saved — engine reloading", "ok");
    await Promise.allSettled([loadSettings(), loadOverview()]);
  } catch (err) {
    toast(`Settings rejected: ${err.message}`, "err");
  }
});
$("#resetSettings").addEventListener("click", () => loadSettings().catch((e) => toast(e.message, "err")));
$("#killBtn").addEventListener("click", async () => {
  const enable = !state.kill;
  if (enable && !confirm("Enable the kill switch? All new executions will be blocked immediately.")) return;
  try {
    await api("/api/kill-switch", { method: "POST", body: JSON.stringify({ enabled: enable }) });
    toast(enable ? "KILL SWITCH ENABLED" : "Kill switch disabled", enable ? "err" : "ok");
    await loadOverview();
  } catch (err) {
    toast(err.message, "err");
  }
});

/* ------------------------------------------------------------------ */
/* backtest                                                           */
/* ------------------------------------------------------------------ */
async function loadBacktests() {
  if (!state.backtest) return;
}

$("#btRun").addEventListener("click", async () => {
  const btn = $("#btRun");
  btn.disabled = true;
  $("#btStatus").textContent = "Running… (same engine as live)";
  try {
    const res = await api("/api/backtests", {
      method: "POST",
      body: JSON.stringify({
        bars: Number($("#btBars").value) || 1500,
        initial_balance: Number($("#btBalance").value) || 10000,
      }),
    });
    if (!res.ok) throw new Error(res.message || "backtest failed");
    state.backtest = res;
    $("#btStatus").textContent = `run ${res.id} complete`;
    renderBacktest(res);
  } catch (err) {
    $("#btStatus").textContent = "";
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
});

function renderBacktest(res) {
  const s = res.summary || {};
  const tiles = [
    ["Trades", s.trades], ["Win rate", pct(s.win_rate)], ["Profit factor", s.profit_factor == null ? "∞" : s.profit_factor],
    ["Net P/L", `$${money(s.net_profit)}`], ["Return", pct(s.return_pct)], ["Max DD", `${money(s.max_drawdown)} (${num(s.max_drawdown_pct)}%)`],
    ["Expectancy", `$${money(s.expectancy_money)}`], ["Expectancy R", num(s.expectancy_r, 3)], ["Avg R", num(s.avg_r_multiple, 3)],
    ["Final balance", `$${money(s.final_balance)}`],
  ];
  const funnel = s.funnel || {};
  const bySymbol = s.by_symbol || {};
  const symbolRows = Object.entries(bySymbol).map(([sym, b]) =>
    `<tr><td>${esc(sym)}</td><td class="num">${b.trades}</td><td class="num">${num(b.win_rate)}%</td><td class="num" style="color:${b.net >= 0 ? "var(--green)" : "var(--red)"}">${b.net >= 0 ? "+" : ""}${money(b.net)}</td></tr>`
  ).join("");
  const trades = (res.trades || []).slice(-40).reverse().map((t) =>
    `<tr><td>${esc(t.symbol)}</td><td>${chip(t.direction, t.direction === "BULL" ? "bull" : "bear")}</td>
     <td class="num">${price(t.entry)}</td><td class="num">${price(t.exit)}</td><td class="num">${num(t.volume, 2)}</td>
     <td class="num" style="color:${t.pnl >= 0 ? "var(--green)" : "var(--red)"}">${t.pnl >= 0 ? "+" : ""}${money(t.pnl)}</td>
     <td>${chip(t.reason)}</td><td class="num">${num(t.r_multiple, 2)}R</td></tr>`
  ).join("");

  $("#btResults").innerHTML = `
    <div class="card wide">
      <div class="card-head"><h2>Summary · ${esc(res.id)}</h2><span class="muted">${time(new Date().toISOString())}</span></div>
      <div class="summary-grid">${tiles.map(([k, v]) => `<div><label>${esc(k)}</label><strong>${esc(v ?? "—")}</strong></div>`).join("")}</div>
      <p class="muted">Funnel: ${Object.entries(funnel).map(([k, v]) => `${esc(k)}=${esc(v)}`).join(" · ") || "—"}</p>
      <p class="muted">${(s.notes || []).map(esc).join(" ")}</p>
    </div>
    <div class="card wide">
      <div class="card-head"><h2>Instrument performance</h2></div>
      <div class="table-wrap"><table class="data-table compact">
        <thead><tr><th>Instrument</th><th class="num">Trades</th><th class="num">Win rate</th><th class="num">Net</th></tr></thead>
        <tbody>${symbolRows || `<tr><td colspan="4" class="empty">No trades.</td></tr>`}</tbody>
      </table></div>
    </div>
    <div class="card wide">
      <div class="card-head"><h2>Recent trades</h2></div>
      <div class="table-wrap"><table class="data-table compact">
        <thead><tr><th>Instrument</th><th>Side</th><th class="num">Entry</th><th class="num">Exit</th><th class="num">Vol</th><th class="num">P/L</th><th>Exit</th><th class="num">R</th></tr></thead>
        <tbody>${trades || `<tr><td colspan="8" class="empty">No trades in this sample.</td></tr>`}</tbody>
      </table></div>
    </div>`;
}

/* ------------------------------------------------------------------ */
/* audit                                                              */
/* ------------------------------------------------------------------ */
async function loadAudit() {
  const data = await api("/api/audit?limit=200");
  const rows = data.audit || [];
  $("#logBody").innerHTML = rows.length
    ? rows.map((r) => `<tr>
        <td class="mono">${time(r.ts)}</td>
        <td>${chip(r.event)}</td>
        <td class="mono">${esc(r.signal_id ? r.signal_id.slice(0, 8) : "—")}</td>
        <td>${esc(r.actor || "system")}</td>
        <td class="mono" style="white-space:normal;max-width:520px;font-size:11px">${esc(r.detail ? JSON.stringify(r.detail) : "")}</td>
      </tr>`).join("")
    : `<tr><td colspan="5" class="empty">No activity yet.</td></tr>`;
}

/* ------------------------------------------------------------------ */
/* polling                                                            */
/* ------------------------------------------------------------------ */
async function refresh() {
  if (state.refreshing) return;
  state.refreshing = true;
  try {
    await loadOverview().catch((e) => toast(e.message, "err"));
    if (state.tab === "scanner" || state.tab === "chart") await loadScanner();
    if (state.tab === "signals") await loadSignals();
    if (state.tab === "positions") await loadPositions();
    if (state.tab === "logs") await loadAudit();
    if (state.tab === "chart" && state.chart) {
      try {
        await loadChart();
      } catch { /* keep last chart */ }
    }
  } finally {
    state.refreshing = false;
  }
}

$("#footerClock").textContent = `UTC ${new Date().toISOString().slice(11, 19)}`;
setInterval(() => {
  $("#footerClock").textContent = `UTC ${new Date().toISOString().slice(11, 19)}`;
}, 1000);

(async function init() {
  try {
    await loadOverview();
    await loadScanner();
    state.symbolsLoaded = true;
    state.chartSymbol = state.scannerRows[0]?.symbol || null;
    populateChartSymbols();
    await loadSignals();
    $("#signalFilter").value = "PROPOSED";
    await loadSignals();
    setInterval(refresh, 4000);
  } catch (err) {
    toast(`Startup error: ${err.message}`, "err");
  }
})();
