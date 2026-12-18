import io
import sys

import pytest

from backend.cost_watch import main, spikes


@pytest.mark.parametrize(
    "provider,metric,floor",
    [
        ("aws", "usd_cents", 1000),
        ("vercel", "usd_cents", 1000),
        ("supabase", "requests", 10000),
        ("supabase", "egress_bytes", 10**9),
        ("supabase", "storage_bytes", 10**9),
    ],
)
def test_thresholds(monkeypatch, provider, metric, floor):
    row = {
        "project": "notes",
        "provider": provider,
        "metric": metric,
        "previous": floor,
        "current": 2 * floor,
        "extra": "private",
    }
    monkeypatch.delenv("ARI_COST_WATCH", raising=False)
    assert spikes([row]) == []
    monkeypatch.setenv("ARI_COST_WATCH", "1")
    (alert,) = spikes([row])
    assert alert["increase"] == floor and "extra" not in alert
    assert not spikes([row | {"previous": 0, "current": floor - 1}])
    assert not spikes([row | {"previous": floor + 1, "current": 2 * floor + 1}])
    with pytest.raises(ValueError):
        spikes([row, row])
    with pytest.raises(ValueError):
        spikes([row | {"previous": -1}])


def test_bad_input(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("private"))
    monkeypatch.setenv("ARI_COST_WATCH", "1")
    assert main() == 2
    assert "private" not in capsys.readouterr().err
