# -*- coding: utf-8 -*-
"""新商品発見 → 逆引き → 優先監視 → 非公開の通知候補の統合テスト（合成の 120 商品。テスト用の商品は本番の商品数に加えない）。"""
from collections import Counter
from datetime import datetime, timedelta, timezone

from src.market import market_pipeline as mp
from src.market import product_candidates as pcand
from src.market import product_discovery as pd

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=JST)
ISO = NOW.isoformat()
COSTS = 1800
MASTER = [{"id": "m1", "name": "テスト既存カメラ 256GB", "model_number": "MASTER-1"}, {"id": "m2", "name": "iPhone 99 Pro 256GB SIMフリー"}]
IDX = pd.master_index(MASTER)
CATS = ["テストカメラ {n}", "テスト交換レンズ 50mm F1.8 {n}", "Pixel Z{n} 128GB", "iPad Z{n} 256GB", "PlayStation テスト機 {n}", "DualSense テスト {n}",
        "ポケモンカードゲーム 拡張パック テスト{n}", "ONE PIECE カードゲーム ブースターパック OP{n}", "テストコラボ 限定 Switch {n}"]


def jan(i):
    d = [4, 9] + [int(x) for x in f"{i:010d}"]
    s = sum(v * (3 if k % 2 == 0 else 1) for k, v in enumerate(reversed(d)))
    return "".join(map(str, d)) + str((10 - s % 10) % 10)


def sig(name, j, price=None, src="maker", **k):
    return {"kind": "signal", "source_id": src, "name": name, "brand": "テスト社", "mpn": "", "model_number": "", "jan": j, "sku": "", "price": price,
            "currency": "JPY", "availability": "", "condition": "新品", "url": f"https://{src}.example/{j}", "observed_at": ISO, "release_date": "",
            "signal_type": "product", "via": "list", **k}


def bb(name, j, price, src="src_kaitori_rudeya", hours=1, cond="new_unopened", **k):
    n = abs(hash((name, src))) % 10 ** 6
    url = {"src_kaitori_rudeya": f"https://kaitori-rudeya.com/product/item/{n}", "kaitori_shouten": f"https://www.kaitorishouten-co.jp/products/detail/{n}"}.get(src, f"https://{src}.example/{j}")
    return {"source_id": src, "name": name, "jan": j, "price": price, "url": url, "observed_at": (NOW - timedelta(hours=hours)).isoformat(),
            "condition": cond, "evidence": "item", "region": "domestic", "buyback_conditions_confirmed": True, **k}


def shop(name, j, price, state="IN_STOCK", src="shop1", hours=1, **k):
    return {"source_id": src, "name": name, "jan": j, "price": price, "url": f"https://{src}.example/{j}", "stock_state": state, "region": "domestic",
            "checked_at": (NOW - timedelta(hours=hours)).isoformat(), "shipping_yen": 0, "shipping_basis": f"official:https://{src}.example/shipping",
            "purchase_conditions_confirmed": True, "item_condition": "new_unopened", **k}


def PERM(allowed=lambda s: s != "bb_expired", storable=lambda s: True, ok=("shop1.example", "shopb.example", "ngshop.example"), registry=None):
    from src.market import synthetic_permissions as sp
    return sp.synthetic(allowed=allowed, storable=storable, resale_ok_domains=ok, registry=registry)


COSTS_DEF = {"shipping_jpy": 1000, "transfer_fee_jpy": 300, "transport_jpy": 500, "insurance_jpy": 0}


KINDS = ["exec_S", "exec_A", "exec_B", "restock", "lottery", "price_missing", "stock_unknown", "price_range", "over_list_small", "resale_ng",
         "permission_expired", "stale_buyback", "loss", "used_only", "pre_release", "limited_set", "duplicate_sites", "capacity_variant", "mpn_diff", "known"]
PER = 6


