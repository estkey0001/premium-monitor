# -*- coding: utf-8 -*-
"""Yahoo!ショッピング v3 / 楽天市場 IchibaItem/Search の公式レスポンス形式に基づくモックテスト。

認証情報・本番APIは使わない。サンプルは公式仕様ページの項目名（Yahoo: inStock・shipping.code・point.*・priceLabel、
楽天: availability・postageFlag・taxFlag・pointRate）に合わせて作った合成データ。
"""
import json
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


# ── 取引可能な確定価格への昇格条件・認証情報の非出力 ──
def _ready(**kw):
    base = {"shipping_status": "free", "shipping": 0, "price_tax_included": True, "availability": "in_stock",
            "condition": "new", "condition_known": True, "sales_terms_known": True}
    base.update(kw)
    return ma.trade_readiness(base)


def test_送料の判定と費用の充足と確定価格は別の判定():
    ok = _ready()
    assert ok["shipping_known"] and ok["profit_cost_complete"] and ok["trade_confirmed"] and ok["trade_blockers"] == []
    # 送料無料でも、販売条件が未確認なら費用はそろっても確定価格にしない
    assert _ready(sales_terms_known=False)["profit_cost_complete"] is True
    assert _ready(sales_terms_known=False)["trade_confirmed"] is False
    # 送料不明・条件付き・送料別は送料の判定が不明
    for st in ("unknown", "conditional_free", "separate"):
        r = _ready(shipping_status=st, shipping=None)
        assert r["shipping_known"] is False and r["profit_cost_complete"] is False and "shipping_unknown" in r["trade_blockers"]


@pytest.mark.parametrize("kw,blocker", [
    ({"availability": "unknown"}, "stock_unknown"), ({"availability": "out_of_stock"}, "out_of_stock"),
    ({"price_tax_included": None}, "tax_unknown"), ({"price_tax_included": False}, "price_tax_excluded"),
    ({"condition": "", "condition_known": False}, "condition_unknown"), ({"condition": "used"}, "not_new"),
    ({"sales_terms_known": False}, "sales_terms_unverified"),
])
def test_在庫_税_状態_販売条件のどれかが不明なら確定価格にしない(kw, blocker):
    r = _ready(**kw)
    assert r["trade_confirmed"] is False and blocker in r["trade_blockers"]


def test_楽天は商品名に中古の語が無くても新品と確定しない():
    it = ma.parse_rakuten_item({"itemName": "Nintendo Switch 2 本体", "itemPrice": 59980, "postageFlag": 0,
                                "taxFlag": 0, "availability": 1})
    assert it["condition"] == "" and it["condition_known"] is False
    r = ma.trade_readiness(it)
    assert r["shipping_known"] and r["profit_cost_complete"]            # 送料・税は確認できた
    assert r["trade_confirmed"] is False and "condition_unknown" in r["trade_blockers"]


def test_公式のAPIの出品は販売条件を確認できないため現状は確定価格にならない():
    y = ma.parse_yahoo_item(_yahoo_hit())
    assert y["condition_known"] is True
    r = ma.trade_readiness(y)
    assert r["profit_cost_complete"] is True and r["trade_confirmed"] is False
    assert r["trade_blockers"] == ["sales_terms_unverified"]


def test_認証情報はURL_例外_ヘルス_ログ_出力に出ない(monkeypatch, caplog):
    secret_id, secret_key = "APPID-SECRET-1234", "ACCESSKEY-SECRET-5678"
    monkeypatch.setenv("RAKUTEN_APP_ID", secret_id); monkeypatch.setenv("RAKUTEN_ACCESS_KEY", secret_key)
    monkeypatch.setenv("YAHOO_SHOPPING_APP_ID", "YAHOO-SECRET-9999")
    from src.collectors.api.api_runtime import HealthTracker
    h = HealthTracker("rakuten")
    boom = RuntimeError(f"failed https://x/?applicationId={secret_id}&accessKey={secret_key}")
    monkeypatch.setattr(ma, "_http", lambda url, headers=None: {"status": 403, "data": None, "retry_after": None, "exc": boom})
    assert ma.rakuten_fetch_items("x", health=h, sleep_fn=lambda s: None) is None
    blob = json.dumps(h.as_dict(), ensure_ascii=False, default=str)
    for v in (secret_id, secret_key, "YAHOO-SECRET-9999"):
        assert v not in blob
    red = ma.redact_secrets(f"u?applicationId={secret_id}&accessKey={secret_key}&appid=YAHOO-SECRET-9999 {secret_key}")
    assert secret_id not in red and secret_key not in red and "YAHOO-SECRET-9999" not in red


