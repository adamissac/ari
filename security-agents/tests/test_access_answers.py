import json
from pathlib import Path

import pytest

from security_agents.checks.access_answers import compare, evidence, explain


@pytest.fixture
def proof():
    return json.loads((Path(__file__).parents[1] / "evals/access/proof.json").read_text())


def test_match_is_only_a_hint(proof):
    lines = evidence(proof["before"], proof["after"])
    assert len(lines) == 6
    assert "**2** rows before, **0** after" in lines["guest_read"]
    assert "yes before, no after" in lines["other_edit"]
    for focus in [*lines, None, "unknown", "private user input"]:
        result = explain(proof, focus)
        assert all(result.count(line) == 1 for line in lines.values())
        assert "private user input" not in result


def test_no_false_claim_of_prior_write(proof):
    proof["before"]["alice_updates_bobs_rows"] = 0
    assert "no before, no after" in explain(proof, "other_edit")


@pytest.mark.parametrize("bad", [None, -1, True, 3, "private"])
def test_invalid_evidence_is_omitted(proof, bad):
    proof["after"]["anon_reads"] = bad
    assert "No reliable match" in explain(proof, "guest_read")
    assert "private" not in explain(proof)


def test_unverified(proof):
    proof["problems"] = ["private"]
    result = explain(proof)
    assert "unverified" in result and "private" not in result
    assert "No comparable" in explain({})


@pytest.mark.parametrize("key", ["project_id", "repo_id", "finding_key"])
def test_history_scoped_to_one_problem(proof, key):
    record = {"project_id": "p", "repo_id": "r", "finding_key": "k", "proof": proof}
    assert "no before, no after" in compare(record, record)
    with pytest.raises(ValueError):
        compare(record, {**record, key: "mismatch"})
    with pytest.raises(ValueError):
        compare(record, {**record, "proof": {}})


def test_offline_reader_and_benchmark(monkeypatch, capsys):
    import sys

    folder = Path(__file__).parents[1] / "evals/access"
    monkeypatch.syspath_prepend(str(folder))
    import ask
    import baseline

    assert baseline.benchmark()["wrong_answers"] == 0
    assert baseline.benchmark()["answered"] >= 18
    assert baseline.suggest("Can a guest edit notes?") == "guest_edit"
    assert baseline.suggest("can a guest edit or read notes?") == "unknown"
    assert baseline.suggest("x" * 513) == "unknown"
    monkeypatch.setattr(
        sys, "argv", ["ask.py", str(folder / "proof.json"), "--question", "Can a guest read notes?"]
    )
    ask.main()
    assert "Suggested match: A signed-out visitor read" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--model", str(folder)])

    def unavailable(*args):
        raise RuntimeError("private")

    monkeypatch.setattr(ask, "predict", unavailable)
    ask.main()
    text = capsys.readouterr().out
    assert "No reliable match" in text and "private" not in text