def build():
    S, B, R, exp = [], [], [], {}
    n = 0
    for kind in KINDS:
        for r in range(PER):
            n += 1
            cat = CATS[n % len(CATS)]
            name = cat.format(n=f"{n:03d}") + (" 256GB" if "iPad" in cat else "")
            j = jan(n)
            if kind == "known":
                S.append(sig("テスト既存カメラ 256GB", jan(900000 + n), 100000, src="maker", model_number="MASTER-1"))
                exp[("known", n)] = None
                continue
            ok_off = sig(name, j, 100000, src="maker", via="list")
            if kind == "exec_S":
                S.append(ok_off); B.append(bb(name, j, 140000)); B.append(bb(name, j, 138000, src="kaitori_shouten")); R.append(shop(name, j, 100000)); exp[name] = "実行可能S"
            elif kind == "exec_A":
                S.append(ok_off); B.append(bb(name, j, 115000)); R.append(shop(name, j, 100000)); exp[name] = "実行可能A"
            elif kind == "exec_B":
                S.append(ok_off); B.append(bb(name, j, 107000)); R.append(shop(name, j, 100000)); exp[name] = "実行可能B"
            elif kind == "restock":
                S.append(ok_off); B.append(bb(name, j, 130000)); R.append(shop(name, j, 100000, state="OUT_OF_STOCK")); exp[name] = ("監視候補", "restock_wait")
            elif kind == "lottery":
                S.append(ok_off); B.append(bb(name, j, 130000)); R.append(shop(name, j, 100000, state="LOTTERY_OPEN")); exp[name] = ("監視候補", "lottery_wait")
            elif kind == "price_missing":
                S.append(sig(name, j, None)); B.append(bb(name, j, 130000)); exp[name] = ("参考", "価格欠落")
            elif kind == "stock_unknown":
                S.append(ok_off); B.append(bb(name, j, 130000)); exp[name] = ("監視候補", "在庫不明")
            elif kind == "price_range":
                S.append(sig(name, j, None, src="maker", price_range={"low": 90000, "high": 125000})); B.append(bb(name, j, 150000))
                R.append(shop(name, j, 90000)); exp[name] = ("監視候補", "価格範囲")
            elif kind == "over_list_small":
                S.append(ok_off); B.append(bb(name, j, 102000)); R.append(shop(name, j, 100000)); exp[name] = ("参考", "over")
            elif kind == "resale_ng":
                S.append(ok_off); B.append(bb(name, j, 140000)); R.append(shop(name, j, 100000, src="ngshop", resale_ok=False)); exp[name] = "除外"
            elif kind == "permission_expired":
                S.append(ok_off); B.append(bb(name, j, 140000, src="bb_expired")); R.append(shop(name, j, 100000)); exp[name] = "参考"
            elif kind == "stale_buyback":
                S.append(ok_off); B.append(bb(name, j, 140000, hours=30)); R.append(shop(name, j, 100000)); exp[name] = "参考"
            elif kind == "loss":
                S.append(ok_off); B.append(bb(name, j, 90000)); R.append(shop(name, j, 100000)); exp[name] = "除外"
            elif kind == "used_only":
                S.append(ok_off); B.append(bb(name, j, 140000, cond="used_a")); R.append(shop(name, j, 100000)); exp[name] = "参考"
            elif kind == "pre_release":
                S.append(sig(name, j, 100000, release_date=(NOW + timedelta(days=20)).strftime("%Y-%m-%d"))); B.append(bb(name, j, 130000))
                R.append(shop(name, j, 100000, state="PREORDER")); exp[name] = ("監視候補", "lottery_wait")
            elif kind == "limited_set":
                S.append(ok_off); S.append(sig(name + " セット", j, 120000, src="maker")); exp[name] = "set_and_body"
            elif kind == "duplicate_sites":
                S.append(ok_off); S.append(sig(name, j, 100000, src="shopB")); S.append(sig(name, j, 99000, src="shopC")); exp[name] = "dup"
            elif kind == "capacity_variant":
                n2 = name + " 128GB"; n5 = name + " 512GB"
                S.append(sig(n2, jan(500000 + n), 100000)); S.append(sig(n5, jan(600000 + n), 130000))
                B.append(bb(n5, jan(600000 + n), 200000)); R.append(shop(n2, jan(500000 + n), 100000)); exp[n2] = ("参考", "買取")
            elif kind == "mpn_diff":
                S.append(sig(name, "", 100000, mpn=f"MPN-A{n}")); S.append(sig(name, "", 100000, mpn=f"MPN-B{n}")); exp[name] = "two_mpn"
    return S, B, R, exp


def run(S, B, R, perm=None, **k):
    return mp.run(S, idx=IDX, buyback_obs=B, retail_obs=R, cost_defaults=COSTS_DEF, now=NOW, permissions=perm or PERM(),
                  source_kinds={"maker": "official", "shopB": "retail", "shopC": "retail"}, **k)


