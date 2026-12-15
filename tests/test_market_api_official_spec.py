# -*- coding: utf-8 -*-
"""Yahoo!ショッピング v3 / 楽天市場 IchibaItem/Search の公式レスポンス形式に基づくモックテスト。

認証情報・本番APIは使わない。サンプルは公式仕様ページの項目名（Yahoo: inStock・shipping.code・point.*・priceLabel、
楽天: availability・postageFlag・taxFlag・pointRate）に合わせて作った合成データ。
"""
import urllib.parse

import pytest

from src.collectors.api import api_runtime as rt
from src.collectors.api import market_apis as ma


def _yahoo_hit(**over):
    h = {"name": "Nintendo Switch 2 本体", "price": 59980, "inStock": True, "condition": "new", "janCode": "4902370553927",
         "seller": {"name": "テスト店"}, "url": "https://store.shopping.yahoo.co.jp/x/a.html",
         "shipping": {"code": 2, "name": "送料無料"},
         "point": {"amount": 0, "times": 0, "bonusAmount": 0, "bonusTimes": 0, "premiumAmount": 0, "premiumBonusAmount": 0,
                   "lyLimitedBonusAmount": 599, "lyLimitedPremiumBonusAmount": 0},
         "priceLabel": {"taxable": True, "defaultPrice": 59980, "fixedPrice": 59980}}
    h.update(over)
    return h


# ── Yahoo ──
def test_yahoo_在庫はinStockで読み_availabilityという項目は見ない():
    assert ma.parse_yahoo_item(_yahoo_hit(inStock=True))["availability"] == "in_stock"
    assert ma.parse_yahoo_item(_yahoo_hit(inStock=False))["availability"] == "out_of_stock"
    h = _yahoo_hit(); del h["inStock"]; h["availability"] = "in_stock"   # 公式に無い項目は読まない
    assert ma.parse_yahoo_item(h)["availability"] == "unknown"           # 在庫なしにも在庫ありにもしない


def test_yahoo_shipping_codeは送料条件のコード_不明を0円にしない():
    f = lambda c: ma.parse_yahoo_item(_yahoo_hit(shipping={"code": c}))  # noqa: E731
    assert (f(2)["shipping_status"], f(2)["shipping"]) == ("free", 0)
    assert (f(3)["shipping_status"], f(3)["shipping"]) == ("conditional_free", None)
    assert (f(1)["shipping_status"], f(1)["shipping"]) == ("unknown", None)
    h = _yahoo_hit(); del h["shipping"]
    assert ma.parse_yahoo_item(h)["shipping"] is None
    assert f(3)["shipping_code"] == 3          # 以前は code をそのまま「送料」に入れていた（1円・2円・3円と誤読）


def test_yahoo_ポイントは固定0の旧項目でなくlyLimitedを参考値にし_現金に足さない():
    it = ma.parse_yahoo_item(_yahoo_hit())
    assert it["points"] == 599 and it["points_detail"]["amount"] == 0 and it["points_detail"]["lyLimitedBonusAmount"] == 599
    zero = ma.parse_yahoo_item(_yahoo_hit(point={"amount": 0, "bonusAmount": 0}))
    assert zero["points"] is None              # 0 固定を「ポイント0」として確定扱いにしない
    assert it["listed_price"] == 59980         # 価格にポイントを混ぜない


def test_yahoo_税抜価格と新品中古を区別する():
    it = ma.parse_yahoo_item(_yahoo_hit(priceLabel={"taxable": False}, condition="used"))
    assert it["price_tax_included"] is False and it["condition"] == "used" and it["condition_known"] is True
    assert ma.parse_yahoo_item(_yahoo_hit(priceLabel={}))["price_tax_included"] is None


@pytest.fixture
def cap(monkeypatch):
    seen = {}

    def fake_http(url, headers=None):
        seen["url"], seen["headers"] = url, headers
        return seen.get("resp") or {"status": 200, "data": {}, "retry_after": None, "exc": None}
    monkeypatch.setattr(ma, "_http", fake_http)
    return seen


def test_yahoo_検索は新品を指定しJANがあればjan_codeで引く(monkeypatch, cap):
    monkeypatch.setenv("YAHOO_SHOPPING_APP_ID", "test-id")
    cap["resp"] = {"status": 200, "data": {"hits": [_yahoo_hit()]}, "retry_after": None, "exc": None}
    items = ma.yahoo_fetch_items("Switch 2", jan="4902370553927")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(cap["url"]).query)
    assert q["condition"] == ["new"] and q["jan_code"] == ["4902370553927"] and "query" not in q
    assert items[0]["availability"] == "in_stock"


def test_yahoo_出品0件は空リスト_APIエラーはNoneで区別する(monkeypatch, cap):
    monkeypatch.setenv("YAHOO_SHOPPING_APP_ID", "test-id")
    cap["resp"] = {"status": 200, "data": {"totalResultsReturned": 0, "hits": []}, "retry_after": None, "exc": None}
    assert ma.yahoo_fetch_items("x") == []
    h = rt.HealthTracker("yahoo")
    cap["resp"] = {"status": 403, "data": None, "retry_after": None, "exc": None}
    assert ma.yahoo_fetch_items("x", health=h) is None
    assert h.errors and h.errors[0]["kind"] == "permanent_403"   # 403 を在庫なし・0円にしない


