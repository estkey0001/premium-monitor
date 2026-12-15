# -*- coding: utf-8 -*-
"""利益の区分（src/market/profit_classes.py）の回帰テスト。

C 現在購入可能 / B 条件付き / E 受付終了 / D 情報不足。理論上の利益は別の見方。
"""
from datetime import datetime, timedelta, timezone

import pytest

from src.market import profit_classes as pc

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=JST)
DEFAULTS = {"shipping_jpy": 1000, "transfer_fee_jpy": 300, "transport_jpy": 500, "insurance_jpy": 0}  # 合計 1800


def ago(**kw):
    return (NOW - timedelta(**kw)).isoformat()


def stock(price=100000, state="IN_STOCK", store="公式", checked=None, observed=None, url="https://s.example/p",
          condition="new_unopened", key="official:p1:src_a", membership=False):
    row = {"product_id": "p1", "price": price, "state": state, "store": store, "source_url": url, "key": key,
           "membership_required": membership,
            "last_checked_at": checked or ago(hours=1), "price_observed_at": observed or ago(hours=1)}
    if condition is not None:
        row["condition"] = condition
    return row


def sell(price=120000, store="買取A", observed=None, url="https://a.example/i"):
    return {"product_id": "p1", "price": price, "source_name": store, "observed_at": observed or ago(hours=2),
            "condition": "new_unopened", "item_url": url, "source_url": url}


def costs(ship=0):
    return pc.build_costs(buy_shipping=ship, buy_shipping_basis="official:test", defaults=DEFAULTS)


def run(buy_rows, sell_rows, availability="", ended=False, cst=None, hours=24, closed=(), registry=None, stock_ttl=None):
    brow, now_ok = pc.pick_buy_row(buy_rows, NOW, hours, closed, registry=registry, stock_ttl_hours=stock_ttl)
    srow, s_fresh = pc.pick_sell_row(sell_rows, NOW, hours)
    return pc.classify(buy_row=brow, buy_now=now_ok, sell_row=srow, sell_fresh=s_fresh, availability=availability,
                       retail_ended=ended, costs=cst if cst is not None else costs(), now=NOW, hours=hours,
                       condition_registry=registry, closed_domains=closed)


def test_現在購入可能で純利益がプラス():
    r = run([stock(100000)], [sell(120000)])
    assert r["class"] == "C" and r["net_profit"] == 120000 - 100000 - 1800 and r["net_state"] == pc.PROFIT


def test_抽選終了かつ利益ありは理論上に残り_現在購入可能にならない():
    r = run([stock(222000, state="LOTTERY")], [sell(240000)], availability="LOTTERY_CLOSED")
    assert r["class"] == "E" and r["net_profit"] == 16200      # 利益の額は残る（理論上）が区分は受付終了
    rows = [dict(r, buy_now=False, sell_fresh=True, fresh_any=True, independent_sources=1, theoretical=r["theoretical"])]
    s = pc.summarize_hierarchy(rows)
    assert s["buy_now"] == 0 and s["net_positive"] == 0 and s["class_counts"]["E"] == 1


def test_購入価格なしは情報不足():
    r = run([], [sell()])
    assert r["class"] == "D" and "no_buy_price" in r["reasons"] and r["net_state"] == pc.NOT_COMPUTABLE


def test_在庫不明は現在購入可能にならない():
    r = run([stock(state="UNKNOWN")], [sell()])
    assert r["class"] == "D" and "stock_unknown" in r["reasons"]


def test_送料不明は計算不可で0円にしない():
    c = pc.build_costs(buy_shipping=None, buy_shipping_basis="x", defaults=DEFAULTS)
    assert c["buy_shipping"]["value"] is None and pc.costs_total(c) is None
    r = run([stock()], [sell()], cst=c)
    assert r["class"] == "D" and r["net_profit"] is None and r["net_state"] == pc.NOT_COMPUTABLE
    assert "cost_unknown:buy_shipping" in r["reasons"]


