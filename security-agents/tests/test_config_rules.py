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
