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
  timeframes: null,
  timeframeOptions: [],
  directionOptions: [],
  chart: null,
  chartSymbol: null,
  chartTf: "M15",
  chartTfManual: false,
  chartLimit: 320,
  chartView: null,
  chartFollow: true,
  chartHover: null,
  chartPinch: null,
  chartLoadingOlder: false,
  instruments: null,
  instrumentDraft: new Set(),
  analytics: null,
  analyticsSource: "live",
  analyticsSort: { key: "trades", dir: -1 },
  losses: null,
  lossSource: "live",
  backtestRuns: [],
  explorer: [],
  explorerSelected: null,
  explorerTrade: null,
  tradeChart: null,
  tradeView: null,
  tradeHover: null,
  symbolsLoaded: false,
  refreshing: false,
  backtest: null,
  kill: false,
  auto: false,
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
  INVALIDATED: "Invalidated",
  MITIGATED: "Mitigated",
  STALE: "Stale",
  FAILED: "Failed",
  CLOSED: "Closed",
  waiting_retracement: "Waiting retracement",
  waiting_confirmation: "Waiting confirmation",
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
/* timeframe configuration                                            */
/* ------------------------------------------------------------------ */
const TF_LABEL = { M5: "5M", M15: "15M", H1: "1H", H4: "4H" };
const DIR_LABEL = { BOTH: "BUY & SELL", BULL: "BUY only", BEAR: "SELL only" };

function chartTimeframes(tf) {
  const order = ["M5", "M15", "H1", "H4"];
  const wanted = new Set(["M5", tf.entry, tf.order_block, tf.trend].filter(Boolean));
  return order.filter((x) => wanted.has(x));
}

function renderChartTfButtons(tf) {
  const wrap = $("#chartTf");
  if (!wrap) return;
  wrap.innerHTML = chartTimeframes(tf)
    .map((x) => `<button class="seg-btn ${x === state.chartTf ? "active" : ""}" data-tf="${x}">${TF_LABEL[x] || x}</button>`)
    .join("");
}

function applyTimeframes(tf) {
  if (!tf || !tf.trend || !tf.order_block || !tf.entry) return;
  state.timeframes = tf;
  const arrow = tf.arrow || `${TF_LABEL[tf.trend]} → ${TF_LABEL[tf.order_block]} → ${TF_LABEL[tf.entry]}`;

  const badge = $("#tfBadge");
  if (badge) {
    badge.textContent = `CFG ${tf.config} · ${arrow}`;
    badge.title = `${tf.name || "Timeframe configuration"}: ${tf.label || arrow}`;
    badge.className = `badge ${tf.config === "A" ? "badge-muted" : "badge-warn"}`;
  }
  const head = $("#scanBiasHead");
  if (head) head.textContent = `${tf.trend} bias`;
  const legendOb = $("#legendOb");
  if (legendOb) legendOb.textContent = `${tf.order_block} order block`;
  const legendSwing = $("#legendSwing");
  if (legendSwing) legendSwing.textContent = `Confirmed ${tf.trend} swing`;

  const available = chartTimeframes(tf);
  if (!state.chartTfManual || !available.includes(state.chartTf)) {
    state.chartTf = tf.order_block;
  }
  renderChartTfButtons(tf);
}

function applyDirection(code) {
  if (!code) return;
  state.tradeDirection = code;
  const badge = $("#dirBadge");
  if (!badge) return;
  badge.textContent = `DIR ${code} · ${DIR_LABEL[code] || code}`;
  badge.title = code === "BOTH"
    ? "Both BUY and SELL proposals are generated"
    : code === "BULL"
      ? "Bullish only: BUY proposals only, SELL proposals are suppressed"
      : "Bearish only: SELL proposals only, BUY proposals are suppressed";
  badge.className = `badge ${code === "BOTH" ? "badge-muted" : "badge-warn"}`;
}

function applyAutoTrading(enabled) {
  state.auto = !!enabled;
  const btn = $("#autoBtn");
  if (!btn) return;
  btn.textContent = state.auto ? "AUTO TRADING: ON" : "AUTO TRADING: OFF";
  btn.className = `btn ${state.auto ? "btn-danger" : "btn-ghost"}`;
  btn.title = state.auto
    ? "Automatic execution is ON: qualifying signals execute immediately without Telegram approval"
    : "Manual approval mode: every new signal waits for Telegram approval";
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
  if (name === "instruments") loadInstruments();
  if (name === "analytics") loadAnalytics();
  if (name === "losses") loadLossAnalysis();
  if (name === "explorer") loadExplorer();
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
  applyAutoTrading(data.auto_trading);
  applyTimeframes(data.timeframes);
  applyDirection(data.trade_direction);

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
    ["Auto trading mode", data.auto_trading
      ? "ON — execute without approval" : "OFF — manual approval"],
    ["Kill switch", data.kill_switch ? "ON" : "off"], ["Instruments", data.instruments],
    ["Simulation", data.simulated
      ? `${data.sim_speed}× clock · ${data.sim_paused ? "paused for approval" : "running"}`
      : "real broker data"],
    ["Uptime", `${Math.floor(data.uptime_seconds / 60)}m`], ["Config hash", data.config_hash],
    ["Timeframes", data.timeframes ? `Option ${data.timeframes.config} · ${data.timeframes.arrow}` : "—"],
    ["Trade direction", DIR_LABEL[data.trade_direction] || data.trade_direction || "Both (BUY & SELL)"],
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
  const tf = p.timeframes || state.timeframes || {};
  const trendTf = tf.trend || "H1";
  const obTf = tf.order_block || "M15";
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
            ${esc(p.bias || "—")} ${esc(trendTf)} bias · ${esc(p.tp_source || "—")} target ·
            ${esc(obTf)} OB ${price(ob.low)} – ${price(ob.high)} · created ${time(row.created_at)}
            ${tf.config ? ` · config ${esc(tf.config)} (${esc(trendTf)}→${esc(obTf)})${p.trade_direction ? ` · dir ${esc(p.trade_direction)}` : ""}${p.breaker_blocks_enabled ? " · breaker ON" : ""}` : ""}
            ${p.execution_mode ? ` · ${p.execution_mode === "AUTO" ? "AUTO-EXEC" : "manual approval"}` : ""}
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
        Entry path: ${esc(conf.type || "rejection")}
        ${conf.rejection ? ` · rejection close ${price(conf.rejection.close)} at ${time(conf.rejection.time)}` : ""}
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
  applyTimeframes(data.timeframes);
  applyDirection(data.trade_direction);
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

  $("#scanSummary").textContent = `${rows.length} of ${state.scannerRows.length} instruments`
    + (state.timeframes ? ` · cfg ${state.timeframes.config} ${state.timeframes.arrow}` : "");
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
  state.chartTfManual = true;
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
    const cfg = state.timeframes ? ` · cfg ${state.timeframes.config}` : "";
    $("#chartMeta").textContent = `${symbol} · ${data.timeframe}${cfg}${sim} · bias ${o.bias || "—"} · ${data.candles.length} candles`;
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
    const active = ob.state === "TOUCHED" || ob.state === "FRESH";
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
  resizeTimer = setTimeout(() => {
    scheduleChartDraw();
    if (state.analytics && state.tab === "analytics") drawCurve($("#anCurve"), state.analytics.equity_curve || []);
    if (state.tradeChart?.available && state.tab === "explorer") drawTradeChart();
  }, 120);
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
  timeframe_config: "Timeframe configuration",
  trade_direction: "Trade direction",
  breaker_blocks_enabled: "Enable breaker block reversals",
  swing_k_m15: "M15 swing confirmation (k bars, OB TF in A)",
  swing_k_h1: "H1 swing confirmation (k bars)",
  swing_k_h4: "H4 swing confirmation (k bars, trend TF in B)",
  min_rr: "Minimum reward-to-risk",
  max_spread_pct: "Maximum spread (% of price)",
  max_spread_points: "Maximum spread (points, 0 = off)",
  vol_low_threshold: "Low volatility threshold",
  vol_high_threshold: "Elevated volatility threshold",
  allowed_volatility: "Allowed volatility regimes",
  max_sl_atr: "Maximum SL distance (× ATR)",
  min_sl_atr: "Minimum SL distance (× ATR)",
  signal_ttl_minutes: "Signal approval TTL (minutes)",
  monitored_symbols: "Monitored instruments (blank = all discovered)",
  session_enabled: "Trading session filter",
  session_start_utc: "Session start (UTC hour)",
  session_end_utc: "Session end (UTC hour)",
  max_price_drift_atr: "Max approval price drift (× ATR)",
  disp_body_atr: "Displacement body (× ATR)",
  disp_leg_atr: "Displacement leg (× ATR)",
  require_with_trend: "Require trend alignment",
  sim_bar_seconds: "Simulated seconds per 1H (demo clock speed)",
  sim_pause_on_pending: "Freeze simulated clock while approval is pending",
};