def test_入口_確定価格でなければMainに昇格しない(monkeypatch):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("cap2", Path(__file__).resolve().parent.parent / "scripts" / "collect_api_prices.py")
    cap = importlib.util.module_from_spec(spec); spec.loader.exec_module(cap)
    monkeypatch.setenv("YAHOO_SHOPPING_APP_ID", "t")
    monkeypatch.setitem(ma.FETCHERS, "yahoo", lambda kw, **k: [ma.parse_yahoo_item(_yahoo_hit())])
    from src.market.product_identity_resolver import ProductIdentityResolver
    prods = {"prod_switch2": {"name": "Nintendo Switch 2 本体", "keywords": ["Switch 2"], "jan_code": "4902370553927"}}
    res = cap.collect_for_api("yahoo", prods, ProductIdentityResolver(prods), ["prod_switch2"], True)
    o = res["observations"][0]
    assert o["profit_cost_complete"] is True and o["trade_confirmed"] is False
    assert res["health"]["main_eligible"] == 0


# ── eBay（海外の成約価格）は販売店の購入条件の影響を受けない ──
def _cap():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("cap3", Path(__file__).resolve().parent.parent / "scripts" / "collect_api_prices.py")
    cap = importlib.util.module_from_spec(spec); spec.loader.exec_module(cap)
    return cap


def test_eBayは販売店の購入条件に左右されず_従来どおりのゲートで昇格する(monkeypatch):
    cap = _cap()
    monkeypatch.setenv("EBAY_APP_ID", "t")
    ebay_items = [{"title": "Nintendo Switch 2 本体", "url": "https://www.ebay.com/itm/1", "currency": "USD",
                   "listing_price_original": 400.0, "shipping_original": 20.0, "condition": "used", "jan": "4902370553927"}]
    monkeypatch.setitem(ma.FETCHERS, "ebay", lambda kw, **k: [dict(i) for i in ebay_items])
    monkeypatch.setattr(ma, "load_fx_rate", lambda cur: {"rate": 150.0, "source": "t", "observed_at": "2026-12-15"})
    from src.market.product_identity_resolver import ProductIdentityResolver
    prods = {"prod_switch2": {"name": "Nintendo Switch 2 本体", "keywords": ["Switch 2"], "jan_code": "4902370553927"}}
    monkeypatch.setattr(cap, "is_main_promotable", lambda obs: True)           # eBay の従来のゲートは通る前提
    res = cap.collect_for_api("ebay", prods, ProductIdentityResolver(prods), ["prod_switch2"], True)
    obs = res["observations"]
    assert len(obs) == 1 and obs[0]["price_role"] == "sell" and obs[0]["price_kind"] == "overseas_sold"
    assert "trade_confirmed" not in obs[0] and "trade_blockers" not in obs[0]    # 販売店向けの項目を付けない
    assert res["health"]["main_eligible"] == 1                                    # 従来どおり昇格できる（止まらない）


def test_楽天Yahooは確定価格でなければ昇格しない_eBayと別判定(monkeypatch):
    cap = _cap()
    assert cap._promotion_conditions_met("ebay", {}) is True
    assert cap._promotion_conditions_met("yahoo", {"trade_confirmed": False}) is False
    assert cap._promotion_conditions_met("rakuten", {"trade_confirmed": True}) is True


# ── 認証情報が URL・例外・ログ・出力に残らない ──
def test_HTTPエラーとURLエラーの例外に認証情報が残らない(monkeypatch, caplog):
    import urllib.error, logging
    secret = "SECRETKEY123456"
    monkeypatch.setenv("RAKUTEN_ACCESS_KEY", secret)
    url = f"https://api.example/x?accessKey={secret}&applicationId={secret}&appid={secret}"
    def boom(req, timeout=None):
        raise urllib.error.URLError(f"failed {url}")
    monkeypatch.setattr(ma.urllib.request, "urlopen", boom)
    caplog.set_level(logging.DEBUG)
    r = ma._http(url)
    assert secret not in str(r["exc"]) and secret not in repr(r)
    def boom2(req, timeout=None):
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
    monkeypatch.setattr(ma.urllib.request, "urlopen", boom2)
    r2 = ma._http(url)
    assert r2["status"] == 403 and secret not in str(r2["exc"]) and secret not in caplog.text