def test_経費の説明文は金額にならない():
    c = pc.build_costs(buy_shipping="送料は購入時に確認", buy_shipping_basis="text", defaults=DEFAULTS)
    assert c["buy_shipping"]["value"] is None
    c2 = pc.build_costs(buy_shipping=True, buy_shipping_basis="bool", defaults=DEFAULTS)
    assert c2["buy_shipping"]["value"] is None


def test_経費が不明なら区分も計算不可():
    c = pc.build_costs(buy_shipping=0, buy_shipping_basis="o", defaults={})
    assert pc.unknown_costs(c) == ["other_required", "outbound_shipping", "payment_fee"]
    assert run([stock()], [sell()], cst=c)["class"] == "D"


def test_鮮度切れは現在購入可能にならない():
    assert run([stock(checked=ago(hours=30))], [sell()])["class"] == "D"
    assert run([stock()], [sell(observed=ago(hours=30))])["class"] == "D"
    assert run([stock(observed=ago(hours=30))], [sell()])["class"] == "D"          # 価格の観測日時も見る


def test_鮮度の基準は設定できる():
    # 価格の期限（hours）と在庫の期限（stock_ttl。既定3時間）は別。在庫の期限を広げたときだけ C
    assert run([stock(checked=ago(hours=30), observed=ago(hours=30))], [sell(observed=ago(hours=30))], hours=48)["class"] == "D"
    assert run([stock(checked=ago(hours=30), observed=ago(hours=30))], [sell(observed=ago(hours=30))], hours=48, stock_ttl=48)["class"] == "C"


def test_古い最安値と新しい高値を混ぜない():
    """安値の行が古い → その行の日時で判定する。別の行の新しい日時を付けない。"""
    old_cheap = stock(80000, store="古い店", checked=ago(hours=100), observed=ago(hours=100))
    new_dear = stock(105000, store="新しい店")
    row, now_ok = pc.pick_buy_row([old_cheap, new_dear], NOW, 24)
    assert now_ok and row["store"] == "新しい店" and row["price"] == 105000
    v = pc.buy_view(row)
    assert v["price_observed_at"] == new_dear["price_observed_at"] and v["stock_checked_at"] == new_dear["last_checked_at"]
    # 新しい行が無ければ、古い安値の行をそのまま（古い日時のまま）返す
    row2, ok2 = pc.pick_buy_row([old_cheap], NOW, 24)
    assert not ok2 and row2["last_checked_at"] == old_cheap["last_checked_at"]


def test_古い買取最高値と新しい安値を混ぜない():
    old_high = sell(150000, store="古い買取", observed=ago(hours=200))
    new_low = sell(110000, store="新しい買取", observed=ago(hours=1))
    row, fresh = pc.pick_sell_row([old_high, new_low], NOW, 24)
    assert fresh and row["source_name"] == "新しい買取" and row["price"] == 110000
    v = pc.sell_view(row)
    assert v["observed_at"] == new_low["observed_at"] and v["store"] == "新しい買取"
    r = run([stock(100000)], [old_high, new_low])
    assert r["sell"]["price"] == 110000 and r["net_profit"] == 110000 - 100000 - 1800


def test_参考価格しかない商品は買取価格なしとして扱う():
    r = run([stock()], [])
    assert r["class"] == "D" and "no_valid_sell_price" in r["reasons"]


@pytest.mark.parametrize("sell_price,expected_state", [(101800, pc.ZERO), (100000, pc.LOSS), (110000, pc.PROFIT)])
def test_利益0円と赤字と利益あり(sell_price, expected_state):
    r = run([stock(100000)], [sell(sell_price)])
    assert r["class"] == "C" and r["net_state"] == expected_state


def test_条件付き_予約受付中は購入できる前提の利益として別にする():
    r = run([stock(100000, state="PREORDER")], [sell(130000)], availability="PREORDER_OPEN")
    assert r["class"] == "B" and r["net_profit"] == 130000 - 100000 - 1800


