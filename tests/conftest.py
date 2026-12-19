import pytest

from assistance import funding


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    path = tmp_path / "test.sqlite3"
    monkeypatch.setattr(funding, "DB", path)
    monkeypatch.setenv("FUND_DB", str(path))
    funding.reset()
