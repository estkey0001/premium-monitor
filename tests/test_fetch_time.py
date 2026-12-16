# -*- coding: utf-8 -*-
"""価格・在庫の確認日時は、実際に取得した時刻。キャッシュ再利用・再解析で鮮度を延ばさない（取得・解析・評価の時刻を分ける）。"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import collect_retail_stock as crs  # noqa: E402
from src.market import availability_classifier as ac  # noqa: E402
from src.market import publication_guard as pg  # noqa: E402
from src.market import retail_observations as ro  # noqa: E402
from src.market import stock_history as sh  # noqa: E402
from tests.test_purchase_pipeline import JAN, ledger, page  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=JST)
CAT = {"stores": {"s1": {"name": "s1", "parser": "parse_nikon_direct"}},
       "entries": [{"product_id": "p", "store_id": "s1", "url": "https://s1.example/p", "expected_model_number": "Z8", "expected_jan": JAN}]}


def _collect(cache_get, fetch=lambda u: (page(), ""), clock=None):
    return crs.collect(CAT, fetch, NOW, ledger("s1"), cache_get=cache_get, clock=clock)[0][0]


def test_25分前のキャッシュを今再利用しても_確認日時は25分前のまま():
    fetched = NOW - timedelta(minutes=25)
    o = _collect(lambda u: (page(), fetched.timestamp()), fetch=lambda u: (_ for _ in ()).throw(AssertionError("取得しない")))
    assert o["from_cache"] is True
    assert datetime.fromisoformat(o["stock_checked_at"]) == fetched and datetime.fromisoformat(o["price_observed_at"]) == fetched
    assert o["fetched_at"] == o["stock_checked_at"] and o["parsed_at"] == NOW.isoformat(timespec="seconds")     # 解析の時刻は別に持つ
    h = ro.to_history_observation(o)
    assert h["observed_at"] == fetched.isoformat(timespec="seconds")          # 履歴の観測時刻も取得した時刻（現在時刻ではない）


def test_キャッシュの鮮度は_再解析しても延びない():
    fetched = NOW - timedelta(minutes=25)
    later = NOW + timedelta(minutes=20)
    o1 = crs.collect(CAT, None, NOW, ledger("s1"), cache_get=lambda u: (page(), fetched.timestamp()))[0][0]
    o2 = crs.collect(CAT, None, later, ledger("s1"), cache_get=lambda u: (page(), fetched.timestamp()))[0][0]
    assert o1["stock_checked_at"] == o2["stock_checked_at"] and o1["parsed_at"] != o2["parsed_at"]


def test_直接取得は取得した時刻を記録する():
    got = NOW + timedelta(seconds=40)
    o = _collect(lambda u: None, clock=lambda: got)
    assert o["from_cache"] is False and datetime.fromisoformat(o["stock_checked_at"]) == got


def test_取得時刻が無い_未来のキャッシュは採らず_現在時刻で補わない():
    for bad in (None, "x", (NOW + timedelta(hours=2)).timestamp()):
        called = []
        o = _collect(lambda u, b=bad: (page(), b), fetch=lambda u: called.append(u) or (None, "site_blocked"))
        assert called and o["attempt_ok"] is False                                # キャッシュを使わず取得し直した。失敗は観測にしない


def test_同じ取得結果は連続確認の2回分に数えない():
    fetched = NOW - timedelta(minutes=10)
    o = _collect(lambda u: (page(), fetched.timestamp()))
    h = sh.empty()
    sh.apply(h, [ro.to_history_observation(o)], now=NOW)
    first = dict(h["entries"]["retail:p:s1"])
    sh.apply(h, [ro.to_history_observation(o)], now=NOW + timedelta(minutes=5))     # 同じ取得結果を別の実行で再利用した
    assert h["entries"]["retail:p:s1"]["last_checked_at"] == first["last_checked_at"]   # 時刻が進まない＝2回目の確認として扱わない


def test_日付しかない過去データに時刻を補わない():
    assert sh._dt("2026-12-16") is None                                          # 日付だけは時刻つきとして読まない
    h = sh.empty()
    sh.apply(h, [{"key": "k", "state": ac.IN_STOCK if False else "IN_STOCK", "observed_at": "2026-12-16", "product_id": "p"}], now=NOW)
    assert "k" not in h["entries"]


def test_公式の再確認も_キャッシュ再利用なら元の取得時刻を記録する(monkeypatch):
    import time

    import recheck_official as ro_
    from src.collectors import run_cache
    old = time.time() - 1500                                      # 25分前に取得した本文
    monkeypatch.setattr(run_cache, "get", lambda url, **k: ("<html>cached</html>", old))
    monkeypatch.setattr(ro_, "_fetch_uncached", lambda url: pytest.fail("再取得してはいけない"))
    body, why = ro_._fetch("https://s1.example/p")
    assert body == "<html>cached</html>" and ro_.FETCHED_AT["https://s1.example/p"] == old      # 取得時刻は元のまま


def test_公式の再確認で直接取得したら_実際の取得時刻を記録する(monkeypatch):
    import time

    import recheck_official as ro_
    from src.collectors import run_cache
    monkeypatch.setattr(run_cache, "get", lambda url, **k: (None, None))
    monkeypatch.setattr(ro_, "_fetch_uncached", lambda url: ("<html>new</html>", ""))
    monkeypatch.setattr(run_cache, "put", lambda *a, **k: True)
    t0 = time.time()
    ro_._fetch("https://s1.example/q")
    assert t0 <= ro_.FETCHED_AT["https://s1.example/q"] <= time.time()


import pytest  # noqa: E402


def test_時計のずれの許容内の未来は今に丸める_許容を超えると採らない():
    """未来の取得時刻の許容は5分（時計のずれ）。許容内でも「いまより新しい確認時刻」にはならず、超えるものは採らない。"""
    assert crs.CLOCK_SKEW.total_seconds() == 300
    for offset, adopted in ((120, True), (299, True), (301, False), (3600, False)):
        called = []
        o = _collect(lambda u, off=offset: (page(), NOW.timestamp() + off),
                     fetch=lambda u: called.append(u) or (None, "site_blocked"))
        if adopted:
            assert not called and o["from_cache"] is True
            assert datetime.fromisoformat(o["fetched_at"]) == NOW and datetime.fromisoformat(o["stock_checked_at"]) == NOW
        else:
            assert called and o["attempt_ok"] is False                           # キャッシュを採らず取り直した
