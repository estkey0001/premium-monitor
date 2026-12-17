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


# ── 取得時刻の検証（共通処理。公式の再確認と販売店の取得は同じ結果になる）──
def _raw(tmp_path, url, at):
    import hashlib
    import json
    (tmp_path / (hashlib.sha1(url.encode("utf-8")).hexdigest() + ".json")).write_text(
        json.dumps({"url": url, "fetched_at": at, "body": "<html>x</html>"}), encoding="utf-8")


@pytest.mark.parametrize("offset,adopted", [(-60, True), (0, True), (120, True), (299, True), (300, True), (301, False), (3600, False)])
def test_未来の取得時刻は許容内でも今に丸め_許容を超えたら採らない(tmp_path, monkeypatch, permitted, offset, adopted):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    now = 1_800_000_000.0
    _raw(tmp_path, "https://a.example/f", now + offset)
    body, at = run_cache.get("https://a.example/f", now=now)
    assert (body is not None) == adopted
    if adopted:
        assert at <= now and at == min(now + offset, now)                  # 実際より新しい取得時刻は返さない


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 0, -5, "1800000000", None, True, [1]])
def test_不正な取得時刻は採らない(tmp_path, monkeypatch, permitted, bad):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    _raw(tmp_path, "https://a.example/b", bad)
    assert run_cache.get("https://a.example/b", now=1_800_000_000.0) == (None, None)


def test_保存でも不正_未来の取得時刻は保存しない(tmp_path, monkeypatch, permitted):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    for bad in (float("nan"), float("inf"), 0, -1, time.time() + 3600):
        assert run_cache.put("https://a.example/p", "<html>x</html>", now=bad) is False
    assert run_cache.get("https://a.example/p")[0] is None
    t = time.time() + 100                                                     # 許容内の未来は今に丸めて保存
    assert run_cache.put("https://a.example/q", "<html>x</html>", now=t) is True
    assert run_cache.get("https://a.example/q")[1] <= time.time()


def test_同じキャッシュを何度再利用しても取得日時は更新されず_期限も延びない(tmp_path, monkeypatch, permitted):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    run_cache.put("https://a.example/r", "<html>x</html>", now=1000.0)
    ats = [run_cache.get("https://a.example/r", now=1000.0 + k)[1] for k in (10, 600, 1700)]
    assert ats == [1000.0, 1000.0, 1000.0]                                    # 再利用のたびに取得時刻は動かない
    assert run_cache.get("https://a.example/r", now=1000.0 + 1900)[0] is None   # 30分を超えれば、何度再利用していても使えない


def test_公式の再確認も販売店の取得も_同じ丸め後の時刻になる(tmp_path, monkeypatch, permitted):
    import recheck_official as ro_
    from datetime import datetime

    import collect_retail_stock as crs_
    from tests.test_fetch_time import CAT, NOW, page
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    url = "https://s1.example/p"
    real_now = time.time()
    _raw(tmp_path, url, real_now + 200)                                       # 許容内の未来
    monkeypatch.setattr(pg, "load_ledger", lambda *a, **k: _ledger(source_id="s1", official_domains=["s1.example"]))
    monkeypatch.setattr(ro_, "_fetch_uncached", lambda u: pytest.fail("再取得してはいけない"))
    ro_._fetch(url)
    assert ro_.FETCHED_AT[url] <= time.time()                                 # 公式側: 今より新しくならない
    rows, _ = crs_.collect(CAT, lambda u: pytest.fail("再取得してはいけない"), datetime.fromtimestamp(time.time(), NOW.tzinfo),
                           _ledger(source_id="s1", official_domains=["s1.example"]))
    assert datetime.fromisoformat(rows[0]["fetched_at"]).timestamp() <= time.time() + 1   # 販売店側も同じ