def test_受付終了と販売終了は区分E():
    assert run([stock()], [sell()], ended=True, closed={"s.example"})["class"] == "E"
    assert run([stock(state="SALE_ENDED")], [sell()])["class"] == "E"


def test_ポイントは現金利益に入らない():
    r = run([stock(100000)], [sell(120000)])
    assert r["points_reference"] is None and r["net_profit"] == 18200


def _item(**kw):
    base = {"class": "D", "buy_now": False, "sell_fresh": False, "sell": {}, "net_profit": None, "fresh_any": False,
            "independent_sources": 0, "theoretical": None}
    base.update(kw)
    return base


def test_集計の包含関係と理論上_条件付きの別集計():
    items = [
        _item(**{"class": "C"}, buy_now=True, sell_fresh=True, sell={"price": 1}, net_profit=35000),
        _item(**{"class": "C"}, buy_now=True, sell_fresh=True, sell={"price": 1}, net_profit=12000),
        _item(**{"class": "C"}, buy_now=True, sell_fresh=True, sell={"price": 1}, net_profit=-5),
        _item(**{"class": "C"}, buy_now=True, sell_fresh=True, sell={"price": 1}, net_profit=None),
        _item(buy_now=True),                                           # 買取なし
        _item(sell_fresh=True, sell={"price": 1}),                     # 購入できない
        _item(**{"class": "B"}, sell_fresh=True, sell={"price": 1}, net_profit=9000),
        _item(**{"class": "E"}, theoretical={"net_profit": 16200}),
    ]
    s = pc.summarize_hierarchy(items)
    assert s["net_ge_30000"] <= s["net_ge_10000"] <= s["net_positive"] <= s["net_computable"] <= s["buy_and_sell"]
    assert s["buy_and_sell"] <= min(s["buy_now"], s["valid_new_buyback"])
    assert (s["buy_now"], s["valid_new_buyback"], s["buy_and_sell"]) == (5, 6, 4)
    assert (s["net_computable"], s["net_positive"], s["net_ge_10000"], s["net_ge_30000"]) == (3, 2, 2, 1)
    assert s["theoretical_positive"] == 1 and s["conditional_positive"] == 1      # 理論・条件付きは別集計
    assert sum(s["class_counts"].values()) == s["monitored"]


def test_日付だけの観測は0時として扱う():
    assert pc.age_hours("2026-12-15", NOW) == 12.0
    assert pc.age_hours("2026-12-13", NOW) == 60.0
    assert pc.age_hours("", NOW) is None and pc.age_hours((NOW + timedelta(days=1)).isoformat(), NOW) is None


# ---- 追加: 状態の補完禁止・販売経路ごとの終了・経費の確認状況 ----------------------

@pytest.mark.parametrize("cond,reason", [
    (None, "buy_condition_unknown"), ("used", "buy_condition_mismatch:used"), ("展示品", "buy_condition_mismatch:display"),
    ("整備済み品", "buy_condition_mismatch:refurbished"), ("未使用品", "buy_condition_mismatch:unused"),
])
def test_購入側の状態が不明や新品でないものは利益商品にしない(cond, reason):
    r = run([stock(100000, condition=cond)], [sell(130000)])
    assert r["class"] == "D" and reason in r["reasons"] and r["buy"]["condition"] != "new_unopened"


def reg_entry(**kw):
    e = {"channel_id": "src_a", "condition": "new_unopened", "evidence_url": "https://s.example/about",
         "verified_at": "2026-12-01", "status": "approved", "valid_days": 90,
         "confirmation": {"method": "human", "human_confirmed": True},
         "domains": ["s.example"], "scope": {"product_ids": ["p1"]}, "new_only": True}
    e.update(kw)
    return {"src_a": e}


