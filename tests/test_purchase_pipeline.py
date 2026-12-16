# -*- coding: utf-8 -*-
"""取得 → 識別 → 価格・在庫・条件 → 保存 → 在庫履歴 → 最安値 → 買取照合 → 経費 → 利益区分 → LP・通知候補 を1本で通す統合テスト。
通知の配信はしない（candidate は notify=False のデータだけ）。実データではなく合成のページ（保存済みの構造の抜粋を元にした）を使う。"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import collect_retail_stock as crs  # noqa: E402
from src.market import profit_classes as pc  # noqa: E402
from src.market import publication_guard as pg  # noqa: E402
from src.market import purchase_pipeline as pp  # noqa: E402
from src.market import retail_observations as ro  # noqa: E402
from src.market import stock_history as sh  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=JST)
DEFAULTS = {"shipping_jpy": 1000, "transfer_fee_jpy": 300, "transport_jpy": 500, "insurance_jpy": 0}
JAN = "4960759909947"


def page(jan=JAN, price=100000, stock="在庫あり"):
    net = round(price / 1.1)
    return (f'<p class="block-goods-price--price-text">ニコンダイレクト販売価格</p> {price:,}円 </div>'
            f'<div class="block-goods-price--net-price net-price">{net:,}円</div>'
            f'<span id="spec_goods">{jan}</span><dd id="spec_stock_msg">{stock}</dd><button type="submit">買い物かごに入れる</button>')


def ledger(*stores, republish=False):
    return {"schema": "publication_ledger/1", "sources": [
        {"source_id": s, "official_domains": [f"{s}.example"], "fetch_allowed": True, "internal_use_allowed": True,
         "storage_allowed": True, "price_republish_allowed": republish, "aggregate_publish_allowed": False, "aggregate_kinds": [],
         "evidence_urls": [f"https://{s}.example/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
         "expires_at": "2027-06-01T00:00:00+09:00", "approval_status": "approved"} for s in stores]}


def registry(*stores):
    return {s: {"channel_id": s, "condition": "new_unopened", "evidence_url": f"https://{s}.example/about", "verified_at": "2026-12-01",
                "status": "approved", "valid_days": 90, "confirmation": {"method": "human", "human_confirmed": True},
                "domains": [f"{s}.example"], "scope": {"product_ids": ["p"]}, "new_only": True, "membership_required": False}
            for s in stores}


def run(pages, sell_price=130000, sell_age_h=2, member=(), now=NOW, ledger_stores=None, prior_history=None, hours=24):
    """pages: {store: html|None}。1商品 p の購入側を全経路で通し、(結果, 履歴, 観測, 公開の行) を返す。"""
    stores = list(pages)
    catalog = {"stores": {s: {"name": s, "parser": "parse_nikon_direct"} for s in stores},
               "entries": [{"product_id": "p", "store_id": s, "url": f"https://{s}.example/p",
                            "expected_model_number": "Z8", "expected_jan": JAN} for s in stores]}
    led = ledger(*(ledger_stores or stores))
    fetch = lambda u: (pages[u.split("//")[1].split(".")[0]], "" if pages[u.split("//")[1].split(".")[0]] else "site_blocked")  # noqa: E731
    obs, status = crs.collect(catalog, fetch, now, led, cache_get=lambda u: None)
    hist = prior_history or sh.empty()
    sh.apply(hist, [h for h in (ro.to_history_observation(o) for o in obs) if h], now=now)
    rows = ro.attach_latest_attempts(list(hist["entries"].values()), obs)
    for r in rows:
        if r["store_id"] in member:
            r["membership_required"] = True
    sell = {"product_id": "p", "price": sell_price, "source_name": "買取A", "observed_at": (now - timedelta(hours=sell_age_h)).isoformat(),
            "condition": "new_unopened", "item_url": "https://a.example/i", "source_url": "https://a.example/i"}
    res = pp.evaluate_product(product_id="p", target={"model_number": "", "jan": JAN}, stock_rows=rows, sell_row=sell,
                              sell_fresh=sell_age_h <= hours, availability="", retail_ended=False, closed_domains=set(),
                              registry=registry(*stores), now=now, hours=hours,
                              ship_fn=lambda pid, url, price: {"fee": 0, "source": "test_free"}, defaults=DEFAULTS)
    return res, hist, obs, crs.public_rows(obs, led, now), status


def test_黒字_現在購入可能で候補が作られるが通知は配信されない():
    res, hist, obs, public, status = run({"s1": page(price=100000)})
    assert res["class"] == "C" and res["net_profit"] == 130000 - 100000 - 1800
    assert res["buy"]["price"] == 100000 and res["buy"]["source_url"] == "https://s1.example/p"
    cand = pp.candidate(res, "p")
    assert cand["net_profit"] == 28200 and cand["notify"] is False
    assert "retail:p:s1" in hist["entries"] and obs[0]["observed_jan"] == JAN and obs[0]["identity_status"] == "match"
    assert public == []                                                    # 公開許可なし: 公開側に行そのものを出さない


def test_赤字():
    res, *_ = run({"s1": page(price=140000)})
    assert res["class"] == "C" and res["net_state"] == "LOSS" and pp.candidate(res, "p") is None


def test_情報不足_買取価格なし():
    res, *_ = run({"s1": page()}, sell_price=None)
    assert res["class"] == "D" and pp.candidate(res, "p") is None


def test_売り切れ():
    res, *_ = run({"s1": page(stock="在庫なし")})
    assert res["class"] == "B" and "buy_ineligible:not_in_stock" in res["reasons"]       # 売り切れは条件付き（B）。現在購入可能（C）にも候補にもならない
    assert pp.candidate(res, "p") is None


def test_在庫表示なしは不明でCにならない():
    res, *_ = run({"s1": page(stock="")})
    assert res["class"] == "D"


def test_価格異常の安値は採らず_次に安い適格な店を選ぶ():
    res, *_ = run({"s1": page(price=100000), "s2": page(price=102000), "s3": page(price=104000), "s4": page(price=30000)})
    assert res["buy"]["price"] == 100000 and res["class"] == "C"


def test_会員限定の最安値は除き_次に安い店を選ぶ():
    res, *_ = run({"s1": page(price=90000), "s2": page(price=100000)}, member=("s1",))
    assert res["buy"]["price"] == 100000 and res["class"] == "C"
    res, *_ = run({"s1": page(price=90000)}, member=("s1",))
    assert res["class"] == "D" and "buy_ineligible:membership_required" in res["reasons"]


def test_異なる型番_JANの商品は価格も在庫も採らない():
    res, hist, obs, *_ = run({"s1": page(jan="4900000000000")})
    assert obs[0]["identity_status"] == "mismatch:jan" and obs[0]["price_tax_included"] is None
    assert res["class"] == "D" and not hist["entries"].get("retail:p:s1", {}).get("price")


def test_価格は24時間以内でも在庫の期限切れなら現在購入可能にしない():
    res, hist, *_ = run({"s1": page()})
    later = NOW + timedelta(hours=5)
    row = list(hist["entries"].values())[0]
    assert row["price_observed_at"] and pc.is_fresh(row["price_observed_at"], later, 24)           # 価格は有効（24時間以内）
    res2 = pp.evaluate_product(product_id="p", target={"jan": JAN}, stock_rows=[row], sell_row={
        "product_id": "p", "price": 130000, "source_name": "買取A", "observed_at": later.isoformat(), "condition": "new_unopened",
        "item_url": "https://a.example/i", "source_url": "https://a.example/i"}, sell_fresh=True, availability="", retail_ended=False,
        closed_domains=set(), registry=registry("s1"), now=later, hours=24, ship_fn=lambda *a: {"fee": 0, "source": "t"}, defaults=DEFAULTS)
    assert res2["class"] == "D" and "buy_ineligible:stock_expired" in res2["reasons"]


def test_取得失敗後に過去のIN_STOCKを復活させない():
    _res, hist, *_ = run({"s1": page()})
    later = NOW + timedelta(minutes=40)
    res, hist2, obs, *_ = run({"s1": None}, now=later, prior_history=hist)            # 次の実行は 403（取得失敗）
    assert obs[0]["attempt_ok"] is False and obs[0]["stock_checked_at"] is None
    assert hist2["entries"]["retail:p:s1"]["state"] == "IN_STOCK"                    # 履歴には過去の在庫ありが残る（履歴）
    assert res["class"] == "D" and "buy_ineligible:latest_fetch_failed" in res["reasons"]


def test_最新が不明なら過去のIN_STOCKを復活させない():
    _res, hist, *_ = run({"s1": page()})
    res, hist2, *_ = run({"s1": page(stock="")}, now=NOW + timedelta(minutes=40), prior_history=hist)
    assert hist2["entries"]["retail:p:s1"]["state"] == "UNKNOWN" and res["class"] == "D"


def test_台帳に承認の無い取得元は新しく取得しない_公開もしない():
    catalog = {"stores": {"s1": {"parser": "parse_nikon_direct"}}, "entries": [
        {"product_id": "p", "store_id": "s1", "url": "https://s1.example/p", "expected_jan": JAN}]}
    called = []
    obs, status = crs.collect(catalog, lambda u: called.append(u) or (page(), ""), NOW, None, cache_get=lambda u: None)
    assert obs == [] and called == [] and status["p@s1"] == "fetch_not_permitted"
    # キャッシュの本文も、取得・内部利用の許可が無ければ再利用しない（許可の失効後に前の本文で観測を作らない）
    cached = []
    obs, _ = crs.collect(catalog, lambda u: called.append(u) or (None, "x"), NOW, None, cache_get=lambda u: cached.append(u) or (page(), NOW.timestamp() - 60))
    assert called == [] and cached == [] and obs == []
    # 許可があれば、同じ実行で既に取った本文（キャッシュ）を再利用する（二重アクセスをしない）
    led = ledger("s1")
    obs, _ = crs.collect(catalog, lambda u: called.append(u) or (None, "x"), NOW, led, cache_get=lambda u: (page(), NOW.timestamp() - 60))
    assert called == [] and obs[0]["price_tax_included"] == 100000
    assert crs.public_rows(obs, None, NOW) == []                                     # 台帳なしは公開側に何も出ない


def test_送料込みの総額で比較する():
    res, *_ = run({"s1": page(price=95000), "s2": page(price=98000)})
    # 送料を s1=5000、s2=0 にした行で比較（purchase_eligibility は送料込み）
    a = {"key": "retail:p:s1", "price": 95000, "shipping_jpy": 5000}
    b = {"key": "retail:p:s2", "price": 98000, "shipping_jpy": 0}
    from src.market import purchase_eligibility as pe
    assert pe.landed_cost(a) == 100000 and pe.landed_cost(b) == 98000 and pe.landed_cost({"price": 1, "shipping_jpy": None}) is None


# --- 会員条件の根拠になる登録は、承認・期限・確認方法・対象・URLパス・ドメイン・除外パスをすべて検証したものだけ ---
def _eval_with_registry(entry_mutation, product_id="p", url="https://s1.example/p", member_unknown=True):
    from src.market import purchase_eligibility as pe
    reg = registry("s1")
    reg["s1"].update(entry_mutation)
    row = {"key": "retail:p:s1", "product_id": product_id, "store_id": "s1", "channel_id": "s1", "price": 100000,
           "price_observed_at": (NOW - timedelta(hours=1)).isoformat(), "last_checked_at": (NOW - timedelta(hours=1)).isoformat(),
           "state": "IN_STOCK", "condition": "new_unopened", "url": url, "source_url": url,
           "membership_required": None if member_unknown else False, "shipping_jpy": 0}
    return pe.evaluate(row, now=NOW, registry=reg, target=None)


def test_検証済みの登録なら会員登録不要の根拠になる():
    r = _eval_with_registry({})
    assert r["eligible"], r["reasons"]


@pytest.mark.parametrize("mut", [
    {"status": "proposed"},                                                          # 未承認
    {"verified_at": "2026-01-01"},                                                   # 確認日が古い（期限切れ）
    {"verified_at": "2027-06-01"},                                                   # 確認日が未来
    {"confirmation": {"method": "ai_research", "human_confirmed": False}},           # 確認方法が人でも一次情報のプログラムでもない
    {"scope": {"product_ids": ["other"]}},                                           # 別商品向けの登録
    {"domains": ["other.example"], "evidence_url": "https://other.example/about"},   # 経路のドメインと違う
    {"excluded_paths": ["/p"]},                                                      # 除外パス
    {"applicable_paths": ["/other/"]},                                               # 対象URLパス外
    {"new_only": False},                                                             # 中古・整備品を含みうる
], ids=["未承認", "期限切れ", "確認日が未来", "確認方法が不正", "別商品", "ドメイン不一致", "除外パス", "対象パス外", "新品限定でない"])
def test_検証に通らない登録は会員条件の根拠にしない_購入条件未確認のまま(mut):
    r = _eval_with_registry(mut)
    assert not r["eligible"] and "purchase_condition_unconfirmed" in r["reasons"], (mut, r["reasons"])


def test_会員条件が登録にも観測にも無いなら_商品状態が明記されていても利益確定に使わない():
    from src.market import purchase_eligibility as pe
    reg = registry("s1")
    reg["s1"]["membership_required"] = None                                          # 登録に会員条件の記載が無い
    row = {"key": "retail:p:s1", "product_id": "p", "store_id": "s1", "channel_id": "s1", "price": 100000, "shipping_jpy": 0,
           "price_observed_at": NOW.isoformat(), "last_checked_at": NOW.isoformat(), "state": "IN_STOCK",
           "condition": "new_unopened", "url": "https://s1.example/p", "source_url": "https://s1.example/p", "membership_required": None}
    r = pe.evaluate(row, now=NOW, registry=reg, target=None)
    assert not r["eligible"] and "purchase_condition_unconfirmed" in r["reasons"]    # 商品状態が新品と明記されていても省略しない


def test_観測行が会員不要と明記していれば_登録が無くても会員条件は満たす():
    r = _eval_with_registry({"status": "proposed"}, member_unknown=False)
    assert "purchase_condition_unconfirmed" not in r["reasons"]                       # 観測の値は登録とは別の根拠（商品状態は別に判定される）
