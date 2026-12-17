# -*- coding: utf-8 -*-
"""市場からの発見 → 逆引き → 優先監視 → 非公開の通知候補を、1 つの処理として動かす（純粋な関数。通信しない・配信しない）。

新商品の信号 → 正規化 → 既存商品との照合 → 未登録候補 → 買取情報との照合 → 公式価格との比較 → 販売価格・在庫 → 仕入れ上限 →
優先監視の区分 → 非公開の通知候補。

守ること:
- 実行可能（購入できる利益候補）の条件: 在庫あり（鮮度内）＋購入価格が確定（価格範囲・欠落でない）＋新品系の買取（鮮度内・根拠が強い）＋識別が一致＋経費が数値＋転売仕入れ禁止でない
- 買取との照合は同一性（家族・容量・国内/海外・版）で行う。別容量・別版・別型番の買取価格を流用しない。色違いは最も低い買取価格（保守的）
- 許可が失効・未承認の取得元の行は使わない（件数だけ数える）。販売・出品価格を買取価格に流用しない
- 利益が出ない（赤字）・転売仕入れ不可・期限切れは除外。購入できない利益候補は「監視候補」（再販待ち・抽選待ち・発売待ち）
"""
from __future__ import annotations

from datetime import datetime, timedelta

from src.market import product_candidates as pcand
from src.market import profit_classes as pc
from src.market import reverse_history as rh

BUY_MAX_AGE_H, STOCK_MAX_AGE_H = 24.0, 3.0
NEWLIKE = ("new", "new_unopened", "未開封", "新品")
PURCHASE_OK_STATES = ("IN_STOCK",)
WAIT_STATES = {"OUT_OF_STOCK": "restock_wait", "LOTTERY": "lottery_wait", "PREORDER": "lottery_wait", "LOTTERY_OPEN": "lottery_wait"}


def _same_variant(a: dict, b: dict) -> bool:
    """同一性: 家族が一致し、容量・国内/海外・版が（両方に値があれば）一致。色は問わない（色違いは最低価格を採る）。"""
    if a["family_key"] != b["family_key"]:
        return False
    for k in ("capacity", "region", "edition"):
        if a.get(k) and b.get(k) and a[k] not in ("unknown",) and b[k] not in ("unknown",) and a[k] != b[k]:
            return False
    return not (a.get("capacity") and not b.get("capacity")) and not (b.get("capacity") and not a.get("capacity"))


def _ident(obs: dict) -> dict:
    attr = pcand.attributes(obs)
    return {"family_key": pcand.family_key(obs, attr), "capacity": attr["capacity"], "region": attr["region"], "edition": attr["edition"]}


def _fresh(at, now, hours) -> bool:
    t = pc.parse_dt(at)
    return t is not None and t <= now + timedelta(minutes=5) and (now - t).total_seconds() / 3600 <= hours


