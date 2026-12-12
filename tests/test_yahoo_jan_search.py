"""Yahoo!ショッピング V3 itemSearch の JAN 検索（jan_code）と、ゲーム機の商品照合（モック）。

YAHOO_SHOPPING_APP_ID は GitHub Secrets・手元とも未設定のため、実データでの取得は未検証（モックだけ。実サイトでの成功ではない）。
返る価格は「販売中の出品価格」で、買取価格・成約価格ではない。401・403・429 は在庫なし・価格0円にせず None にする。
"""
from __future__ import annotations

import urllib.parse
from pathlib import Path

import pytest
import yaml

from src.collectors.api import market_apis as ma
from src.market.product_identity_resolver import ProductIdentityResolver

ROOT = Path(__file__).resolve().parent.parent
PRODUCTS = {p["id"]: p for p in yaml.safe_load((ROOT / "config" / "products.yaml").read_text(encoding="utf-8"))["products"]}
SW2, PS5 = PRODUCTS["prod_switch2"], PRODUCTS["prod_ps5_pro"]


@pytest.fixture
def captured(monkeypatch):
    calls = []

    def fake_http(url, headers=None):
        calls.append(url)
        return {"status": 200, "data": {"hits": [{"name": "Nintendo Switch 2 本体", "price": 59980, "janCode": SW2["jan_code"],
                                                   "url": "https://store.example/1", "seller": {"name": "店"}}]},
                "retry_after": None, "exc": None}
    monkeypatch.setattr(ma, "_http", fake_http)
    monkeypatch.setenv("YAHOO_SHOPPING_APP_ID", "test-app-id")
    return calls


def test_jan_search_uses_jan_code_param_without_query(captured):
    items = ma.yahoo_fetch_items("Switch 2", jan=SW2["jan_code"])
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(captured[0]).query)
    assert q["jan_code"] == [SW2["jan_code"]] and "query" not in q and q["appid"] == ["test-app-id"]
    assert items[0]["jan"] == SW2["jan_code"] and items[0]["listed_price"] == 59980


def test_keyword_search_is_unchanged_when_no_jan(captured):
    ma.yahoo_fetch_items("Switch 2")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(captured[0]).query)
    assert q["query"] == ["Switch 2"] and "jan_code" not in q


def test_unconfigured_returns_none_and_makes_no_request(monkeypatch):
    monkeypatch.delenv("YAHOO_SHOPPING_APP_ID", raising=False)
    monkeypatch.setattr(ma, "_http", lambda *a, **k: pytest.fail("未設定なのに通信した"))
    assert ma.yahoo_fetch_items("Switch 2", jan=SW2["jan_code"]) is None


@pytest.mark.parametrize("status", [401, 403, 429])
def test_access_errors_are_none_not_empty_stock_or_zero_price(monkeypatch, status):
    monkeypatch.setenv("YAHOO_SHOPPING_APP_ID", "test-app-id")
    monkeypatch.setattr(ma, "_http", lambda *a, **k: {"status": status, "data": None, "retry_after": None, "exc": None})
    assert ma.yahoo_fetch_items("Switch 2", jan=SW2["jan_code"], sleep_fn=lambda s: None) is None


def _resolver():
    return ProductIdentityResolver({
        "prod_switch2": {"name": SW2["name"], "jan_code": SW2["jan_code"], "keywords": SW2["keywords"]},
        "prod_switch2_mk": {"name": PRODUCTS["prod_switch2_mk"]["name"], "keywords": PRODUCTS["prod_switch2_mk"]["keywords"]},
        "prod_ps5_pro": {"name": PS5["name"], "jan_code": PS5["jan_code"], "model_number": PS5["model_number"],
                         "keywords": PS5.get("keywords") or []},
    })


def test_switch2_body_mario_kart_set_and_ps5_pro_stay_separate():
    r = _resolver()
    body = r.resolve(source_title="Nintendo Switch 2 本体 日本語・国内専用", jan=SW2["jan_code"], link_type="item",
                     expected_product_id="prod_switch2")
    assert body.identity_confidence == "high" and body.variant_conflict is None
    # 同じ JAN を付けた出品でも、マリオカートのセットは本体の相場に入れない
    bundle = r.resolve(source_title="Nintendo Switch 2 マリオカート ワールド セット", jan=SW2["jan_code"], link_type="item",
                       expected_product_id="prod_switch2")
    assert bundle.variant_conflict == "bundle_mismatch" and bundle.identity_confidence == "low"
    ps5 = r.resolve(source_title="PlayStation 5 Pro 本体", jan=PS5["jan_code"], link_type="item",
                    expected_product_id="prod_ps5_pro")
    assert ps5.identity_confidence == "high" and ps5.matched_product_id == "prod_ps5_pro"
    # PS5 Pro の JAN の出品を Switch 2 として受け付けない
    wrong = r.resolve(source_title="PlayStation 5 Pro 本体", jan=PS5["jan_code"], link_type="item",
                      expected_product_id="prod_switch2")
    assert wrong.matched_product_id != "prod_switch2" or wrong.identity_confidence != "high"


