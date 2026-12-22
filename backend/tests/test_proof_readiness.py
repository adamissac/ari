import pytest

from backend import fixes, proof_readiness
from backend.settings import get_settings


def test_separate_cluster(settings_override, tmp_path, capsys):
    pgserver = pytest.importorskip("pgserver")
    server = pgserver.get_server(str(tmp_path), cleanup_mode="stop")
    try:
        settings_override(fix_proof_database_url=server.get_uri())
        assert proof_readiness.main() == 0
        assert "login removed" in capsys.readouterr().out
    finally:
        server.cleanup()


def test_refuses_same_cluster_even_locally(settings_override):
    settings_override(fix_proof_database_url=get_settings().database_url)
    with pytest.raises(fixes.FixError):
        proof_readiness.verify()


def test_failure_does_not_print_connection_details(monkeypatch, capsys):
    def unavailable():
        raise RuntimeError("private connection details")

    monkeypatch.setattr(fixes, "_proof_db", unavailable)
    assert proof_readiness.main() == 1
    assert "private" not in capsys.readouterr().out
