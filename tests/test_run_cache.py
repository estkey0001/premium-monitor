# -*- coding: utf-8 -*-
import sys
import time
from pathlib import Path

import pytest

from src.collectors import run_cache
from src.market import publication_guard as pg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))


def _ledger(**kw):
    e = {"source_id": "a", "official_domains": ["a.example", "s.example"], "fetch_allowed": True, "internal_use_allowed": True,
         "storage_allowed": True, "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [],
         "evidence_urls": ["https://a.example/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
         "expires_at": "2099-06-01T00:00:00+09:00", "approval_status": "approved"}
    e.update(kw)
    return {"schema": "publication_ledger/1", "sources": [e]}


@pytest.fixture
def permitted(monkeypatch):
    monkeypatch.setattr(pg, "load_ledger", lambda *a, **k: _ledger())


def test_成功した本文だけを保存し_古いものは使わない(tmp_path, monkeypatch, permitted):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    assert run_cache.put("https://a.example/x", "<html>ok</html>", now=1000.0)
    assert run_cache.get("https://a.example/x", now=1100.0)[0] == "<html>ok</html>"
    assert run_cache.get("https://a.example/x", now=1000.0 + 4000)[0] is None            # 30分を超えたら使わない
    assert run_cache.get("https://a.example/y", now=1100.0)[0] is None
    run_cache.put("https://a.example/z", "")                                                # 空は保存しない
    assert run_cache.get("https://a.example/z")[0] is None


@pytest.mark.parametrize("kw", [dict(storage_allowed=False), dict(fetch_allowed=False), dict(internal_use_allowed=False),
                                dict(approval_status="pending"), dict(expires_at="2026-01-01T00:00:00+09:00")])
def test_許可の無い取得元の本文は保存しない(tmp_path, monkeypatch, kw):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    led = _ledger(**kw)
    assert run_cache.put("https://a.example/x", "<html>ok</html>", ledger=led) is False
    assert not list(tmp_path.glob("*.json"))                                                # 原本をファイルに残さない


def test_台帳に載らない取得元は保存も再利用もしない(tmp_path, monkeypatch):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    assert run_cache.put("https://unknown.example/x", "<html>ok</html>", ledger=_ledger()) is False
    assert run_cache.put("https://a.example/x", "<html>ok</html>", ledger=None) is False
    assert not list(tmp_path.glob("*.json"))


def test_許可が失効したら既存のキャッシュも再利用しない(tmp_path, monkeypatch):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    assert run_cache.put("https://a.example/x", "<html>ok</html>", ledger=_ledger())
    assert run_cache.get("https://a.example/x", ledger=_ledger())[0] == "<html>ok</html>"
    assert run_cache.get("https://a.example/x", ledger=_ledger(internal_use_allowed=False))[0] is None
    assert run_cache.get("https://a.example/x", ledger=_ledger(approval_status="revoked"))[0] is None


def test_recheck_official_は同じ実行で同じURLを二重に取らない(tmp_path, monkeypatch, permitted):
    import recheck_official as ro
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr(ro, "_fetch_uncached", lambda u: calls.append(u) or ("<html>p</html>", ""))
    assert ro._fetch("https://s.example/p") == ("<html>p</html>", "")
    assert ro._fetch("https://s.example/p") == ("<html>p</html>", "")                      # 2回目はキャッシュ（再アクセスなし）
    assert calls == ["https://s.example/p"]
    monkeypatch.setattr(ro, "_fetch_uncached", lambda u: calls.append(u) or (None, "site_blocked"))
    assert ro._fetch("https://s.example/q") == (None, "site_blocked") and ro._fetch("https://s.example/q") == (None, "site_blocked")
    assert calls.count("https://s.example/q") == 2                                          # 失敗はキャッシュしない（再試行はする）


# ---- 再利用の許可（保存・取得・内部利用の3つがすべて必要） ----
def _stored(tmp_path, monkeypatch):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    assert run_cache.put("https://a.example/x", "<html>ok</html>", now=time.time(), ledger=_ledger())


@pytest.mark.parametrize("kw", [dict(storage_allowed=False), dict(fetch_allowed=False), dict(internal_use_allowed=False),
                                dict(approval_status="rejected"), dict(approval_status="pending"),
                                dict(expires_at="2026-01-01T00:00:00+09:00")])
def test_許可が1つでも失効したら既存のキャッシュは再利用しない_ファイルは消さない(tmp_path, monkeypatch, kw):
    _stored(tmp_path, monkeypatch)
    assert run_cache.get("https://a.example/x", ledger=_ledger())[0] == "<html>ok</html>"     # 全部の許可がある間は再利用できる
    assert run_cache.get("https://a.example/x", ledger=_ledger(**kw)) == (None, None)
    assert list(tmp_path.glob("*.json"))                                                       # 既存ファイルを無断で消さない


def test_台帳が無い_空_なら既存のキャッシュは再利用しない(tmp_path, monkeypatch):
    _stored(tmp_path, monkeypatch)
    assert run_cache.get("https://a.example/x", ledger=None) == (None, None)
    assert run_cache.get("https://a.example/x", ledger={"schema": "publication_ledger/1", "sources": []}) == (None, None)


def test_同じドメインに複数の取得元があれば_全部が許可しているときだけ再利用する(tmp_path, monkeypatch):
    _stored(tmp_path, monkeypatch)
    a = _ledger()["sources"][0]
    b = dict(a, source_id="b")
    both = {"schema": "publication_ledger/1", "sources": [a, b]}
    assert run_cache.get("https://a.example/x", ledger=both)[0] == "<html>ok</html>"
    b_no_store = {"schema": "publication_ledger/1", "sources": [a, dict(b, storage_allowed=False)]}
    assert run_cache.get("https://a.example/x", ledger=b_no_store) == (None, None)
    assert run_cache.put("https://a.example/y", "<html>y</html>", ledger=b_no_store) is False
