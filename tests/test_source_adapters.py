# -*- coding: utf-8 -*-
"""情報源アダプター（合成レスポンス。ネットワークなし）。未承認の取得元は通信しない・認証情報を出さない・ブロックを在庫切れにしない。"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from src.market.sources import base, rakuten, tcgdex, wikidata

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)
EMPTY = {"schema": "publication_ledger/1", "sources": []}


def _ledger(sid, **kw):
    e = {"source_id": sid, "official_domains": ["x.example"], "fetch_allowed": True, "internal_use_allowed": True, "storage_allowed": True,
         "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [], "evidence_urls": ["https://x.example/terms"],
         "verified_at": "2026-12-01T00:00:00+09:00", "expires_at": "2099-01-01T00:00:00+09:00", "approval_status": "approved"}
    e.update(kw)
    return {"schema": "publication_ledger/1", "sources": [e]}


def _get(status, body=""):
    calls = []

    def f(url, headers):
        calls.append((url, headers))
        return status, body
    f.calls = calls
    return f


OKROBOTS, NOWAIT = (lambda u: ""), (lambda u, s: 0.0)


def test_台帳が承認していない取得元は通信しない():
    for led in (None, EMPTY, _ledger("other"), _ledger("tcgdex", approval_status="pending"), _ledger("tcgdex", expires_at="2026-01-01T00:00:00+09:00")):
        g = _get(200, "[]")
        with pytest.raises(base.SourceNotApproved):
            base.guarded_get(tcgdex.sets_url(), source_id="tcgdex", ledger=led, now=NOW, http_get=g, robots_check=OKROBOTS, wait=NOWAIT)
        assert g.calls == []


def test_承認されていても_robots拒否と401_403_429は止める_データなしにしない():
    led = _ledger("tcgdex")
    g = _get(200, "[]")
    with pytest.raises(base.SourceBlocked) as e:
        base.guarded_get(tcgdex.sets_url(), source_id="tcgdex", ledger=led, now=NOW, http_get=g, robots_check=lambda u: "robots_disallowed", wait=NOWAIT)
    assert e.value.reason == "robots_disallowed" and g.calls == []
    for st, why in ((401, "http_401"), (403, "http_403"), (429, "rate_limited_429"), (500, "http_500")):
        with pytest.raises(base.SourceBlocked) as e:
            base.guarded_get(tcgdex.sets_url(), source_id="tcgdex", ledger=led, now=NOW, http_get=_get(st), robots_check=OKROBOTS, wait=NOWAIT)
        assert e.value.reason == why
    assert base.guarded_get(tcgdex.sets_url(), source_id="tcgdex", ledger=led, now=NOW, http_get=_get(200, "[]"), robots_check=OKROBOTS, wait=NOWAIT) == "[]"


SETS = json.dumps([{"id": "SV9", "name": "テラスタルフェスex", "logo": "https://assets.tcgdex.net/x/logo", "symbol": "https://assets.tcgdex.net/x/symbol",
                    "cardCount": {"total": 120, "official": 100}}, {"id": "", "name": "不正"}, {"name": "idなし"}])
ONE = json.dumps({"id": "SV9", "name": "テラスタルフェスex", "releaseDate": "2025-12-01", "serie": {"id": "sv", "name": "スカーレット&バイオレット"},
                  "cardCount": {"total": 120, "official": 100}, "logo": "https://x/logo", "description": "説明文は取らない", "cards": [{"image": "https://x/a.png"}]})


def test_tcgdex_識別用メタデータだけを取り_画像_ロゴ_説明文は捨てる():
    s = tcgdex.parse_sets(SETS)
    assert s == [{"set_id": "SV9", "name": "テラスタルフェスex", "serie_id": "", "serie_name": "", "release_date": "", "card_count": {"total": 120, "official": 100},
                  "language": "ja", "source_id": "tcgdex"}]
    one = tcgdex.parse_set(ONE)
    assert one["release_date"] == "2025-12-01" and one["serie_id"] == "sv"
    t = json.dumps([s, one], ensure_ascii=False)
    assert "logo" not in t and "symbol" not in t and "説明文" not in t and "png" not in t and "http" not in t
    assert tcgdex.parse_sets("壊れた") == [] and tcgdex.parse_set("壊れた") is None and tcgdex.parse_sets("{}") == []
    with pytest.raises(ValueError):
        tcgdex.set_url("../x")


WD = json.dumps({"results": {"bindings": [
    {"item": {"value": "http://www.wikidata.org/entity/Q123"}, "itemLabel": {"value": "iPhone 17"}, "makerLabel": {"value": "Apple"}, "released": {"value": "2025-09-19T00:00:00Z"}},
    {"item": {"value": "http://www.wikidata.org/entity/Q999"}, "itemLabel": {"value": "Q999"}},
    {"item": {"value": "bad"}, "itemLabel": {"value": "x"}}]}})


def test_wikidata_名前_メーカー_発売日だけ_ラベル無し_不正な行は捨てる():
    assert wikidata.parse(WD) == [{"qid": "Q123", "name": "iPhone 17", "maker": "Apple", "released": "2025-09-19", "source_id": "wikidata"}]
    assert wikidata.parse("壊れた") == [] and wikidata.parse("{}") == []
    q = wikidata.build_query("Q22645", limit=9999)
    assert "LIMIT 500" in q and wikidata.build_url(q).startswith("https://query.wikidata.org/sparql?format=json")
    with pytest.raises(ValueError):
        wikidata.build_query("Q1; DROP")


def test_wikidata_User_Agentは連絡先が必要でブラウザを名乗らない():
    assert wikidata.user_agent_ok("PremiumMonitor/1.0 (https://example.invalid/contact)")
    assert not wikidata.user_agent_ok("PremiumMonitor/1.0") and not wikidata.user_agent_ok("Mozilla/5.0 (https://x)") and not wikidata.user_agent_ok("")


RK = json.dumps({"Items": [
    {"Item": {"itemName": "テスト本体 256GB", "itemPrice": 123456, "itemUrl": "https://shop.example/a", "shopName": "店A", "jan": "4900000000013", "availability": 1}},
    {"Item": {"itemName": "価格なし", "itemPrice": 0}}, {"Item": {"itemName": "文字の価格", "itemPrice": "98000", "jan": "12"}},
    {"Item": {"itemName": "不正", "itemPrice": "abc"}}, {"Item": {"itemPrice": 5000}}]})


def test_rakuten_販売の提示は状態不明_送料不明_ポイント非加算_価格0や不正は捨てる():
    o = rakuten.parse_offers(RK)
    assert [x["price"] for x in o] == [123456, 98000]
    assert all(x["item_condition"] == "unknown" and x["shipping_yen"] is None and x["points_counted"] is False for x in o)
    assert o[0]["jan"] == "4900000000013" and o[1]["jan"] == "" and o[0]["stock_state"] == "IN_STOCK" and o[1]["stock_state"] == "UNKNOWN"                      # 状態は unknown のまま（新品に補完しない。#22 の condition.normalize でも UNKNOWN になる値）


def test_rakuten_製品の識別は価格を持たない():
    p = rakuten.parse_products(RK)
    assert all("price" not in x and x["kind"] == "product_identity" for x in p) and p[0]["jan"] == "4900000000013"
    assert rakuten.parse_products("壊れた") == [] and rakuten.parse_offers("{}") == []


def test_rakuten_認証情報は環境変数から_無ければ名前だけ示し_URLから消せる(monkeypatch):
    for k in (rakuten.ENV_APP_ID, rakuten.ENV_ACCESS_KEY, rakuten.ENV_REFERER):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(base.MissingCredential) as e:
        rakuten.build_request("https://example.invalid/api", "テスト")
    assert "RAKUTEN_APPLICATION_ID" in str(e.value)
    monkeypatch.setenv(rakuten.ENV_APP_ID, "APPID-SECRET-1")
    monkeypatch.setenv(rakuten.ENV_ACCESS_KEY, "KEY-SECRET-2")
    monkeypatch.setenv(rakuten.ENV_REFERER, "https://ref.invalid/")
    url, headers = rakuten.build_request("https://example.invalid/api", "テスト", hits=999)
    assert "hits=30" in url and headers == {"Referer": "https://ref.invalid/"}
    red = rakuten.redact_url(url)
    assert "SECRET" not in red and "applicationId=REDACTED" in red and "accessKey=REDACTED" in red
    with pytest.raises(ValueError):
        rakuten.build_request("http://insecure.invalid", "x")


def test_アダプターは台帳を承認しない_承認済みの取得元は0件のまま():
    import pathlib
    from src.market import publication_guard as pg
    led = pg.load_ledger()
    assert led is None or not any(s.get("approval_status") == "approved" and s.get("source_id") in ("wikidata", "tcgdex", "rakuten_ichiba") for s in led.get("sources", []))
    src = "".join(p.read_text(encoding="utf-8") for p in pathlib.Path("src/market/sources").glob("*.py"))
    assert "approval_status" not in src.replace("台帳が承認", "")
