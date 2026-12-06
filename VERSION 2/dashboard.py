"""Flask web dashboard with SSE + live risk controls."""
import json
import queue
import threading
from datetime import datetime
from flask import Flask, Response, render_template_string, request, jsonify
import risk_state

app = Flask(__name__)
_clients = []
_lock = threading.Lock()

DASHBOARD_HTML = """
<!DOCTYPE html>
<html><head><title>SMC Deriv Bot</title>
<style>
body{font-family:monospace;background:#111;color:#0f0;padding:20px}
.controls{background:#1a1a1a;padding:12px;margin-bottom:16px;border:1px solid #333}
.controls label{display:inline-block;margin-right:14px}
input[type=number]{width:70px;background:#000;color:#0f0;border:1px solid #0f0}
button{background:#0f0;color:#000;border:none;padding:4px 10px;cursor:pointer;margin-left:6px}
button.danger{background:#f33;color:#fff}
.signal{border:1px solid #0f0;margin:8px 0;padding:8px;background:#0a0a0a}
</style></head>
<body>
<h2>SMC Deriv Bot — Live Dashboard</h2>
<div class="controls">
  <label>Risk %: <input id="risk" type="number" step="0.1" min="0.1" max="10"></label>
  <label><input id="concurrent" type="checkbox"> Allow concurrent</label>
  <label><input id="dryrun" type="checkbox"> DRY_RUN</label>
  <label><input id="paused" type="checkbox"> PAUSED</label>
  <button onclick="apply()">Apply</button>
  <button class="danger" onclick="togglePause()">Toggle Pause</button>
</div>
<div id="status">Connecting...</div>
<div id="signals"></div>
<script>
let state = {};
async function loadState() {
  const r = await fetch("/api/risk");
  state = await r.json();
  document.getElementById("risk").value = (state.risk_pct*100).toFixed(2);
  document.getElementById("concurrent").checked = state.allow_concurrent;
  document.getElementById("dryrun").checked = state.dry_run;
  document.getElementById("paused").checked = state.paused;
}
async function apply() {
  const body = {
    risk_pct: parseFloat(document.getElementById("risk").value) / 100,
    allow_concurrent: document.getElementById("concurrent").checked,
    dry_run: document.getElementById("dryrun").checked,
    paused: document.getElementById("paused").checked,
  };
  await fetch("/api/risk", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  });
  loadState();
}
async function togglePause() {
  const p = !state.paused;
  await fetch("/api/risk", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({paused: p})
  });
  loadState();
}
loadState();
const ev = new EventSource("/stream");
ev.onmessage = (e) => {
  const d = JSON.parse(e.data);
  if (d.type === "status") {
    document.getElementById("status").textContent =
      `${d.time} | Symbols: ${d.symbols} | Balance: ${d.balance} | ${d.risk_line}`;
  } else if (d.type === "signal") {
    const div = document.createElement("div");
    div.className = "signal";
    div.textContent = `${d.time} | ${d.symbol} | ${d.side} | Entry ${d.entry} | SL ${d.sl} | TP ${d.tp} | ${d.approval}`;
    document.getElementById("signals").prepend(div);
  }
};
</script>
</body></html>
"""


def broadcast(data):
    with _lock:
        for q in _clients:
            try:
                q.put_nowait(data)
            except queue.Full:
                pass


@app.route("/")
def index():
    return render_template_string(DASHBOARD_HTML)


@app.route("/api/risk", methods=["GET", "POST"])
def api_risk():
    if request.method == "GET":
        return jsonify(risk_state.get_all())

    data = request.get_json(force=True)
    errors = []
    for k, v in data.items():
        ok, err = risk_state.set_value(k, v)
        if not ok:
            errors.append(f"{k}: {err}")
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400
    return jsonify({"ok": True, "state": risk_state.get_all()})


@app.route("/stream")
def stream():
    def gen():
        q = queue.Queue(maxsize=100)
        with _lock:
            _clients.append(q)
        try:
            while True:
                try:
                    yield f"data: {json.dumps(q.get(timeout=30))}\n\n"
                except queue.Empty:
                    yield ": keepalive\n\n"
        finally:
            with _lock:
                _clients.remove(q)
    return Response(gen(), mimetype="text/event-stream")


def push_status(symbols, balance):
    broadcast({
        "type": "status", "time": datetime.now().strftime("%H:%M:%S"),
        "symbols": symbols, "balance": f"{balance:.2f}",
        "risk_line": risk_state.log_summary(),
    })


def push_signal(sig, approval="pending"):
    broadcast({
        "type": "signal", "time": datetime.now().strftime("%H:%M:%S"),
        "symbol": sig["symbol"], "side": sig["side"],
        "entry": sig["entry"], "sl": sig["sl"], "tp": sig["tp"],
        "approval": approval,
    })


def run_dashboard(host="0.0.0.0", port=5000):
    app.run(host=host, port=port, threaded=True, debug=False)