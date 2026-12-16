# -*- coding: utf-8 -*-
"""前回の公開履歴を、いまの公開許可で評価し直す（許可が失効した行・価格・URL・再入荷イベントを残さない）。"""
import json
from datetime import datetime, timedelta, timezone

import pytest

import scripts.update_stock_history as ush
from src.market import publication_guard as pg
from src.market import public_history as ph
from src.market import stock_history as sh

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=JST)
STORE = "nikon_direct"
URL = "https://shop.example/item/1"
PRICE = 987654


def entry(**kw):
    e = {"source_id": STORE, "official_domains": ["shop.example"], "fetch_allowed": True, "internal_use_allowed": True,
         "storage_allowed": True, "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [],
         "evidence_urls": ["https://shop.example/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
         "expires_at": "2099-01-01T00:00:00+09:00", "approval_status": "approved"}
    e.update(kw)
    return e


def led(*e):
    return {"schema": "publication_ledger/1", "sources": list(e)}


ALL = entry(price_republish_allowed=True, stock_publish_allowed=True, evidence_url_publish_allowed=True)


def prior_history():
    """全部許可されていた前回の公開履歴（在庫切れ → 在庫あり = 再入荷イベント付き）。"""
    h = sh.empty()
    for st, at in (("OUT_OF_STOCK", NOW - timedelta(hours=5)), ("IN_STOCK", NOW - timedelta(hours=1))):
        o = {"key": "retail:p:" + STORE, "product_id": "p", "product_name": "商品", "store": "店", "store_id": STORE,
             "source_type": "retail_store", "state": st, "observed_at": at.isoformat(), "price": PRICE,
             "price_observed_at": at.isoformat(), "url": URL, "source_url": URL, "purchase_limit": "1点まで", "condition": "新品",
             "shipping_jpy": 800}
        pub = pg.public_row(o, led(ALL), STORE, NOW)
        sh.apply(h, [pub], now=NOW)
    # 公式・TCG の行（この台帳の対象外）
    sh.apply(h, [{"key": "official:x", "product_id": "x", "source_type": "official_store", "state": "IN_STOCK",
                  "observed_at": (NOW - timedelta(hours=1)).isoformat()}], now=NOW)
    return h


def text(h):
    return json.dumps(h, ensure_ascii=False)


def test_前提_全許可なら価格_URL_イベントが残る():
    h = ph.reevaluate(prior_history(), led(ALL), NOW)
    t = text(h)
    assert str(PRICE) in t and URL in t and any(e["kind"] == "RESTOCK" for e in h["events"])


@pytest.mark.parametrize("name,ent,has_price,has_url,has_row", [
    ("価格公開が失効", entry(stock_publish_allowed=True, evidence_url_publish_allowed=True), False, True, True),
    ("URL公開が失効", entry(price_republish_allowed=True, stock_publish_allowed=True), True, False, True),
    ("在庫公開が失効（価格だけ残る許可）", entry(price_republish_allowed=True, evidence_url_publish_allowed=True), False, False, False),
    ("すべて公開禁止（内部保存のみ）", entry(), False, False, False),
    ("保存許可が失効", entry(price_republish_allowed=True, stock_publish_allowed=True, evidence_url_publish_allowed=True,
                      storage_allowed=False), False, False, False),
    ("承認取消", entry(price_republish_allowed=True, stock_publish_allowed=True, approval_status="revoked"), False, False, False),
    ("期限切れ", entry(price_republish_allowed=True, stock_publish_allowed=True, expires_at="2026-01-01T00:00:00+09:00"),
     False, False, False),
])
def test_前回の許可が失効した行は評価し直される(name, ent, has_price, has_url, has_row):
    h = ph.reevaluate(prior_history(), led(ent), NOW)
    t = text(h)
    assert (str(PRICE) in t) == has_price and ("shipping_jpy" in t) == has_price, name
    assert (URL in t) == has_url, name
    assert ("retail:p:" + STORE in t) == has_row, name
    assert (any(e.get("source") == "retail_store" for e in h["events"])) == has_row, name     # 過去の再入荷イベントも同じ
    assert "official:x" in h["entries"]                                                    # 対象外の行は触らない
    if not has_row:
        assert "商品" not in t and "1点まで" not in t and "新品" not in t


def test_台帳から取得元が削除されたら行もイベントも消える():
    for ledger in (led(), None, led(entry(source_id="other_store"))):
        h = ph.reevaluate(prior_history(), ledger, NOW)
        assert "retail:p:" + STORE not in h["entries"] and not [e for e in h["events"] if e.get("source") == "retail_store"]


def test_店舗を特定できない行は公開しない():
    h = prior_history()
    h["entries"]["retail:p:" + STORE].pop("store_id")
    out = ph.reevaluate(h, led(ALL), NOW)
    assert "retail:p:" + STORE not in out["entries"]


def test_元の履歴は書き換えない():
    h = prior_history()
    before = text(h)
    ph.reevaluate(h, led(), NOW)
    assert text(h) == before


@pytest.mark.parametrize("obs_state", ["なし（観測0件）", "取得失敗（観測に入らない）"])
def test_main_観測が無い実行でも公開履歴は評価し直される(tmp_path, monkeypatch, obs_state):
    out_path = tmp_path / "exports" / "stock_history.json"
    sh.save(out_path, prior_history())
    monkeypatch.setattr(ush, "OUT_PATH", out_path)
    monkeypatch.setattr(ush, "RETAIL_PRIVATE_PATH", tmp_path / "none" / "latest.json")       # 販売店の観測ファイルが無い / 取得に失敗
    monkeypatch.setattr(ush, "RETAIL_PRIVATE_HISTORY", tmp_path / "priv" / "h.json")
    monkeypatch.setattr(ush, "DB_PATH", tmp_path / "none.db")
    monkeypatch.setattr(ush, "TCG_PATH", tmp_path / "none.json")
    monkeypatch.setattr(pg, "load_ledger", lambda *a, **k: led(entry()))                    # いまは内部保存のみ
    monkeypatch.setattr(ush, "datetime", type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: NOW)}))
    ush.main()
    written = out_path.read_text(encoding="utf-8")
    assert str(PRICE) not in written and URL not in written and "retail:p:" + STORE not in written and "RESTOCK" not in written
    assert "official:x" in written                                                          # 対象外の行は残る
    assert not (tmp_path / "priv" / "h.json").exists()                                      # 内部履歴は新しく作らない（観測が無い）