const HIDDEN_IN_RISK = new Set(["symbols_configured", "min_sample_trades"]);

async function loadSettings() {
  const data = await api("/api/settings");
  state.settings = data;
  state.timeframeOptions = data.timeframe_options || [];
  state.directionOptions = data.direction_options || [];
  if (data.readonly && data.readonly.timeframes) applyTimeframes(data.readonly.timeframes);
  applyDirection(data.values.trade_direction);
  $("#configHash").textContent = `config ${data.readonly.config_hash}`;
  const form = $("#settingsForm");
  form.innerHTML = Object.entries(data.values)
    .filter(([key]) => !HIDDEN_IN_RISK.has(key))
    .map(([key, value]) => fieldHtml(key, value))
    .join("");
}

function fieldHtml(key, value) {
  const label = FIELD_LABELS[key] || key.replaceAll("_", " ");
  if (key === "timeframe_config") {
    const options = state.timeframeOptions.length
      ? state.timeframeOptions
      : [{ config: "A", arrow: "1H → 15M → 5M", label: "" },
         { config: "B", arrow: "4H → 1H → 15M", label: "" }];
    const chosen = options.find((o) => o.config === value);
    return `<label class="field"><span>${esc(label)}</span>
      <select class="input" data-key="${esc(key)}" data-type="text">
        ${options.map((o) => `<option value="${esc(o.config)}" ${o.config === value ? "selected" : ""}>
          Option ${esc(o.config)} — ${esc(o.arrow)}</option>`).join("")}
      </select>
      <small>${esc(chosen ? `${chosen.name}: ${chosen.label}` : "")}</small></label>`;
  }
  if (key === "trade_direction") {
    const options = state.directionOptions.length
      ? state.directionOptions
      : [{ value: "BOTH", label: "Both (BUY & SELL)" },
         { value: "BULL", label: "Bullish Only (BUY)" },
         { value: "BEAR", label: "Bearish Only (SELL)" }];
    return `<label class="field"><span>${esc(label)}</span>
      <select class="input" data-key="${esc(key)}" data-type="text">
        ${options.map((o) => `<option value="${esc(o.value)}" ${o.value === value ? "selected" : ""}>${esc(o.label)}</option>`).join("")}
      </select>
      <small>New proposals only · open positions and approved trades are unaffected</small></label>`;
  }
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
$("#autoBtn").addEventListener("click", async () => {
  const enable = !state.auto;
  if (enable && !confirm(
    "Enable AUTO TRADING?\n\nQualifying trades will be executed automatically through MT5 WITHOUT manual approval.\n\n"
    + "Existing pending proposals will NOT be executed automatically.\n"
    + "The mode returns to OFF after a backend restart.")) return;
  try {
    const res = await api("/api/auto-trading", {
      method: "POST",
      body: JSON.stringify({
        enabled: enable,
        reason: enable ? "enabled from dashboard" : "disabled from dashboard",
      }),
    });
    applyAutoTrading(res.enabled);
    toast(enable
      ? "AUTO TRADING ENABLED — trades execute without approval"
      : "Auto trading disabled — manual approval required", enable ? "err" : "ok");
    await loadOverview();
  } catch (err) {
    toast(err.message, "err");
  }
});
$("#killBtn").addEventListener("click", async () => {  const enable = !state.kill;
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
  try {
    const data = await api("/api/backtests");
    state.backtestRuns = data.backtests || [];
    renderBacktestHistory();
  } catch (err) {
    toast(`Backtests failed: ${err.message}`, "err");
  }
}

function renderBacktestHistory() {
  const runs = state.backtestRuns || [];
  $("#btHistory").innerHTML = runs.length ? runs.map((r) => {
    const s = r.summary || {};
    const tf = (r.params || {}).timeframes || s.timeframes;
    const dir = (r.params || {}).trade_direction || s.trade_direction;
    const breaker = (r.params || {}).breaker_blocks_enabled ?? s.breaker_blocks_enabled;
    return `<article class="signal">
      <div class="signal-head">
        <div>
          <div class="signal-title">${esc(r.id)}
            <span class="muted" style="font-size:11px">${esc(String(r.created_at || "").slice(0, 16).replace("T", " "))}</span></div>
          <div class="signal-sub">${s.trades ?? 0} trades · PF ${num(s.profit_factor)} ·
            Net <span class="${pnlClass(s.net_profit)}">${signedMoney(s.net_profit)}</span> ·
            DD ${money(s.max_drawdown)} (${num(s.max_drawdown_pct)}%)</div>
          <div class="signal-sub">${tf
            ? `Config ${esc(tf.config)} · ${esc(tf.arrow)}`
            : "Legacy run — timeframe configuration not recorded"}
            · Direction ${esc(dir || "not recorded")}
            · Breaker ${breaker == null ? "not recorded" : breaker ? "ON" : "OFF"}</div>
        </div>
        <div class="signal-actions">
          <button class="btn btn-sm btn-ghost" data-action="load-backtest" data-id="${esc(r.id)}" type="button">Load</button>
          <a class="btn btn-sm btn-ghost" href="/api/backtests/${esc(r.id)}/export?format=json" download>JSON</a>
          <a class="btn btn-sm btn-ghost" href="/api/backtests/${esc(r.id)}/export?format=csv" download>CSV</a>
          <label class="check-inline"><input type="checkbox" data-compare="${esc(r.id)}" /> compare</label>
        </div>
      </div>
    </article>`;
  }).join("") : `<p class="empty">No saved backtests yet.</p>`;
}

document.addEventListener("click", async (e) => {
  const btn = e.target.closest('[data-action="load-backtest"]');
  if (!btn) return;
  try {
    const run = await api(`/api/backtests/${btn.dataset.id}`);
    state.backtest = run;
    renderBacktest(run);
  } catch (err) {
    toast(err.message, "err");
  }
});

$("#btCompare").addEventListener("click", async () => {
  const ids = $$("#btHistory [data-compare]:checked").map((el) => el.dataset.compare);
  if (ids.length < 2) {
    toast("Select at least two runs to compare", "err");
    return;
  }
  try {
    const data = await api(`/api/backtests/compare?ids=${encodeURIComponent(ids.join(","))}`);
    renderBacktestComparison(data);
  } catch (err) {
    toast(err.message, "err");
  }
});

function renderBacktestComparison(data) {
  const runs = data.runs || [];
  const metrics = data.metrics || {};
  const rows = Object.entries(metrics).map(([key, values]) => `<tr>
    <td>${esc(key.replaceAll("_", " "))}</td>
    ${values.map((v) => `<td class="num">${v.value == null ? "—" : esc(v.value)}</td>`).join("")}
  </tr>`).join("");
  $("#btResults").innerHTML = `
    <div class="card wide">
      <div class="card-head"><h2>Run comparison</h2><span class="muted">${runs.length} runs</span></div>
      <div class="table-wrap"><table class="data-table compact">
        <thead><tr><th>Metric</th>${runs.map((r) => `<th class="num">${esc(r.id)}</th>`).join("")}</tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
      <p class="muted">${runs.map((r) => `${esc(r.id)}: ${esc(String(r.created_at || "").slice(0, 16))}${r.trade_direction ? ` · ${esc(r.trade_direction)}` : ""}`).join(" · ")}</p>
    </div>`;
}

$("#btRun").addEventListener("click", async () => {
  const btn = $("#btRun");
  btn.disabled = true;
  $("#btStatus").textContent = "Running… (same engine as live)";
  try {
    const res = await api("/api/backtests", {
      method: "POST",
      body: JSON.stringify({
        bars: Number($("#btBars").value) || 6000,
        initial_balance: Number($("#btBalance").value) || 10000,
        commission_per_lot: Number($("#btCommission").value) || 0,
        slippage_points: Number($("#btSlippage").value) || 0,
        oos_ratio: Number($("#btOos").value) || 0,
        walk_forward_folds: Number($("#btWf").value) || 0,
      }),
    });
    if (!res.ok) throw new Error(res.message || "backtest failed");
    state.backtest = res;
    $("#btStatus").textContent = `run ${res.id} complete`;
    renderBacktest(res);
    await loadBacktests();
  } catch (err) {
    $("#btStatus").textContent = "";
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
});

function renderBacktest(res) {
  const s = res.summary || {};
  const tf = res.timeframes || s.timeframes;
  const dir = res.trade_direction || s.trade_direction;
  const breaker = res.breaker_blocks_enabled ?? s.breaker_blocks_enabled;
  const tiles = [
    ["Trades", s.trades], ["Win rate", pct(s.win_rate)], ["Profit factor", s.profit_factor == null ? "∞" : s.profit_factor],
    ["Net P/L", `$${money(s.net_profit)}`], ["Return", pct(s.return_pct)], ["Max DD", `${money(s.max_drawdown)} (${num(s.max_drawdown_pct)}%)`],
    ["Expectancy", `$${money(s.expectancy_money)}`], ["Expectancy R", num(s.expectancy_r, 3)], ["Avg R", num(s.avg_r_multiple, 3)],
    ["Final balance", `$${money(s.final_balance)}`], ["Max loss streak", s.max_consecutive_losses],
    ["Longest recovery", `${num(s.longest_recovery_hours, 1)}h`],
  ];
  const funnel = s.funnel || {};
  const trades = (res.trades || []).slice(-40).reverse().map((t) =>
    `<tr><td>${esc(t.symbol)}</td><td>${chip(t.direction, t.direction === "BULL" ? "bull" : "bear")}</td>
     <td class="num">${price(t.entry)}</td><td class="num">${price(t.exit)}</td><td class="num">${num(t.volume, 2)}</td>
     <td class="num ${pnlClass(t.pnl)}">${signedMoney(t.pnl)}</td>
     <td>${chip(t.reason)}</td><td class="num">${num(t.r_multiple, 2)}R</td>
     <td class="num">${num(t.penetration == null ? null : t.penetration * 100, 0)}%</td></tr>`
  ).join("");

  const segTiles = (x) => [
    ["Trades", x.trades], ["Win rate", pct(x.win_rate)],
    ["Profit factor", x.profit_factor == null ? "∞" : x.profit_factor],
    ["Net", signedMoney(x.net_profit)], ["Expectancy R", `${num(x.expectancy_r, 3)}R`],
    ["Max DD", `${money(x.max_drawdown)} (${num(x.max_drawdown_pct)}%)`],
  ].map(([k, v]) => `<div><label>${esc(k)}</label><strong>${esc(v ?? "—")}</strong></div>`).join("");

  const breakdown = (title, groups) => `<div class="subtle-head">${esc(title)}</div>
    <div class="table-wrap"><table class="data-table compact">
      <thead><tr><th>Group</th><th class="num">N</th><th class="num">Win</th><th class="num">PF</th>
        <th class="num">Net</th><th class="num">Avg R</th></tr></thead>
      <tbody>${Object.entries(groups || {}).map(([name, b]) => `<tr>
        <td>${esc(name)}</td><td class="num">${b.trades}</td><td class="num">${num(b.win_rate)}%</td>
        <td class="num">${b.profit_factor == null ? "∞" : num(b.profit_factor)}</td>
        <td class="num ${pnlClass(b.net)}">${signedMoney(b.net)}</td><td class="num">${num(b.avg_r, 3)}R</td>
      </tr>`).join("") || `<tr><td colspan="6" class="empty">No trades.</td></tr>`}</tbody>
    </table></div>`;

  const oos = s.out_of_sample;
  const oosCard = oos && oos.ok ? `<div class="card wide">
    <div class="card-head"><h2>Out-of-sample</h2>
      <span class="muted">split ${time(oos.split_time)} · ${Math.round((oos.ratio || 0) * 100)}% test</span></div>
    <div class="subtle-head">In-sample</div><div class="summary-grid">${segTiles(oos.in_sample)}</div>
    <div class="subtle-head">Out-of-sample (warmed on prior data)</div>
    <div class="summary-grid">${segTiles(oos.out_of_sample)}</div>
  </div>` : "";

  const wf = s.walk_forward;
  const wfCard = wf && wf.ok ? `<div class="card wide">
    <div class="card-head"><h2>Walk-forward</h2>
      <span class="muted">${wf.folds.length} sequential out-of-sample folds · no optimization</span></div>
    <div class="table-wrap"><table class="data-table compact">
      <thead><tr><th>Fold</th><th>Start</th><th class="num">Trades</th><th class="num">Win</th>
        <th class="num">PF</th><th class="num">Net</th><th class="num">Max DD</th></tr></thead>
      <tbody>${wf.folds.map((f) => {
        const x = f.summary || {};
        return `<tr><td>${f.fold}</td><td class="mono">${time(f.start)}</td>
          <td class="num">${x.trades}</td><td class="num">${num(x.win_rate)}%</td>
          <td class="num">${x.profit_factor == null ? "∞" : num(x.profit_factor)}</td>
          <td class="num ${pnlClass(x.net_profit)}">${signedMoney(x.net_profit)}</td>
          <td class="num">${money(x.max_drawdown)}</td></tr>`;
      }).join("")}</tbody>
    </table></div>
    <div class="subtle-head">Aggregate of all folds</div>
    <div class="summary-grid">${segTiles(wf.aggregate)}</div>
  </div>` : "";

  const la = s.loss_analysis;
  const lossCard = la && la.categories?.length ? `<div class="card wide">
    <div class="card-head"><h2>Loss classification</h2>
      <span class="muted">${la.total_losses} losing trades · factors may overlap</span></div>
    <div class="table-wrap"><table class="data-table compact">
      <thead><tr><th>Category</th><th class="num">Confirmed</th><th class="num">Possible</th>
        <th class="num">% of losses</th><th class="num">Net loss</th><th class="num">Avg R</th></tr></thead>
      <tbody>${la.categories.map((c) => `<tr>
        <td>${esc(c.label)}</td><td class="num">${c.confirmed}</td><td class="num">${c.possible}</td>
        <td class="num">${pctCell(c.pct_of_losses)}</td>
        <td class="num mono-neg">${signedMoney(c.net_loss)}</td><td class="num">${num(c.avg_r, 3)}R</td>
      </tr>`).join("")}</tbody>
    </table></div>
  </div>` : "";

  $("#btResults").innerHTML = `
    <div class="card wide">
      <div class="card-head"><h2>Summary · ${esc(res.id)}</h2>
        <div class="signal-actions">
          <a class="btn btn-sm btn-ghost" href="/api/backtests/${esc(res.id)}/export?format=json" download>JSON</a>
          <a class="btn btn-sm btn-ghost" href="/api/backtests/${esc(res.id)}/export?format=csv" download>CSV</a>
        </div></div>
      <div class="summary-grid">${tiles.map(([k, v]) => `<div><label>${esc(k)}</label><strong>${esc(v ?? "—")}</strong></div>`).join("")}</div>
      <p class="muted">${tf
        ? `Configuration ${esc(tf.config)} · ${esc(tf.name || "")} · ${esc(tf.arrow)}`
        : "Legacy run — timeframe configuration not recorded"}
        · Direction ${esc(dir || "not recorded")}
        · Breaker ${breaker == null ? "not recorded" : breaker ? "ON" : "OFF"}</p>
      <p class="muted">Funnel: ${Object.entries(funnel).map(([k, v]) => `${esc(k)}=${esc(v)}`).join(" · ") || "—"}</p>
      <p class="muted">Engine ${esc(s.engine_version || "2.0")} · costs: commission ${esc(s.costs?.commission_per_lot ?? 0)}/lot,
        slippage ${esc(s.costs?.slippage_points ?? 0)} points</p>
      <p class="muted">${(s.notes || []).map(esc).join(" ")}</p>
    </div>
    <div class="card wide">
      <div class="card-head"><h2>Breakdowns</h2></div>
      ${breakdown("By instrument", s.by_symbol)}
      ${breakdown("By direction", s.by_direction)}
      ${breakdown("By volatility regime", s.by_regime)}
    </div>
    ${oosCard}
    ${wfCard}
    ${lossCard}
    <div class="card wide">
      <div class="card-head"><h2>Recent trades</h2></div>
      <div class="table-wrap"><table class="data-table compact">
        <thead><tr><th>Instrument</th><th>Side</th><th class="num">Entry</th><th class="num">Exit</th>
          <th class="num">Vol</th><th class="num">P/L</th><th>Exit</th><th class="num">R</th>
          <th class="num">Penetration</th></tr></thead>
        <tbody>${trades || `<tr><td colspan="9" class="empty">No trades in this sample.</td></tr>`}</tbody>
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
/* Version 2: shared helpers                                          */
/* ------------------------------------------------------------------ */
const signedMoney = (v) => (v == null ? "—" : `${v >= 0 ? "+" : ""}$${Number(v).toFixed(2)}`);
const pctCell = (v) => (v == null ? "—" : `${Number(v).toFixed(1)}%`);
const recClass = (label) => String(label || "").toLowerCase().replaceAll(" ", "-");
const isoEpoch = (v) => {
  if (!v) return null;
  const t = Date.parse(v);
  return Number.isNaN(t) ? null : Math.floor(t / 1000);
};
const detailItem = (label, value) =>
  `<div><label>${esc(label)}</label><strong>${esc(value ?? "—")}</strong></div>`;
const pnlClass = (v) => (v == null ? "" : v > 0 ? "mono-pos" : v < 0 ? "mono-neg" : "");

/* ------------------------------------------------------------------ */
/* Version 2: instrument selection                                    */
/* ------------------------------------------------------------------ */
async function loadInstruments() {
  try {
    const data = await api("/api/instruments");
    state.instruments = data;
    state.instrumentDraft = new Set(data.instruments.filter((r) => r.selected).map((r) => r.symbol));
    renderInstruments();
  } catch (err) {
    toast(`Instruments failed: ${err.message}`, "err");
  }
}

function renderInstruments() {
  const data = state.instruments;
  if (!data) return;
  $("#instMeta").textContent =
    `${data.discovered_count} discovered · ${data.configured ? "saved selection" : "automatic (all discovered)"} · recommendation sample ≥ ${data.min_sample}`;
  $("#instCount").textContent = `${state.instrumentDraft.size} selected`;
  $("#instBody").innerHTML = data.instruments.map((row) => {
    const s = row.stats || {};
    const checked = state.instrumentDraft.has(row.symbol);
    const first = (row.reasons || [])[0] || "";
    return `<tr>
      <td><input type="checkbox" data-inst="${esc(row.symbol)}" ${checked ? "checked" : ""} ${!row.discovered && !checked ? "disabled" : ""} /></td>
      <td>${esc(row.name)}<div class="reason-list">${esc(first)}</div></td>
      <td class="mono">${esc(row.mt5_symbol)}</td>
      <td>${esc(row.category)}</td>
      <td>${row.available ? chip("available", "taken") : chip(row.discovered ? "offline" : "unavailable", "expired")}</td>
      <td class="num">${num(s.trades, 0)}</td>
      <td class="num">${pctCell(s.win_rate)}</td>
      <td class="num">${num(s.profit_factor)}</td>
      <td class="num ${pnlClass(s.net)}">${signedMoney(s.net)}</td>
      <td class="num">${num(s.expectancy_r, 3)}R</td>
      <td class="num">${pctCell(s.max_drawdown_pct)}</td>
      <td title="${esc((row.reasons || []).join(" "))}"><span class="rec ${recClass(row.recommendation)}">${esc(row.recommendation)}</span>
        <div class="reason-list">BT ${row.backtest?.trades || 0} · PF ${num(row.backtest?.profit_factor)} · ${signedMoney(row.backtest?.net)}</div></td>
    </tr>`;
  }).join("");
  $("#instNotes").textContent =
    "Recommendations are advisory only and never change your selection. Historical performance is not a guarantee of future profitability.";
}

document.addEventListener("change", (e) => {
  const box = e.target.closest("input[data-inst]");
  if (!box) return;
  if (box.checked) state.instrumentDraft.add(box.dataset.inst);
  else state.instrumentDraft.delete(box.dataset.inst);
  $("#instCount").textContent = `${state.instrumentDraft.size} selected`;
});

$("#instAll").addEventListener("click", () => {
  if (!state.instruments) return;
  // Includes persisted instruments that are temporarily unavailable.
  state.instruments.instruments.forEach((r) => state.instrumentDraft.add(r.symbol));
  renderInstruments();
});
$("#instNone").addEventListener("click", () => {
  state.instrumentDraft.clear();
  renderInstruments();
});
$("#instSave").addEventListener("click", async () => {
  try {
    const data = await api("/api/instruments/selection", {
      method: "POST",
      body: JSON.stringify({ symbols: [...state.instrumentDraft], configured: true }),
    });
    state.instruments = data;
    state.instrumentDraft = new Set(data.instruments.filter((r) => r.selected).map((r) => r.symbol));
    renderInstruments();
    toast("Instrument selection saved", "ok");
  } catch (err) {
    toast(`Selection rejected: ${err.message}`, "err");
  }
});
$("#instReload").addEventListener("click", loadInstruments);

/* ------------------------------------------------------------------ */
/* Version 2: analytics                                               */
/* ------------------------------------------------------------------ */
const AN_COLUMNS = [
  ["symbol", "Instrument", false], ["trades", "Trades", true],
  ["win_rate", "Win rate", true], ["profit_factor", "PF", true],
  ["net", "Net", true], ["expectancy_r", "Expectancy R", true],
  ["avg_r", "Avg R", true], ["max_drawdown_pct", "Max DD %", true],
  ["avg_duration_hours", "Avg hold", true],
];
const QUALITY_LABELS = {
  by_penetration: "Rejection penetration",
  by_engulf_body: "Engulfing body",
  by_ob_age: "Order-block age (15M bars)",
  by_entry_distance: "Entry distance from OB",
  by_sl_distance: "Stop-loss distance",
  by_atr: "ATR magnitude",
};

async function loadBacktestRunOptions() {
  const data = await api("/api/backtests");
  state.backtestRuns = data.backtests || [];
  const options = state.backtestRuns.map((r) =>
    `<option value="${esc(r.id)}">${esc(r.id)} · ${esc(String(r.created_at || "").slice(0, 16).replace("T", " "))}</option>`).join("");
  ["#anRun", "#lossRun"].forEach((sel) => {
    const el = $(sel);
    if (!el) return;
    const current = el.value;
    el.innerHTML = `<option value="">Latest run</option>${options}`;
    el.value = current;
  });
}

async function loadAnalytics() {
  try {
    if (!state.backtestRuns.length) await loadBacktestRunOptions().catch(() => {});
    const runId = $("#anRun").value;
    const query = new URLSearchParams({ source: state.analyticsSource });
    if (state.analyticsSource === "backtest" && runId) query.set("run_id", runId);
    const data = await api(`/api/analytics?${query}`);
    state.analytics = data;
    $("#anMinSample").value = data.min_sample;
    $("#anMeta").textContent = data.source === "backtest"
      ? `Backtest ${data.run?.id || "latest"} · ${data.overall.trades} trades`
      : `Live/demo closed trades · ${data.overall.trades} trades`;
    renderAnalytics();
  } catch (err) {
    toast(`Analytics failed: ${err.message}`, "err");
  }
}

function renderAnalytics() {
  const data = state.analytics;
  if (!data) return;
  const o = data.overall || {};
  const tiles = [
    ["Net P/L", signedMoney(o.net), `${o.trades} closed trades`],
    ["Win rate", pctCell(o.win_rate), `${o.wins}W / ${o.losses}L`],
    ["Profit factor", num(o.profit_factor), "gross profit / gross loss"],
    ["Expectancy", `${num(o.expectancy_r, 3)}R`, signedMoney(o.expectancy_money)],
    ["Avg R", num(o.avg_r, 3), `${o.max_consecutive_losses} max consecutive losses`],
    ["Max drawdown", signedMoney(-Math.abs(o.max_drawdown || 0)), pctCell(o.max_drawdown_pct)],
    ["Longest recovery", `${num(o.longest_recovery_hours, 1)}h`, "peak to new peak"],
    ["Avg holding", `${num(o.avg_duration_hours, 1)}h`, "open to close"],
  ];
  $("#anCards").innerHTML = tiles.map(([label, value, sub]) =>
    `<article class="card"><label>${esc(label)}</label><strong>${esc(value)}</strong><small>${esc(sub)}</small></article>`).join("");
  renderInstrumentTable();
  miniStatsTable("#anDir", data.by_direction || {});
  miniStatsTable("#anRegime", data.by_regime || {});
  renderQuality(data.setup_quality || {});
  miniStatsTable("#anHour", data.time?.by_hour || {});
  const weekday = { ...(data.time?.by_weekday || {}) };
  Object.entries(data.time?.by_session || {}).forEach(([k, v]) => { weekday[`session:${k}`] = v; });
  miniStatsTable("#anWeekday", weekday);
  renderDaily(data.daily_weekly || {});
  drawCurve($("#anCurve"), data.equity_curve || []);
}

function renderInstrumentTable() {
  const data = state.analytics;
  if (!data) return;
  const { key, dir } = state.analyticsSort;
  const rows = Object.entries(data.by_instrument || {}).map(([symbol, s]) => ({ symbol, ...s }));
  rows.sort((a, b) => {
    const av = a[key], bv = b[key];
    if (av == null && bv == null) return 0;
    if (av == null) return 1;
    if (bv == null) return -1;
    return (av > bv ? 1 : av < bv ? -1 : 0) * dir;
  });
  $("#anInstHead").innerHTML = `<tr>${AN_COLUMNS.map(([col, label, isNum]) =>
    `<th class="${isNum ? "num" : ""}" data-sort="${col}" style="cursor:pointer">${esc(label)}${key === col ? (dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr>`;
  $("#anInstBody").innerHTML = rows.length ? rows.map((r) => `<tr>
    <td>${esc(r.symbol)}</td><td class="num">${r.trades}</td>
    <td class="num">${pctCell(r.win_rate)}</td><td class="num">${num(r.profit_factor)}</td>
    <td class="num ${pnlClass(r.net)}">${signedMoney(r.net)}</td>
    <td class="num">${num(r.expectancy_r, 3)}R</td><td class="num">${num(r.avg_r, 3)}R</td>
    <td class="num">${pctCell(r.max_drawdown_pct)}</td><td class="num">${num(r.avg_duration_hours, 1)}h</td>
  </tr>`).join("") : `<tr><td colspan="9" class="empty">No completed trades yet.</td></tr>`;
}

document.addEventListener("click", (e) => {
  const th = e.target.closest("#anInstHead th[data-sort]");
  if (!th) return;
  const key = th.dataset.sort;
  state.analyticsSort = {
    key, dir: state.analyticsSort.key === key ? -state.analyticsSort.dir : -1,
  };
  renderInstrumentTable();
});

function miniStatsTable(target, groups) {
  const el = $(target);
  if (!el) return;
  const entries = Object.entries(groups);
  el.innerHTML = `<tr><th>Group</th><th class="num">N</th><th class="num">Win</th><th class="num">PF</th>
      <th class="num">Exp R</th><th class="num">Net</th><th class="num">DD</th>${target === "#anHour" || target === "#anWeekday" ? "<th>Sample</th>" : ""}</tr>` +
    (entries.length ? entries.map(([name, s]) => `<tr>
      <td>${esc(name)}</td><td class="num">${s.trades}</td><td class="num">${pctCell(s.win_rate)}</td>
      <td class="num">${num(s.profit_factor)}</td><td class="num">${num(s.expectancy_r, 3)}R</td>
      <td class="num ${pnlClass(s.net)}">${signedMoney(s.net)}</td><td class="num">${pctCell(s.max_drawdown_pct)}</td>
      ${target === "#anHour" || target === "#anWeekday" ? `<td>${s.reliable ? chip("ok", "taken") : chip("low sample", "expired")}</td>` : ""}
    </tr>`).join("") : `<tr><td colspan="8" class="empty">No data.</td></tr>`);
}

function renderQuality(quality) {
  const el = $("#anQuality");
  if (!el) return;
  const keys = Object.keys(quality).filter((k) => k !== "note");
  el.innerHTML = keys.map((key) => {
    const groups = quality[key] || {};
    const rows = Object.entries(groups).map(([bucket, s]) => `<tr>
      <td>${esc(bucket)}</td><td class="num">${s.trades}</td><td class="num">${pctCell(s.win_rate)}</td>
      <td class="num">${num(s.expectancy_r, 3)}R</td><td class="num ${pnlClass(s.net)}">${signedMoney(s.net)}</td>
      <td>${s.reliable ? chip("ok", "taken") : chip("low sample", "expired")}</td></tr>`).join("");
    return `<div class="subtle-head">${esc(QUALITY_LABELS[key] || key.replaceAll("_", " "))}</div>
      <div class="table-wrap"><table class="data-table compact"><tbody>
      <tr><th>Bucket</th><th class="num">N</th><th class="num">Win</th><th class="num">Exp R</th><th class="num">Net</th><th>Sample</th></tr>
      ${rows || `<tr><td colspan="6" class="empty">No data.</td></tr>`}</tbody></table></div>`;
  }).join("") || `<p class="empty">No setup-quality data yet.</p>`;
}

function renderDaily(dailyWeekly) {
  const el = $("#anDaily");
  if (!el) return;
  const section = (title, groups) => {
    const rows = Object.entries(groups || {}).slice(-20).reverse().map(([name, s]) => `<tr>
      <td>${esc(name)}</td><td class="num">${s.trades}</td><td class="num">${pctCell(s.win_rate)}</td>
      <td class="num ${pnlClass(s.net)}">${signedMoney(s.net)}</td><td class="num">${num(s.expectancy_r, 3)}R</td></tr>`).join("");
    return `<tr><td colspan="5" class="subtle-head">${esc(title)}</td></tr>` +
      `<tr><th>Period</th><th class="num">N</th><th class="num">Win</th><th class="num">Net</th><th class="num">Exp R</th></tr>` +
      (rows || `<tr><td colspan="5" class="empty">No data.</td></tr>`);
  };
  el.innerHTML = section("Daily", dailyWeekly.daily) + section("Weekly", dailyWeekly.weekly);
}

function drawCurve(canvas, curve) {
  if (!canvas || !curve.length) return;
  const wrap = canvas.parentElement;
  const W = Math.max(220, wrap.clientWidth - 36);
  const H = 240;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(W * dpr);
  canvas.height = Math.floor(H * dpr);
  canvas.style.width = `${W}px`;
  canvas.style.height = `${H}px`;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  const padL = 8, padR = 70, padT = 12, padB = 18;
  const values = curve.map((p) => p.equity);
  let lo = Math.min(...values), hi = Math.max(...values);
  if (lo === hi) { lo -= 1; hi += 1; }
  const padding = (hi - lo) * 0.08;
  lo -= padding; hi += padding;
  const x = (i) => padL + (i * (W - padL - padR)) / Math.max(1, curve.length - 1);
  const y = (v) => padT + ((hi - v) / (hi - lo)) * (H - padT - padB);
  ctx.strokeStyle = "rgba(34,48,63,0.65)";
  ctx.fillStyle = "#61748a";
  ctx.font = "10px SFMono-Regular, Consolas, monospace";
  for (let i = 0; i <= 4; i++) {
    const yy = padT + ((H - padT - padB) * i) / 4;
    ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(W - padR, yy); ctx.stroke();
    ctx.fillText(price(hi - ((hi - lo) * i) / 4), W - padR + 8, yy + 3);
  }
  const gradient = ctx.createLinearGradient(0, padT, 0, H - padB);
  gradient.addColorStop(0, "rgba(35,196,139,0.28)");
  gradient.addColorStop(1, "rgba(35,196,139,0.01)");
  ctx.beginPath();
  curve.forEach((p, i) => (i ? ctx.lineTo(x(i), y(p.equity)) : ctx.moveTo(x(i), y(p.equity))));
  ctx.lineTo(x(curve.length - 1), H - padB);
  ctx.lineTo(x(0), H - padB);
  ctx.closePath();
  ctx.fillStyle = gradient;
  ctx.fill();
  ctx.beginPath();
  curve.forEach((p, i) => (i ? ctx.lineTo(x(i), y(p.equity)) : ctx.moveTo(x(i), y(p.equity))));
  ctx.strokeStyle = "#23c48b";
  ctx.lineWidth = 1.6;
  ctx.stroke();
  const maxDD = Math.max(1, ...curve.map((p) => Math.abs(p.drawdown || 0)));
  curve.forEach((p, i) => {
    const h = (Math.abs(p.drawdown || 0) / maxDD) * 42;
    if (h > 0) {
      ctx.fillStyle = "rgba(239,91,91,0.20)";
      ctx.fillRect(x(i), H - padB - h, Math.max(1, (W - padL - padR) / curve.length), h);
    }
  });
  ctx.fillStyle = "#e6edf5";
  ctx.font = "11px SFMono-Regular, Consolas, monospace";
  ctx.fillText(price(values[values.length - 1]), W - padR + 8, y(values[values.length - 1]) + 14);
}

$("#anSource").addEventListener("click", (e) => {
  const btn = e.target.closest(".seg-btn");
  if (!btn) return;
  $$("#anSource .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
  state.analyticsSource = btn.dataset.source;
  loadAnalytics();
});
$("#anRun").addEventListener("change", loadAnalytics);
$("#anRefresh").addEventListener("click", loadAnalytics);
$("#anMinSample").addEventListener("change", async () => {
  try {
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ min_sample_trades: Number($("#anMinSample").value) }),
    });
    toast("Minimum sample saved", "ok");
    await loadAnalytics();
  } catch (err) {
    toast(err.message, "err");
  }
});

/* ------------------------------------------------------------------ */
/* Version 2: loss analysis                                           */
/* ------------------------------------------------------------------ */
async function loadLossAnalysis() {
  try {
    if (!state.backtestRuns.length) await loadBacktestRunOptions().catch(() => {});
    const runId = $("#lossRun").value;
    const query = new URLSearchParams({ source: state.lossSource });
    if (state.lossSource === "backtest" && runId) query.set("run_id", runId);
    const data = await api(`/api/analysis/losses?${query}`);
    state.losses = data;
    $("#lossMeta").textContent = `${data.total_losses} losing trade(s) · ${data.source}`;
    renderLossAnalysis();
  } catch (err) {
    toast(`Loss analysis failed: ${err.message}`, "err");
  }
}

function renderLossAnalysis() {
  const data = state.losses;
  if (!data) return;
  const categories = data.categories || [];
  const top = categories.find((c) => c.category !== "unclassified") || categories[0];
  const unclassified = categories.find((c) => c.category === "unclassified");
  $("#lossCards").innerHTML = [
    ["Losing trades", data.total_losses, "closed with P/L ≤ 0"],
    ["Factors identified", categories.filter((c) => c.category !== "unclassified").length, "may overlap"],
    ["Unclassified", unclassified?.count || 0, "no recorded evidence"],
    ["Largest factor", top ? top.label : "—", top ? `${top.count} trade(s)` : ""],
  ].map(([label, value, sub]) =>
    `<article class="card"><label>${esc(label)}</label><strong>${esc(value)}</strong><small>${esc(sub)}</small></article>`).join("");

  $("#lossCats").innerHTML = categories.length ? categories.map((c) => `<tr>
    <td>${esc(c.label)}</td><td class="num">${c.confirmed}</td><td class="num">${c.possible}</td>
    <td class="num">${pctCell(c.pct_of_losses)}</td>
    <td class="num mono-neg">${signedMoney(c.net_loss)}</td><td class="num">${num(c.avg_r, 3)}R</td>
    <td>${Object.entries(c.by_instrument || {}).map(([k, v]) => `${esc(k)} (${v.count})`).join(", ") || "—"}</td>
    <td>${Object.entries(c.by_direction || {}).map(([k, v]) => `${esc(k)} (${v.count})`).join(", ") || "—"}</td>
  </tr>`).join("") : `<tr><td colspan="8" class="empty">No losing trades recorded.</td></tr>`;

  $("#lossTrades").innerHTML = (data.trades || []).length ? data.trades.map((t) => `<article class="signal">
    <div class="signal-head">
      <div>
        <div class="signal-title">${esc(t.symbol)} ${chip(t.direction, t.direction === "BULL" ? "bull" : "bear")}</div>
        <div class="signal-sub">${t.id ? `ID ${esc(String(t.id).slice(0, 8))} · ` : ""}exit ${esc(t.exit_reason || "—")} ·
          P/L <span class="${pnlClass(t.pnl)}">${signedMoney(t.pnl)}</span> · ${num(t.r_multiple, 2)}R</div>
      </div>
      ${t.id ? `<button class="btn btn-sm btn-ghost" data-action="inspect-trade" data-id="${esc(t.id)}">Inspect</button>` : ""}
    </div>
    <div style="margin-top:8px">${(t.classifications || []).map((c) =>
      `<span class="tag ${c.confidence}">${esc(c.label)} · ${esc(c.confidence)}</span>`).join("")}</div>
    <ul class="reason-list">${(t.classifications || []).map((c) => `<li>${esc(c.explanation)}</li>`).join("")}</ul>
  </article>`).join("") : `<p class="empty">No losing trades.</p>`;
}

$("#lossSource").addEventListener("click", (e) => {
  const btn = e.target.closest(".seg-btn");
  if (!btn) return;
  $$("#lossSource .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
  state.lossSource = btn.dataset.source;
  loadLossAnalysis();
});
$("#lossRun").addEventListener("change", loadLossAnalysis);
$("#lossRefresh").addEventListener("click", loadLossAnalysis);

/* ------------------------------------------------------------------ */
/* Version 2: trade explorer                                          */
/* ------------------------------------------------------------------ */
async function loadExplorer() {
  try {
    const status = $("#exFilter").value;
    const query = new URLSearchParams({ limit: "500" });
    if (status) query.set("status", status);
    const data = await api(`/api/signals?${query}`);
    state.explorer = data.signals || [];
    renderExplorerList();
  } catch (err) {
    toast(`Trade explorer failed: ${err.message}`, "err");
  }
}

function renderExplorerList() {
  const search = ($("#exSearch").value || "").toLowerCase();
  const rows = state.explorer.filter((r) =>
    !search || r.symbol.toLowerCase().includes(search) || r.id.toLowerCase().includes(search));
  $("#exCount").textContent = `${rows.length} trade(s)`;
  $("#exList").innerHTML = rows.length ? rows.map((r) => {
    const rMultiple = r.risk_money ? (r.pnl || 0) / r.risk_money : null;
    const active = state.explorerSelected === r.id;
    return `<tr class="clickable" data-action="select-trade" data-id="${esc(r.id)}"
      ${active ? 'style="background:rgba(74,163,255,0.08)"' : ""}>
      <td class="mono">${time(r.created_at)}</td>
      <td>${esc(r.symbol)}
        <div class="signal-sub">${chip(r.direction, r.direction === "BULL" ? "bull" : "bear")} ${chip(r.status)}</div></td>
      <td class="num ${pnlClass(r.pnl)}">${r.pnl == null ? "—" : signedMoney(r.pnl)}
        <div class="signal-sub">${rMultiple == null ? "" : `${num(rMultiple, 2)}R`}</div></td>
    </tr>`;
  }).join("") : `<tr><td class="empty">No trades match.</td></tr>`;
}

async function selectTrade(id) {
  state.explorerSelected = id;
  renderExplorerList();
  $("#exDetail").innerHTML = `<p class="empty">Loading…</p>`;
  try {
    const [trade, chart] = await Promise.all([
      api(`/api/trades/${id}`),
      api(`/api/trades/${id}/chart?limit=600`).catch(() => ({ available: false, reason: "chart unavailable" })),
    ]);
    state.explorerTrade = trade;
    state.tradeChart = chart;
    state.tradeView = null;
    state.tradeHover = null;
    renderTradeDetail();
  } catch (err) {
    $("#exDetail").innerHTML = `<p class="empty">${esc(err.message)}</p>`;
  }
}

function renderTradeDetail() {
  const t = state.explorerTrade;
  if (!t) return;
  const d = t.diagnostics || {};
  const ob = d.order_block || {};
  const rejection = d.rejection || {};
  const engulfing = d.engulfing || {};
  const chart = state.tradeChart || {};
  const tf = t.timeframes || (t.record && t.record.payload && t.record.payload.timeframes) || d.timeframes || {};
  const trendTf = tf.trend || "H1";
  const obTf = tf.order_block || "M15";
  const entryTf = tf.entry || "M5";
  const penetration = rejection.penetration_pct ?? t.penetration;
  const classifications = t.classifications || [];
  $("#exDetail").innerHTML = `
    <div class="card-head"><h2>${esc(t.symbol)}</h2>
      <div>${chip(t.direction, t.direction === "BULL" ? "bull" : "bear")} ${chip(t.status)}</div></div>
    ${tf.config ? `<p class="muted">Configuration ${esc(tf.config)} · ${esc(tf.arrow || `${trendTf} → ${obTf} → ${entryTf}`)} · Direction ${esc(t.trade_direction || "BOTH")} · Breaker ${t.breaker_blocks_enabled ? "ON" : "OFF"}</p>` : ""}
    <div class="subtle-head">Instrument &amp; direction</div>
    <div class="detail-grid">
      ${detailItem("MT5 instrument", t.symbol)}${detailItem("Direction", t.direction)}
      ${detailItem("Signal time", time(t.signal_time))}${detailItem("Executed", time(t.opened_at))}
      ${detailItem("Exit time", time(t.closed_at))}
    </div>
    <div class="subtle-head">Strategy context</div>
    <div class="detail-grid">
      ${detailItem(`${trendTf} trend`, d.h1_trend || t.bias)}
      ${detailItem(`${obTf} OB high`, ob.high ?? t.ob_high)}
      ${detailItem(`${obTf} OB low`, ob.low ?? t.ob_low)}
      ${detailItem(`OB age (${obTf} bars)`, ob.age_bars_m15 ?? t.ob_age_bars)}
      ${detailItem("Entry path", t.entry_path || d.entry_path)}
      ${detailItem("OB valid at signal", ob.valid_at_signal)}
      ${detailItem("Mitigated at", time(ob.mitigation_time ?? t.mitigation_time))}
      ${detailItem("Mitigation reason", ob.mitigation_reason ?? t.mitigation_reason)}
      ${detailItem("Invalidated at", time(ob.invalidated_time ?? t.invalidated_time))}
      ${detailItem("Invalidation reason", ob.invalidated_reason ?? t.invalidated_reason)}
      ${detailItem(`${entryTf} rejection`, time(rejection.time || t.rejection_time))}
      ${detailItem("Rejection wick", rejection.wick_ratio)}
      ${detailItem("Penetration", penetration == null ? null : `${(penetration * 100).toFixed(1)}%`)}
      ${detailItem("Engulfing", time(engulfing.time || t.engulf_time))}
      ${detailItem("Engulf body", num(engulfing.body ?? t.engulf_body, 5))}
      ${detailItem("ATR at signal", num(d.atr ?? t.atr, 5))}
      ${detailItem("Volatility", d.volatility_regime || t.regime)}
    </div>
    <div class="subtle-head">Execution</div>
    <div class="detail-grid">
      ${detailItem("Requested entry", num(t.entry_requested, 5))}
      ${detailItem("Actual entry", num(t.entry, 5))}
      ${detailItem("Stop loss", num(t.sl, 5))}
      ${detailItem("Take profit", num(t.tp, 5))}
      ${detailItem("Exit", num(t.exit, 5))}
      ${detailItem("Spread at entry", t.spread_points == null ? null : `${num(t.spread_points, 0)} pts`)}
      ${detailItem("Position size", num(t.volume, 2))}
      ${detailItem("Monetary risk", t.risk_money == null ? null : `$${money(t.risk_money)}`)}
      ${detailItem("Realized P/L", signedMoney(t.pnl))}
      ${detailItem("R multiple", num(t.r_multiple, 2))}
      ${detailItem("Duration", t.duration_hours == null ? null : `${num(t.duration_hours, 1)}h`)}
      ${detailItem("Exit reason", t.exit_reason)}
      ${detailItem("Target source", t.tp_source)}
    </div>
    ${classifications.length ? `
      <div class="subtle-head">Diagnostic classification</div>
      <div>${classifications.map((c) => `<span class="tag ${c.confidence}">${esc(c.label)} · ${esc(c.confidence)}</span>`).join("")}</div>
      <ul class="reason-list">${classifications.map((c) => `<li>${esc(c.explanation)}</li>`).join("")}</ul>` : ""}
    <div class="card-head" style="margin-top:12px"><h2>Trade chart · 5M</h2>
      ${chart.available ? `<div>
        <button class="btn btn-ghost btn-sm" data-action="trade-reset" type="button">Reset</button>
        <button class="btn btn-ghost btn-sm" data-action="trade-latest" type="button">Latest</button>
      </div>` : ""}
    </div>
    ${chart.available
      ? `<canvas id="tradeCanvas"></canvas>`
      : `<p class="empty">${esc(chart.reason || "No historical candles available for this trade.")}</p>`}
  `;
  if (chart.available) {
    drawTradeChart();
    bindTradeChart();
  }
}

function tradeLayout(canvas) {
  const W = Math.max(220, canvas.parentElement.clientWidth - 36);
  const H = 340;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(W * dpr);
  canvas.height = Math.floor(H * dpr);
  canvas.style.width = `${W}px`;
  canvas.style.height = `${H}px`;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  return { ctx, W, H, padL: 8, padR: 78, padT: 12, padB: 22 };
}

function drawTradeChart() {
  const canvas = $("#tradeCanvas");
  const data = state.tradeChart;
  if (!canvas || !data?.available) return;
  const { ctx, W, H, padL, padR, padT, padB } = tradeLayout(canvas);
  const candles = data.candles || [];
  if (!candles.length) return;
  const n = candles.length;
  const view = clampView(state.tradeView || { right: n - 1, count: Math.min(140, n) }, n);
  state.tradeView = view;
  const first = view.right - view.count + 1;
  const visible = candles.slice(first, view.right + 1);
  const m = data.markers || {};
  const levels = [m.ob_low, m.ob_high, m.entry, m.sl, m.tp, m.exit]
    .filter((v) => v != null && Number.isFinite(Number(v))).map(Number);
  let lo = Math.min(...visible.map((c) => c.low), ...levels);
  let hi = Math.max(...visible.map((c) => c.high), ...levels);
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || lo === hi) { lo -= 1; hi += 1; }
  const padding = (hi - lo) * 0.06;
  lo -= padding; hi += padding;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const step = plotW / view.count;
  const x = (i) => padL + (i - first + 0.5) * step;
  const y = (p) => padT + ((hi - p) / (hi - lo)) * plotH;

  ctx.strokeStyle = "rgba(34,48,63,0.65)";
  ctx.fillStyle = "#61748a";
  ctx.font = "10px SFMono-Regular, Consolas, monospace";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const yy = padT + (plotH * i) / 4;
    ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(padL + plotW, yy); ctx.stroke();
    ctx.fillText(price(hi - ((hi - lo) * i) / 4), padL + plotW + 8, yy + 3);
  }
  for (let i = 0; i <= 4; i++) {
    const idx = Math.min(view.right, first + Math.round(((view.count - 1) * i) / 4));
    const xx = x(idx);
    ctx.beginPath(); ctx.moveTo(xx, padT); ctx.lineTo(xx, padT + plotH); ctx.stroke();
    ctx.fillText(chartStamp(candles[idx].time), Math.min(xx - 18, padL + plotW - 62), H - 8);
  }

  if (m.ob_low != null && m.ob_high != null) {
    const formed = isoEpoch(m.ob_formed_time);
    let idx = formed == null ? first : candles.findIndex((c) => c.time >= formed);
    if (idx < 0) idx = first;
    const x0 = Math.max(padL, x(Math.max(first, idx)));
    const top = y(Math.max(Number(m.ob_high), Number(m.ob_low)));
    const bottom = y(Math.min(Number(m.ob_high), Number(m.ob_low)));
    ctx.fillStyle = "rgba(74,163,255,0.10)";
    ctx.fillRect(x0, top, padL + plotW - x0, Math.max(2, bottom - top));
    ctx.strokeStyle = "rgba(74,163,255,0.45)";
    ctx.strokeRect(x0, top, padL + plotW - x0, Math.max(2, bottom - top));
  }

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
    ctx.fillRect(x(i) - bodyW / 2, Math.min(yo, yc), bodyW, Math.max(1, Math.abs(yc - yo)));
  });

  const level = (value, color, label, dash) => {
    if (value == null || !Number.isFinite(Number(value))) return;
    const v = Number(value);
    if (v < lo || v > hi) return;
    ctx.strokeStyle = color;
    ctx.setLineDash(dash);
    ctx.beginPath(); ctx.moveTo(padL, y(v)); ctx.lineTo(padL + plotW, y(v)); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = color;
    ctx.fillText(`${label} ${price(v)}`, padL + plotW + 6, y(v) + 3);
  };
  level(m.entry, "#4aa3ff", "ENTRY", [4, 3]);
  level(m.sl, "#ef5b5b", "SL", [5, 4]);
  level(m.tp, "#23c48b", "TP", [5, 4]);
  level(m.exit, "#a78bfa", "EXIT", [2, 3]);

  const markAt = (value, text, color) => {
    const epoch = isoEpoch(value);
    if (epoch == null) return;
    const idx = candles.findIndex((c) => c.time >= epoch);
    if (idx < first || idx > view.right) return;
    const cx = x(idx);
    const cy = y(candles[idx].low) + 16;
    ctx.fillStyle = color;
    ctx.fillRect(cx - 13, cy - 9, 26, 12);
    ctx.fillStyle = "#0a0e14";
    ctx.font = "9px SFMono-Regular, Consolas, monospace";
    ctx.fillText(text, cx - 10, cy);
  };
  markAt(m.rejection_time, "REJ", "#a78bfa");
  markAt(m.engulf_time, "ENG", "#f2b33d");

  const hover = state.tradeHover;
  if (hover && hover.x >= padL && hover.x <= padL + plotW && hover.y >= padT && hover.y <= padT + plotH) {
    const idx = first + Math.floor((hover.x - padL) / step);
    if (idx >= first && idx <= view.right) {
      ctx.strokeStyle = "rgba(230,237,245,0.35)";
      ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(x(idx), padT); ctx.lineTo(x(idx), padT + plotH); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(padL, hover.y); ctx.lineTo(padL + plotW, hover.y); ctx.stroke();
      ctx.setLineDash([]);
      const c = candles[idx];
      const label = `${chartStamp(c.time)}  O ${price(c.open)} H ${price(c.high)} L ${price(c.low)} C ${price(c.close)}`;
      ctx.font = "10px SFMono-Regular, Consolas, monospace";
      const tw = ctx.measureText(label).width;
      const bx = Math.min(Math.max(padL, hover.x + 12), padL + plotW - tw - 12);
      ctx.fillStyle = "rgba(10,16,24,0.9)";
      ctx.fillRect(bx, padT + 4, tw + 12, 18);
      ctx.fillStyle = "#e6edf5";
      ctx.fillText(label, bx + 6, padT + 17);
    }
  }
}