def test_状態は補完されず_登録された販売経路の根拠があるときだけ設定される():
    unknown = run([stock(100000, condition=None)], [sell(130000)])
    assert unknown["buy"]["condition"] == "unknown" and unknown["class"] == "D"
    ok = run([stock(100000, condition=None)], [sell(130000)], registry=reg_entry())
    assert ok["class"] == "C" and ok["buy"]["condition_basis"].startswith("channel_registry:human:")   # 区分Cまで到達する
    no_evidence = {"src_a": {"channel_id": "src_a", "condition": "new_unopened"}}                 # 根拠URL・確認日・承認なし
    assert run([stock(100000, condition=None)], [sell(130000)], registry=no_evidence)["class"] == "D"


@pytest.mark.parametrize("kw,reason", [
    (dict(status="proposed"), "not_approved"),                                                  # AI の登録案は採用しない
    (dict(verified_at="not-a-date"), "verified_at_unparseable"),
    (dict(verified_at="2027-06-01"), "verified_at_in_future"),
    (dict(verified_at="2026-06-01"), "verification_expired"),
    (dict(valid_days=5), "verification_expired"),                                               # 登録側の短い期限を守る
    (dict(evidence_url="http://s.example/about"), "evidence_url_invalid"),
    (dict(evidence_url="https://other.example/about"), "evidence_url_invalid"),                 # 別ドメインの根拠
    (dict(domains=["other.example"], evidence_url="https://other.example/about"), "channel_domain_mismatch"),                               # 行の販売経路が公式ドメインでない
    (dict(scope={"product_ids": ["p2"]}), "out_of_scope"),
    (dict(scope={}), "out_of_scope"),
    (dict(new_only=False), "may_include_used_or_refurbished"),
    (dict(excluded_paths=["/p"]), "excluded_path"),                                              # 同じドメインの整備品・中古の経路
    (dict(applicable_paths=["/shop/new/"]), "path_not_applicable"),
    (dict(scope={"product_ids": ["p1"], "skus": ["X"]}), "sku_out_of_scope"),                                  # 中古・整備済みを含みうる店
    (dict(confirmation={"method": "programmatic_verified", "human_confirmed": True}), "human_confirmed_inconsistent"),
    (dict(confirmation={"method": "ai", "human_confirmed": False}), "confirmation_method_unknown"),
])
def test_登録の検証_不備があれば採用せず状態不明のまま(kw, reason):
    r = run([stock(100000, condition=None)], [sell(130000)], registry=reg_entry(**kw))
    assert r["class"] == "D" and r["buy"]["condition"] == "unknown"
    assert f"registry_rejected:{reason}" in r["reasons"]


def test_プログラムの一次情報確認は人の確認と区別して採用され_カテゴリの範囲でも通る():
    e = reg_entry(confirmation={"method": "programmatic_verified", "human_confirmed": False}, scope={"categories": ["camera"]})
    r = pc.classify(buy_row=stock(100000, condition=None), buy_now=True, sell_row=sell(130000), sell_fresh=True,
                    availability="", retail_ended=False, costs=costs(), now=NOW, hours=24, condition_registry=e,
                    product={"product_id": "p9", "category": "camera"})
    assert r["class"] == "C" and r["buy"]["condition_basis"].startswith("channel_registry:programmatic_verified:")


def test_新品と新品未開封買取の照合_新品だけでは未開封買取を採用しない():
    new_only = run([stock(100000, condition="new")], [sell(130000)])                            # 買取は新品未開封
    assert new_only["class"] == "D" and "new_not_proven_unopened" in new_only["reasons"]
    sealed = run([stock(100000, condition=None)], [sell(130000)], registry=reg_entry(condition="new", unopened_basis={"evidence_url": "https://s.example/sealed", "note": "出荷は未開封"}))
    assert sealed["class"] == "C" and sealed["buy"]["condition"] == "new_unopened"              # 未開封の出荷と登録で確認
    plain_new_sell = dict(sell(130000), condition="new")                                        # 買取の条件が「新品」
    assert run([stock(100000, condition="new")], [plain_new_sell])["class"] == "C"


