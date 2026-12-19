import subprocess

import pytest

from assistance import bootstrap, funding


def test_cached_setup(tmp_path, monkeypatch):
    stamp = tmp_path / "stamp"
    calls = []
    monkeypatch.setattr(bootstrap, "STAMP", stamp)
    monkeypatch.setattr(bootstrap, "enter_environment", lambda: None)
    monkeypatch.setattr(bootstrap, "missing_pins", list)
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(bootstrap, "verify", lambda: calls.append("run"))
    bootstrap.setup()
    bootstrap.setup()
    assert calls == ["run"]
    bootstrap.setup(force=True)
    monkeypatch.setattr(bootstrap, "fingerprint", lambda: "changed")
    bootstrap.setup()
    assert len(calls) == 3

    def fail():
        raise RuntimeError("failed")

    monkeypatch.setattr(bootstrap, "verify", fail)
    with pytest.raises(RuntimeError, match="failed"):
        bootstrap.setup(force=True)
    assert not stamp.exists()


def test_report_failure(monkeypatch, capsys):
    def fake(args, **kwargs):
        bootstrap.Path(args[-1]).write_text(
            '<testsuites><testsuite tests="3" failures="1" errors="0" skipped="0"/></testsuites>'
        )
        return subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr(bootstrap.subprocess, "run", fake)
    with pytest.raises(RuntimeError, match="Verification incomplete"):
        bootstrap.verify()
    assert "Passed: 2 | Failed: 1" in capsys.readouterr().out


def test_initialize_once(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "ROOT", tmp_path)
    monkeypatch.setattr(funding, "DB", tmp_path / "new.sqlite3")
    bootstrap.initialize_default_database()
    assert not funding.DB.exists()
    monkeypatch.delenv("FUND_DB")
    bootstrap.initialize_default_database()
    assert funding.DB.exists()
    from contextlib import closing

    with closing(funding.connect()) as db, db:
        assert db.execute("SELECT count(*) FROM funds").fetchone()[0] == 10
        db.execute("UPDATE funds SET name='Keep' WHERE id=1")
    bootstrap.initialize_default_database()
    with closing(funding.connect()) as db:
        assert db.execute("SELECT name FROM funds WHERE id=1").fetchone()[0] == "Keep"