function bindTradeChart() {
  const canvas = $("#tradeCanvas");
  if (!canvas || canvas._navBound) return;
  canvas._navBound = true;
  const pointers = new Map();
  let drag = null;
  let pinch = null;
  const fraction = (clientX) => {
    const rect = canvas.getBoundingClientRect();
    const plotW = Math.max(1, rect.width - 8 - 78);
    return Math.max(0, Math.min(1, (clientX - rect.left - 8) / plotW));
  };
  const zoom = (frac, count) => {
    const view = state.tradeView;
    const n = state.tradeChart?.candles?.length || 0;
    if (!view || !n) return;
    const anchor = (view.right - view.count + 1) + frac * view.count;
    const next = Math.max(20, Math.min(n, Math.round(count)));
    const firstIndex = anchor - frac * next;
    state.tradeView = clampView({ count: next, right: Math.round(firstIndex + next - 1) }, n);
    drawTradeChart();
  };
  canvas.addEventListener("pointerdown", (e) => {
    try { canvas.setPointerCapture(e.pointerId); } catch { /* synthetic pointer */ }
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 1 && state.tradeView) drag = { x: e.clientX, right: state.tradeView.right };
    if (pointers.size === 2) {
      drag = null;
      const [a, b] = [...pointers.values()];
      pinch = { dist: Math.hypot(a.x - b.x, a.y - b.y) || 1, count: state.tradeView?.count || 140, fraction: fraction((a.x + b.x) / 2) };
    }
  });
  canvas.addEventListener("pointermove", (e) => {
    if (pointers.has(e.pointerId)) pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const rect = canvas.getBoundingClientRect();
    state.tradeHover = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    if (pointers.size === 2 && pinch) {
      const [a, b] = [...pointers.values()];
      const dist = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      zoom(pinch.fraction, pinch.count * (pinch.dist / dist));
    } else if (drag && pointers.size === 1 && state.tradeView) {
      const step = Math.max(1, rect.width - 8 - 78) / state.tradeView.count;
      const shift = Math.round((e.clientX - drag.x) / step);
      const n = state.tradeChart?.candles?.length || 0;
      state.tradeView = clampView({ ...state.tradeView, right: drag.right - shift }, n);
      drawTradeChart();
    } else {
      drawTradeChart();
    }
  });
  const end = (e) => {
    pointers.delete(e.pointerId);
    if (pointers.size < 2) pinch = null;
    if (!pointers.size) drag = null;
  };
  canvas.addEventListener("pointerup", end);
  canvas.addEventListener("pointercancel", end);
  canvas.addEventListener("pointerleave", (e) => {
    end(e);
    state.tradeHover = null;
    drawTradeChart();
  });
  canvas.addEventListener("wheel", (e) => {
    if (!state.tradeView) return;
    e.preventDefault();
    zoom(fraction(e.clientX), state.tradeView.count * (e.deltaY > 0 ? 1.15 : 1 / 1.15));
  }, { passive: false });
}

$("#exFilter").addEventListener("change", loadExplorer);
$("#exSearch").addEventListener("input", renderExplorerList);
$("#exRefresh").addEventListener("click", loadExplorer);

document.addEventListener("click", (e) => {
  const target = e.target.closest("[data-action]");
  if (!target) return;
  const action = target.dataset.action;
  if (action === "select-trade") selectTrade(target.dataset.id);
  if (action === "inspect-trade") {
    showTab("explorer");
    selectTrade(target.dataset.id);
  }
  if (action === "trade-reset") {
    const n = state.tradeChart?.candles?.length || 0;
    if (n) { state.tradeView = { right: n - 1, count: n }; drawTradeChart(); }
  }
  if (action === "trade-latest") {
    const n = state.tradeChart?.candles?.length || 0;
    if (n && state.tradeView) { state.tradeView.right = n - 1; drawTradeChart(); }
  }
});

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