def test_別の経路の抽選終了は通常販売を無効にしない():
    # ricoh の抽選は終了（availability=LOTTERY_CLOSED）。別経路 s.example の在庫あり・新品は現在購入可能のまま
    other = stock(100000, key="official:p1:src_b", url="https://other.example/p")
    r = run([other], [sell(130000)], availability="LOTTERY_CLOSED", closed={"ricoh.example"})
    assert r["class"] == "C" and "closure_on_other_channel_ignored" in r["reasons"]
    lottery = stock(100000, state="LOTTERY", url="https://ricoh.example/p", key="official:p1:src_r")
    assert run([lottery], [sell(130000)], availability="LOTTERY_CLOSED", closed={"ricoh.example"})["class"] == "E"


def test_同じ販売経路で終了が確認されたら_古いIN_STOCKを採用しない():
    old_in_stock = stock(100000, url="https://ricoh.example/p", key="official:p1:src_r")
    r = run([old_in_stock], [sell(130000)], availability="LOTTERY_CLOSED", closed={"ricoh.example"})
    assert r["class"] == "E" and r["buy"]["stock_state"] == "IN_STOCK"       # 在庫履歴が IN_STOCK でも C にならない
    row, now_ok = pc.pick_buy_row([old_in_stock], NOW, 24, {"ricoh.example"})
    assert now_ok is False and row is not None                                 # 閉じた経路の行は「現在購入可能」に数えない


def test_経費の確認状況を分ける_見積額を含む利益と全費用が確認済みの利益():
    est = run([stock(100000)], [sell(130000)])
    assert est["cost_status"] == "estimate_included" and est["net_profit_verified"] is None and est["net_profit"] == 28200
    verified = {k: {"value": v, "basis": "official:test"} for k, v in
                {"buy_shipping": 0, "outbound_shipping": 1000, "sales_fee": 0, "payment_fee": 0, "other_required": 0}.items()}
    v = run([stock(100000)], [sell(130000)], cst=verified)
    assert v["cost_status"] == "all_verified" and v["net_profit_verified"] == 29000
    unk = run([stock(100000)], [sell(130000)], cst=costs(ship=None))
    assert unk["cost_status"] == "unknown" and unk["net_profit"] is None


def test_集計は見積経費と確認済み経費を別に数える():
    def item(status, net):
        return {"buy_now": True, "sell_fresh": True, "sell": {"price": 1}, "net_profit": net, "class": "C", "fresh_any": True,
                "independent_sources": 1, "cost_status": status, "theoretical": None}
    s = pc.summarize_hierarchy([item("estimate_included", 5000), item("all_verified", 20000), item("estimate_included", -100)])
    assert s["net_positive"] == 2 and s["net_positive_estimate_costs"] == 1 and s["net_positive_verified_costs"] == 1
    assert s["net_computable_estimate_costs"] + s["net_computable_verified_costs"] == s["net_computable"]


def test_登録案ファイルは判定に読み込まれず_AIの調査をhuman_confirmedにしていない():
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    prop = json.loads((root / "data" / "purchase_channel_conditions.proposed.json").read_text(encoding="utf-8"))
    for e in prop["proposals"]:
        assert e["status"] == "proposed" and e["confirmation"]["human_confirmed"] is False
        assert e["confirmation"]["method"] in ("programmatic_verified", "ai_research")
        assert e["new_basis"] is None or str(e["new_basis"]["evidence_url"]).startswith("https://")
    live = json.loads((root / "data" / "purchase_channel_conditions.json").read_text(encoding="utf-8"))
    assert not [c for c in live["channels"] if c.get("confirmation", {}).get("method") in ("ai_research", "programmatic_verified")
                and c.get("confirmation", {}).get("human_confirmed")]


# ---- 統合: 購入側の適格性（在庫の期限と価格の期限・最新の失敗・識別・会員限定・異常・送料込み） ----------------

def test_価格が24時間以内でも在庫の期限が切れていれば現在購入可能にしない():
    r = run([stock(checked=ago(hours=4), observed=ago(hours=1))], [sell(130000)])
    assert r["class"] == "D" and r["buy"]["stock_state"] == "IN_STOCK"
    assert run([stock(checked=ago(hours=2), observed=ago(hours=1))], [sell(130000)])["class"] == "C"


