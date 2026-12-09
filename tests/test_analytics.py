"""Analytics, recommendations, loss classification and exports."""
from __future__ import annotations

from backend.analytics import exports, losses, metrics, recommend


def _trade(pnl: float, r: float | None = None, symbol: str = "A",
           direction: str = "BULL", **extra):
    base = {
        "id": f"t{abs(pnl)}{symbol}{direction}", "symbol": symbol,
        "direction": direction, "pnl": pnl, "r_multiple": r,
        "risk_money": 100.0, "closed_at": metrics.parse_time("2026-12-06T10:00:00+00:00"),
    }
    base.update(extra)
    return base


def test_performance_metrics():
    trades = [_trade(100, 1.0), _trade(-50, -0.5), _trade(200, 2.0), _trade(-100, -1.0)]
    stats = metrics.performance(trades)
    assert stats["trades"] == 4
    assert stats["wins"] == 2 and stats["losses"] == 2
    assert stats["win_rate"] == 50.0
    assert stats["net"] == 150.0
    assert stats["profit_factor"] == 2.0
    assert stats["expectancy_r"] == 0.375
    assert stats["max_drawdown"] == 100.0  # peak 250 -> trough 150
    assert stats["max_consecutive_losses"] == 1


def test_equity_and_drawdown_curve():
    curve = metrics.equity_curve([_trade(100), _trade(-100), _trade(50)])
    assert [p["equity"] for p in curve] == [0.0, 100.0, 0.0, 50.0]
    dd = metrics.drawdown_stats(curve)
    assert dd["max_drawdown"] == 100.0
    assert dd["max_drawdown_pct"] == 100.0


def test_buckets_by_direction_and_instrument():
    trades = [_trade(10, symbol="A"), _trade(-5, symbol="B", direction="BEAR"),
              _trade(20, symbol="A")]
    by_symbol = metrics.by_instrument(trades)
    assert by_symbol["A"]["trades"] == 2 and by_symbol["A"]["net"] == 30.0
    assert by_symbol["B"]["trades"] == 1 and by_symbol["B"]["net"] == -5.0
    assert set(metrics.by_direction(trades)) == {"BULL", "BEAR"}


def test_recommendation_insufficient_sample():
    rec = recommend.classify({"trades": 3, "expectancy_r": 1.0, "profit_factor": 4.0,
                              "net": 300, "max_drawdown_pct": 2}, min_sample=20)
    assert rec.classification == recommend.INSUFFICIENT
    assert "Positive historical expectancy" in rec.reasons[0]


def test_recommendation_promising_and_review():
    good = {"trades": 30, "expectancy_r": 0.4, "profit_factor": 1.8,
            "net": 500, "max_drawdown_pct": 10}
    assert recommend.classify(good, min_sample=20).classification == recommend.PROMISING

    bad = {"trades": 30, "expectancy_r": -0.4, "profit_factor": 0.6,
           "net": -500, "max_drawdown_pct": 40}
    rec = recommend.classify(bad, min_sample=20)
    assert rec.classification == recommend.NEEDS_REVIEW
    assert any("drawdown" in reason.lower() for reason in rec.reasons)


def test_recommendation_oos_downgrade():
    good = {"trades": 30, "expectancy_r": 0.4, "profit_factor": 1.8,
            "net": 500, "max_drawdown_pct": 10}
    oos = {"trades": 10, "expectancy_r": -0.2}
    rec = recommend.classify(good, min_sample=20, oos_stats=oos)
    assert rec.classification == recommend.NEEDS_REVIEW
    assert any("Out-of-sample" in reason for reason in rec.reasons)


