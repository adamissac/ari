import tomllib

from security_agents.checks.config_rules import check


def test_confirmation() -> None:
    path = "supabase/config.toml"
    config = tomllib.loads("[auth.email]\nenable_confirmations = false")
    (finding,) = check("a", path, config)
    assert finding.id == check("a", path, config)[0].id
    assert finding.id != check("b", path, config)[0].id
    assert not finding.rule.proof({})
    fixed = tomllib.loads(finding.rule.fix_template)
    assert finding.rule.proof(fixed)
    assert not check("a", path, fixed)
    assert not check("a", path, {"auth": False})


def test_defaults() -> None:
    import json

    for file, config, parse in [
        ("firebase.json", {"firestore": {}}, json.loads),
        ("supabase/config.toml", {"auth": {"rate_limit": {"sign_in_sign_ups": 31}}}, tomllib.loads),
    ]:
        (finding,) = check("a", file, config)
        assert not finding.rule.proof(config)
        fixed = parse(finding.rule.fix_template)
        assert finding.rule.proof(fixed)
        assert not check("a", file, fixed)


def test_command(tmp_path, monkeypatch, capsys):
    from security_agents.checks.config_rules.__main__ import main

    monkeypatch.chdir(tmp_path)
    assert main("p") == 0
    path = tmp_path / "firebase.json"
    path.write_text('{"firestore":{}, "private":"omitted"}')
    assert main("p") == 1
    assert "omitted" not in capsys.readouterr().out
    path.write_text("invalid")
    assert main("p") == 2


def test_recheck_requires_positive_evidence() -> None:
    import pytest

    from security_agents.checks.config_rules import recheck

    path = "firebase.json"
    config = {"firestore": {}}
    (finding,) = check("a", path, config)
    assert recheck(finding, "a", path, config) == "still open"
    assert recheck(finding, "a", path, {}) == "unknown"
    assert recheck(finding, "a", path, {"firestore": {"rules": "rules"}}) == "fixed"
    with pytest.raises(ValueError):
        recheck(finding, "b", path, config)