def test_最新の取得が失敗_不明なら過去のIN_STOCKを利益判断に復活させない():
    row = stock(checked=ago(hours=1))
    row.update(latest_attempt_ok=False, latest_attempt_at=ago(minutes=5))
    assert run([row], [sell(130000)])["class"] == "D"
    older_failure = dict(stock(checked=ago(hours=1)), latest_attempt_ok=False, latest_attempt_at=ago(hours=2))
    assert run([older_failure], [sell(130000)])["class"] == "C"                   # 在庫の確認より古い失敗は影響しない


def test_会員限定_購入条件不明は適格にならない():
    assert run([stock(membership=True)], [sell(130000)])["class"] == "D"
    unknown = stock()
    unknown.pop("membership_required")
    assert run([unknown], [sell(130000)])["class"] == "D"
    assert run([unknown], [sell(130000)], registry=reg_entry(condition="new_unopened", membership_required=False))["class"] == "C"


def test_不適格な最安値を除き_次に安い適格な行を選ぶ_送料込みで比較する():
    cheap_member = stock(80000, key="official:p1:src_m", url="https://m.example/p", membership=True)
    mid_ship = dict(stock(95000, key="official:p1:src_b", url="https://b.example/p"), shipping_jpy=5000)       # 総額 100000
    high_free = dict(stock(98000, key="official:p1:src_c", url="https://c.example/p"), shipping_jpy=0)         # 総額 98000
    row, ok = pc.pick_buy_row([cheap_member, mid_ship, high_free], NOW, 24)
    assert ok and row["key"] == "official:p1:src_c"
    unknown_ship = stock(90000, key="official:p1:src_d", url="https://d.example/p")                             # 送料不明は後
    row, ok = pc.pick_buy_row([unknown_ship, high_free], NOW, 24)
    assert row["key"] == "official:p1:src_c"


def test_観測した識別子が違う_確認できない行は採らない_設定値は観測ではない():
    target = {"model_number": "M1", "jan": "49"}
    ok_row = dict(stock(100000), observed_model_number="M1", observed_jan="49", expected_model_number="M1")
    wrong = dict(stock(90000, key="official:p1:src_w", url="https://w.example/p"), observed_model_number="M2", observed_jan="49")
    only_expected = dict(stock(80000, key="official:p1:src_e", url="https://e.example/p"), expected_model_number="M1", expected_jan="49",
                         observed_model_number="M1")                                                              # JAN は設定値だけ（観測なし）
    row, ok = pc.pick_buy_row([wrong, only_expected, ok_row], NOW, 24, target=target)
    assert ok and row["key"] == "official:p1:src_a"


def test_価格異常の行は採らない():
    rows = [stock(100000, key=f"official:p1:src_{i}", url=f"https://{i}.example/p") for i in "abc"] + \
           [stock(30000, key="official:p1:src_z", url="https://z.example/p")]
    row, ok = pc.pick_buy_row(rows, NOW, 24)
    assert ok and row["key"] != "official:p1:src_z"


def test_経路単位の登録_ドメイン全体が新品専用でなくても適用パスだけ採用する():
    mixed = reg_entry(applicable_paths=["/p"], excluded_paths=["/p/outlet", "/refurbished"])
    ok = run([stock(100000, condition=None)], [sell(130000)], registry=mixed)
    assert ok["class"] == "C"
    outlet = stock(100000, condition=None, url="https://s.example/p/outlet/1")
    r = run([outlet], [sell(130000)], registry=mixed)
    assert r["class"] == "D" and "registry_rejected:excluded_path" in r["reasons"]


def test_新品と新品未開封は別_未開封の根拠が無ければ未開封買取に使わない():
    new_only = run([stock(100000, condition=None)], [sell(130000)], registry=reg_entry(condition="new"))
    assert new_only["class"] == "D" and new_only["buy"]["condition"] == "new" and "new_not_proven_unopened" in new_only["reasons"]