def run(signals: list, *, idx: dict, buyback_obs: list, retail_obs: list, costs_total, now: datetime, source_kinds: dict | None = None,
        storable=lambda s: True, allowed=lambda s: True, resale_ng=lambda url: False) -> dict:
    built = pcand.build(signals, idx, now, source_kinds=source_kinds, storable=storable, allowed=allowed)
    cands = built["candidates"]
    stats = {"buyback_rows_not_allowed": 0, "retail_rows_not_allowed": 0}
    bb = []
    for o in buyback_obs:
        if not allowed(o.get("source_id", "")):
            stats["buyback_rows_not_allowed"] += 1
            continue
        bb.append((o, _ident(o)))
    rt = []
    for o in retail_obs:
        if not allowed(o.get("source_id", "")):
            stats["retail_rows_not_allowed"] += 1
            continue
        rt.append((o, _ident(o)))
    results = []
    for c in cands:
        if "restricted" in c:                                         # 保存許可の無い候補は評価の対象にしない（識別子だけ）
            results.append({**c, "status": "参考", "reasons": ["保存許可の無い取得元だけ"], "priority": "normal", "net_estimated": None})
            continue
        me = {"family_key": c["family_key"], "capacity": c["capacity"], "region": c["region"], "edition": c["edition"]}
        reasons = []
        # 買取
        per_src = {}
        for o, ident in bb:
            if _same_variant(me, ident) and _fresh(o.get("observed_at"), now, BUY_MAX_AGE_H) and pc._money(o.get("price")) \
                    and str(o.get("condition") or "").startswith(NEWLIKE):
                cur = per_src.get(o["source_id"])
                if cur is None or o["price"] < cur["price"]:
                    per_src[o["source_id"]] = o
        best_bb = max(per_src.values(), key=lambda o: o["price"]) if per_src else None
        strong = sum(1 for o in per_src.values() if o.get("evidence", "item") in ("item", "list_row_unique"))
        # 購入側
        offers = [o for o, ident in rt if _same_variant(me, ident)]
        stock = [o for o in offers if o.get("stock_state") in PURCHASE_OK_STATES and _fresh(o.get("checked_at"), now, STOCK_MAX_AGE_H)
                 and pc._money(o.get("price")) and o.get("resale_ok") is not False and not resale_ng(o.get("url", ""))]
        waiting = [o for o in offers if o.get("stock_state") in WAIT_STATES and _fresh(o.get("checked_at"), now, 24.0)]
        ng = [o for o in offers if o.get("resale_ok") is False or resale_ng(o.get("url", ""))]
        buy = min(stock, key=lambda o: o["price"]) if stock else None
        rng = c["sources"] and any(v.get("price_range") for v in c["sources"].values())
        official = c["official_price"]
        purchase_price = buy["price"] if buy else None
        if not offers:
            reasons.append("在庫不明（販売店の観測なし）")
        if official is None and purchase_price is None:
            reasons.append("価格欠落")
        if rng:
            reasons.append("価格範囲（上限で保守的に計算）")
        ref_price = purchase_price if purchase_price is not None else official
        if rng and purchase_price is None:
            hi = max((v["price_range"]["high"] for v in c["sources"].values() if v.get("price_range") and v["price_range"].get("high")), default=None)
            ref_price = official if official is not None else hi
        net = (best_bb["price"] - ref_price - costs_total) if (best_bb and ref_price is not None and costs_total is not None) else None
        over_list = bool(best_bb and official and best_bb["price"] > official)
        rec_dt = pc.parse_dt(c.get("release_date")) if c.get("release_date") else None
        pre_release = bool(rec_dt and rec_dt > now)
        if pre_release:
            reasons.append("発売前")
        if best_bb is None:
            reasons.append("新品系の買取価格が未確認・期限切れ")
        if ng and not stock:
            reasons.append("転売目的の仕入れ不可の販売経路")
        # 区分
        if ng and not stock and net is not None and net > 0:
            status, prio = "除外", "paused"
        elif net is None:
            status, prio = "参考", "normal"
        elif net < 0:
            status, prio, reasons = "除外", "paused", reasons + ["赤字"]
        else:
            executable = bool(buy and strong >= 1 and not rng and costs_total is not None)
            t = rh.tier(net, 0.85 if strong else 0.5)
            if executable and t in ("S", "A", "B"):
                status, prio = "実行可能" + t, "profit_candidate"
            elif net >= 5000:
                status = "監視候補"
                waits = {WAIT_STATES[o["stock_state"]] for o in waiting}
                prio = "lottery_wait" if "lottery_wait" in waits or pre_release else "restock_wait" if waits else "profit_candidate"
                if not offers:
                    reasons.append("購入側の在庫確認が必要")
            else:
                status, prio = "参考", "normal"
        results.append({**c, "status": status, "reasons": reasons, "priority": prio, "net_estimated": net, "best_buyback": best_bb["price"] if best_bb else None,
                        "purchase_price": purchase_price, "limits": rh.limits(best_bb["price"] if best_bb else None, costs_total),
                        "over_list": over_list, "independent_buyback_sources": strong, "executable": status.startswith("実行可能"),
                        "notify": False})
    results.sort(key=lambda r: (not r["status"].startswith("実行可能"), r["status"] != "監視候補", -(r.get("net_estimated") if r.get("net_estimated") is not None else -10 ** 9)))
    notif = [{"kind": "executable" if r["executable"] else "watch_candidate", "candidate_id": r["candidate_id"], "name": r.get("name"),
              "net_estimated": r.get("net_estimated"), "notify": False} for r in results if r["status"].startswith("実行可能") or r["status"] == "監視候補"]
    return {"candidates": results, "announcements": built["announcements"], "duplicates_removed": built["duplicates_removed"], "dropped": built["dropped"],
            "stats": stats, "notification_candidates": notif, "delivered": False}