def test_合成120商品_全シナリオの期待どおり():
    S, B, R, exp = build()
    assert len(KINDS) * PER == 120
    # 許可失効: bb_expired の買取は使わない
    out = run(S, B, R)
    by = {c["name"]: c for c in out["candidates"] if "name" in c}
    bad = []
    for name, e in exp.items():
        if not isinstance(name, str):
            continue
        if e in ("set_and_body", "dup", "two_mpn"):
            continue
        c = by.get(name)
        if c is None:
            bad.append((name, "missing"))
            continue
        status, extra = (e, None) if isinstance(e, str) else e
        if c["status"] != status:
            bad.append((name, c["status"], status, c["reasons"]))
        elif extra and extra not in ("restock_wait", "lottery_wait") and not any(extra in r for r in c["reasons"]) and extra != "over":
            bad.append((name, "reason", extra, c["reasons"]))
        elif extra in ("restock_wait", "lottery_wait") and c["priority"] != extra:
            bad.append((name, "priority", c["priority"], extra))
    assert not bad, bad[:8]
    cats = Counter(r["category"] for r in out["candidates"])
    assert {"camera", "lens", "android", "apple", "game_console", "game_accessory", "pokemon_card", "onepiece_card"} <= set(cats)   # 全カテゴリが分類される
    c = Counter(r["status"] for r in out["candidates"])
    assert c["実行可能S"] == 6 and c["実行可能A"] == 6 and c["実行可能B"] == 6


def test_購入できない候補は実行可能に入らない_通知は配信しない():
    S, B, R, exp = build()
    out = run(S, B, R)
    for r in out["candidates"]:
        if r["executable"]:
            assert r["purchase_price"] is not None and r["independent_buyback_operators"] >= 1 and r["net_estimated"] >= 5000
    assert out["delivered"] is False and all(n["notify"] is False for n in out["notification_candidates"])
    assert {n["kind"] for n in out["notification_candidates"]} == {"executable", "watch_candidate"}
    assert all(r["approval_state"] == "unapproved" and r["human_confirmed"] is False and r["registered_in_master"] is False for r in out["candidates"])


def test_重複_別容量_別型番_限定版セット_既存商品の扱い():
    S, B, R, exp = build()
    out = run(S, B, R)
    names = [c["name"] for c in out["candidates"] if "name" in c]
    dup = [n for n, e in exp.items() if e == "dup"]
    assert out["duplicates_removed"] >= 2 * len(dup)                                  # 同じ商品が 3 サイトに出た分（各 2 件）
    assert all(names.count(n) == 1 for n in dup)                                       # 1 候補にまとめる
    sets = [n for n, e in exp.items() if e == "set_and_body"]
    assert all(n in names and n + " セット" in names for n in sets)                      # 本体とセットは別の候補
    mp_names = [n for n, e in exp.items() if e == "two_mpn"]
    assert all(names.count(n) == 2 for n in mp_names)                                  # MPN 違いは別の候補
    assert out["dropped"]["known"] == PER                                              # 既存商品は候補にしない
    assert all("既存" not in n for n in names)
    cv = [n for n, e in exp.items() if isinstance(e, tuple) and e[1] == "買取"]
    for n in cv:                                                                       # 128GB に 512GB の買取（200000円）を流用しない
        c = next(x for x in out["candidates"] if x.get("name") == n)
        assert c["best_buyback"] is None and c["status"] == "参考"


def test_許可失効の取得元の行は使わず件数だけ数える():
    S, B, R, exp = build()
    out = run(S, B, R)
    assert out["stats"]["buyback_rows_not_allowed"] == PER
    out2 = run(S, B, R, perm=PERM(allowed=lambda s: s != "maker"))
    assert out2["candidates"] == [] or all(c["status"] != "実行可能S" for c in out2["candidates"])          # 公式の信号が使えなければ、公式価格が無い


def test_保存許可の無い取得元は名前_価格_URLを保存しない():
    S = [sig("秘密のカメラ 001", jan(7), 123456, src="nostore")]
    out = run(S, [], [], perm=PERM(storable=lambda s: s != "nostore"))
    c = out["candidates"][0]
    dumped = str(c)
    assert "秘密のカメラ" not in dumped and "123456" not in dumped and "nostore.example" not in dumped and "restricted" in c
    out2 = run(S + [sig("秘密のカメラ 001", jan(7), 123456, src="store_ok")], [], [], perm=PERM(storable=lambda s: s == "store_ok"))
    c2 = out2["candidates"][0]
    assert "nostore" not in c2["sources"] and "store_ok" in c2["sources"]


def test_カテゴリの分類():
    cats = {pcand.classify(n)["category"] for n in ("ポケモンカードゲーム 拡張パック X", "ONE PIECE カードゲーム ブースターパック OP-09", "Canon EOS R6 ミラーレス",
                                                      "RF 50mm F1.8 STM 交換レンズ", "iPhone 18 Pro", "Pixel 10", "AirPods Pro", "PlayStation 5", "DualSense コントローラー", "謎の商品")}
    assert cats == {"pokemon_card", "onepiece_card", "camera", "lens", "iphone", "android", "apple", "game_console", "game_accessory", "other"}
    t = pcand.classify("限定コラボ 抽選販売 生産終了予定 Switch 2")
    assert set(t["tags"]) == {"collab", "limited", "lottery", "eol"}