# ── 通常の収集コマンド（scripts/collect_api_prices.py の main）から商品マスターの JAN が渡る ──────────

def _run_main(tmp_path, monkeypatch, products, hits_by_query):
    """一時 DB の商品マスター → main()（通常の入口）→ market_apis._http（モック）。実 API・本番 DB・出力は使わない。"""
    import importlib.util
    import json
    import sqlite3
    spec = importlib.util.spec_from_file_location("collect_api_prices_ep", ROOT / "scripts" / "collect_api_prices.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    db = tmp_path / "t.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE products (id TEXT, name TEXT, brand TEXT, model_number TEXT, jan_code TEXT, keywords TEXT, is_active INT)")
    for p in products:
        c.execute("INSERT INTO products VALUES (?,?,?,?,?,?,1)", (p["id"], p["name"], p.get("brand", ""), p.get("model_number", ""),
                                                                p.get("jan_code", ""), json.dumps(p.get("keywords", []), ensure_ascii=False)))
    c.commit()
    c.close()
    monkeypatch.setattr(mod, "DB", db)
    monkeypatch.setattr(mod, "OUT", tmp_path / "out")
    monkeypatch.setenv("API_TARGET", "all")
    monkeypatch.setenv("API_DRY_RUN", "true")
    monkeypatch.setenv("YAHOO_SHOPPING_APP_ID", "test-app-id")
    for k in ("RAKUTEN_APP_ID", "EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET", "EBAY_APP_ID"):
        monkeypatch.delenv(k, raising=False)
    urls = []

    def fake_http(url, headers=None):
        urls.append(url)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        key = q.get("jan_code", q.get("query", [""]))[0]
        return {"status": 200, "data": {"hits": hits_by_query.get(key, [])}, "retry_after": None, "exc": None}
    monkeypatch.setattr(ma, "_http", fake_http)
    assert mod.main() == 0
    return urls, json.loads((tmp_path / "out" / "collection.json").read_text(encoding="utf-8"))


def test_normal_collection_command_passes_the_master_jan_to_yahoo(tmp_path, monkeypatch):
    prods = [{"id": "prod_switch2", "name": SW2["name"], "jan_code": SW2["jan_code"], "keywords": SW2["keywords"]},
             {"id": "prod_nojan", "name": "JANなしの商品", "keywords": ["JANなし 商品"]}]
    hits = {SW2["jan_code"]: [
        {"name": "Nintendo Switch 2 本体 日本語・国内専用", "price": 59980, "janCode": SW2["jan_code"], "url": "https://s/1"},
        {"name": "Nintendo Switch 2 マリオカート ワールド セット", "price": 69980, "janCode": SW2["jan_code"], "url": "https://s/2"}]}
    urls, out = _run_main(tmp_path, monkeypatch, prods, hits)
    qs = [urllib.parse.parse_qs(urllib.parse.urlsplit(u).query) for u in urls]
    assert any(q.get("jan_code") == [SW2["jan_code"]] and "query" not in q for q in qs)     # JAN のある商品は jan_code で引く
    assert any(q.get("query") == ["JANなし 商品"] and "jan_code" not in q for q in qs)       # JAN の無い商品はキーワード
    y = out["results"]["yahoo"]
    assert y["status"] == "collected" and y["dry_run"] is True
    titles = [o["extracted_title"] for o in y["observations"] if o["product_id"] == "prod_switch2"]
    assert titles == ["Nintendo Switch 2 本体 日本語・国内専用"] and y["health"]["rejected"] == 1   # セットは本体の相場に入れない
    assert all(o["price_type"] == "shop_sale_price" for o in y["observations"])              # 販売中の価格。買取・成約ではない
    assert out["results"]["rakuten"]["status"] == "NOT_CONFIGURED"


def test_normal_collection_command_without_app_id_makes_no_request_and_records_not_configured(tmp_path, monkeypatch):
    import json
    urls, out = _run_main(tmp_path, monkeypatch, [{"id": "prod_switch2", "name": SW2["name"], "jan_code": SW2["jan_code"]}], {})
    monkeypatch.delenv("YAHOO_SHOPPING_APP_ID")
    monkeypatch.setattr(ma, "_http", lambda *a, **k: pytest.fail("未設定なのに通信した"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("collect_api_prices_ep2", ROOT / "scripts" / "collect_api_prices.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "DB", tmp_path / "t.db")
    monkeypatch.setattr(mod, "OUT", tmp_path / "out2")
    assert mod.main() == 0
    assert json.loads((tmp_path / "out2" / "collection.json").read_text(encoding="utf-8"))["results"]["yahoo"]["status"] == "NOT_CONFIGURED"
