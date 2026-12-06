"""Thread-safe runtime risk state. Changeable from dashboard & Telegram."""
import json
import os
import threading

_STATE_FILE = "runtime_state.json"
_lock = threading.Lock()
_state = {
    "risk_pct": 0.01,        # 1% default
    "allow_concurrent": True,
    "dry_run": True,
    "paused": False,          # Emergency pause — blocks new signals
}


def _load():
    if os.path.exists(_STATE_FILE):
        try:
            with open(_STATE_FILE, "r") as f:
                _state.update(json.load(f))
        except Exception:
            pass


def _save():
    try:
        with open(_STATE_FILE, "w") as f:
            json.dump(_state, f, indent=2)
    except Exception:
        pass


_load()


def get(key):
    with _lock:
        return _state.get(key)


def get_all():
    with _lock:
        return dict(_state)


def set_value(key, value):
    """Validate + persist. Returns (ok, error_msg)."""
    with _lock:
        if key == "risk_pct":
            try:
                v = float(value)
            except (TypeError, ValueError):
                return False, "risk_pct must be a number"
            if not (0.001 <= v <= 0.10):
                return False, "risk_pct must be between 0.1% and 10%"
            _state["risk_pct"] = v
        elif key == "allow_concurrent":
            _state["allow_concurrent"] = bool(value)
        elif key == "dry_run":
            _state["dry_run"] = bool(value)
        elif key == "paused":
            _state["paused"] = bool(value)
        else:
            return False, f"Unknown key: {key}"
        _save()
        return True, ""


def log_summary():
    with _lock:
        return (f"risk={_state['risk_pct']*100:.2f}% | "
                f"concurrent={_state['allow_concurrent']} | "
                f"dry_run={_state['dry_run']} | "
                f"paused={_state['paused']}")