def test_yahoo_認証情報が無ければ呼ばない(monkeypatch, cap):
    monkeypatch.delenv("YAHOO_SHOPPING_APP_ID", raising=False)
    assert ma.yahoo_fetch_items("x") is None and "url" not in cap


# ── 楽天 ──
def _rk(**over):
    d = {"itemName": "Nintendo Switch 2 本体", "itemPrice": 59980, "itemCode": "shop:1", "availability": 1, "taxFlag": 0,
         "postageFlag": 0, "pointRate": 5, "pointRateStartTime": "2026-12-01 00:00", "shopName": "テスト楽天店",
         "itemUrl": "https://item.rakuten.co.jp/shop/1/"}
    d.update(over)
    return d


def test_楽天_送料込みだけ0円_送料別は不明():
    assert (lambda x: (x["shipping"], x["shipping_status"]))(ma.parse_rakuten_item(_rk(postageFlag=0))) == (0, "free")
    sep = ma.parse_rakuten_item(_rk(postageFlag=1))
    assert (sep["shipping"], sep["shipping_status"]) == (None, "separate")
    assert ma.parse_rakuten_item({"itemName": "x", "itemPrice": 1})["shipping_status"] == "unknown"


def test_楽天_pointRateは倍率でポイント数ではない_在庫と税の区別():
    it = ma.parse_rakuten_item(_rk(availability=0, taxFlag=1))
    assert it["points"] is None and it["point_rate"] == 5
    assert it["availability"] == "out_of_stock" and it["price_tax_included"] is False
    assert ma.parse_rakuten_item(_rk(availability=None))["availability"] == "unknown"
    assert ma.parse_rakuten_item(_rk())["condition_known"] is False   # 新品/中古を絞る項目が無い


def test_楽天_現行エンドポイントでapplicationIdとaccessKeyの両方が要る(monkeypatch, cap):
    assert ma.RAKUTEN_ENDPOINT.startswith("https://openapi.rakuten.co.jp/ichibams/api/IchibaItem/Search/")
    monkeypatch.setenv("RAKUTEN_APP_ID", "app")
    monkeypatch.delenv("RAKUTEN_ACCESS_KEY", raising=False)
    assert ma.rakuten_fetch_items("switch") is None and "url" not in cap     # 片方だけでは呼ばない
    assert rt.is_configured("rakuten") is False
    monkeypatch.setenv("RAKUTEN_ACCESS_KEY", "key")
    cap["resp"] = {"status": 200, "data": {"Items": [_rk()]}, "retry_after": None, "exc": None}
    items = ma.rakuten_fetch_items("switch")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(cap["url"]).query)
    assert q["applicationId"] == ["app"] and q["accessKey"] == ["key"] and cap["headers"] is None
    assert items[0]["shipping_status"] == "free" and rt.is_configured("rakuten") is True


def test_楽天_Refererは許可ドメインを設定したときだけ付ける(monkeypatch, cap):
    monkeypatch.setenv("RAKUTEN_APP_ID", "a"); monkeypatch.setenv("RAKUTEN_ACCESS_KEY", "k")
    monkeypatch.setenv("RAKUTEN_REFERER", "https://example.invalid/")
    cap["resp"] = {"status": 200, "data": {"Items": []}, "retry_after": None, "exc": None}
    assert ma.rakuten_fetch_items("x") == [] and cap["headers"] == {"Referer": "https://example.invalid/"}


# ── 収集の入口（collect_api_prices）──
def test_入口_中古_在庫なし_税抜は参考相場に入れず_送料不明は利益確定の材料にしない(monkeypatch):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("cap", Path(__file__).resolve().parent.parent / "scripts" / "collect_api_prices.py")
    cap = importlib.util.module_from_spec(spec); spec.loader.exec_module(cap)
    monkeypatch.setenv("YAHOO_SHOPPING_APP_ID", "t")
    items = [ma.parse_yahoo_item(_yahoo_hit()),
             ma.parse_yahoo_item(_yahoo_hit(condition="used", price=30000)),
             ma.parse_yahoo_item(_yahoo_hit(inStock=False, price=1)),
             ma.parse_yahoo_item(_yahoo_hit(shipping={"code": 1}, price=61000))]
    monkeypatch.setitem(ma.FETCHERS, "yahoo", lambda kw, **k: [dict(i) for i in items])
    from src.market.product_identity_resolver import ProductIdentityResolver
    prods = {"prod_switch2": {"name": "Nintendo Switch 2 本体", "keywords": ["Switch 2"], "jan_code": "4902370553927"}}
    res = cap.collect_for_api("yahoo", prods, ProductIdentityResolver(prods), ["prod_switch2"], True)
    obs = res["observations"]
    prices = sorted(o["price"] for o in obs)
    assert 30000 not in prices and 1 not in prices           # 中古・在庫なしは入らない
    by = {o["price"]: o for o in obs}
    assert by[59980]["profit_cost_complete"] is True and by[59980]["points_reference"] == 599
    assert by[61000]["profit_cost_complete"] is False and by[61000]["shipping_jpy"] is None
    assert all(o["price_role"] == "buy" and "shop_sale" in o["price_type"] for o in obs)   # 仕入れ側の出品価格のまま