def test_loss_classification_uses_evidence():
    trade = _trade(
        -100, -1.0, bias="BEAR", entry=105.0, sl=100.0, exit=100.0,
        exit_reason="SL", ob_low=99.0, ob_high=101.0, atr=2.0, penetration=0.55,
        engulf_body=0.5, rejection_body=0.6, spread_points=500, point=0.01,
        regime="elevated", rr_at_signal=3.2,
    )
    labels = {label["category"]: label for label in losses.classify_loss(trade)}
    assert labels["trend_alignment_failure"]["confidence"] == "confirmed"
    for expected in ("insufficient_rejection", "weak_engulfing", "late_entry",
                     "stop_loss_distance", "target_not_reached", "spread_execution",
                     "volatility"):
        assert expected in labels, expected
        assert labels[expected]["confidence"] == "possible"
        assert labels[expected]["explanation"]


def test_loss_classification_is_entry_path_aware():
    common = dict(
        bias="BULL", entry=100.0, sl=99.0, exit=99.0, exit_reason="SL",
        ob_low=98.0, ob_high=101.0, atr=2.0, penetration=0.4,
        engulf_body=0.5, rejection_body=0.6, spread_points=1, point=0.01,
        regime="normal", rr_at_signal=2.0,
    )
    rejection = {c["category"] for c in losses.classify_loss(
        _trade(-100, -1.0, entry_path="rejection", **common))}
    assert "insufficient_rejection" in rejection
    assert "weak_engulfing" not in rejection

    engulfing = {c["category"] for c in losses.classify_loss(
        _trade(-100, -1.0, entry_path="engulfing", **common))}
    assert "weak_engulfing" in engulfing
    assert "insufficient_rejection" not in engulfing

    # Legacy rows without a recorded path keep both heuristics.
    legacy = {c["category"] for c in losses.classify_loss(_trade(-100, -1.0, **common))}
    assert {"insufficient_rejection", "weak_engulfing"} <= legacy


def test_loss_classification_can_remain_unclassified():
    trade = _trade(-10, -0.1, bias="BULL", entry=100.0, sl=99.0, exit=99.0,
                   exit_reason="SL", ob_low=98.0, ob_high=101.0, atr=1.5,
                   penetration=0.8, engulf_body=2.0, rejection_body=1.0,
                   spread_points=1, point=0.01, regime="normal", rr_at_signal=2.0)
    labels = losses.classify_loss(trade)
    assert [label["category"] for label in labels] == ["unclassified"]


def test_loss_summary_aggregates():
    trades = [
        _trade(-100, -1.0, symbol="A", regime="elevated", penetration=0.55,
               entry=100.0, sl=99.0, exit=99.0, exit_reason="SL", ob_low=98.0,
               ob_high=101.0, atr=1.5, engulf_body=2.0, rejection_body=1.0,
               spread_points=1, point=0.01, rr_at_signal=2.0),
        _trade(50, 0.5, symbol="A"),
    ]
    result = losses.summarize_losses(trades)
    assert result["total_losses"] == 1
    vol = next(c for c in result["categories"] if c["category"] == "volatility")
    assert vol["count"] == 1 and vol["pct_of_losses"] == 100.0
    assert vol["net_loss"] == -100.0


def test_exports_csv_and_json():
    run = {"id": "abc", "trades": [{"symbol": "A", "direction": "BULL", "pnl": 12.5}],
           "summary": {"net_profit": 12.5}}
    csv_text = exports.backtest_csv(run)
    assert csv_text.splitlines()[0].startswith("symbol,direction,entry")
    assert "A,BULL" in csv_text
    assert '"net_profit": 12.5' in exports.backtest_json(run)


def test_time_and_setup_quality_include_reliability():
    trades = [_trade(10, 1.0, opened_at=metrics.parse_time("2026-12-06T09:30:00+00:00"),
                     penetration=0.7, engulf_body=1.0, atr=2.0)]
    time_data = metrics.time_analysis(trades, min_sample=2)
    assert time_data["by_hour"]["09:00"]["reliable"] is False
    quality = metrics.setup_quality(trades, min_sample=2)
    assert quality["by_penetration"]["65-80%"]["trades"] == 1
    assert quality["by_penetration"]["65-80%"]["reliable"] is False
