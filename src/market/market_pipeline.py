# -*- coding: utf-8 -*-
"""市場からの発見 → 逆引き → 優先監視 → 非公開の通知候補を、1 つの処理として動かす（純粋な関数。通信しない・配信しない）。

新商品の信号 → 正規化 → 既存商品との照合 → 未登録候補 → 買取情報との照合 → 公式価格との比較 → 販売価格・在庫 → 仕入れ上限 →
優先監視の区分 → 非公開の通知候補。

実行可能（購入できる利益候補）の条件は、**すべて**満たすこと（必須条件。1 つでも欠ければ、他の点数が高くても実行可能にしない）:
  識別（JAN または型番が両方にあり一致。名前だけの一致は不可）・容量・色・国内版・新品未開封の一致／採用する買取価格そのものに商品単位の根拠
  （店舗マスターの商品詳細 URL または一覧内で一意の行。evidence を補完しない）／買取と在庫の鮮度／在庫あり・購入価格が確定（価格範囲でない）／
  転売目的の仕入れが「OK」（UNKNOWN・NG は不可）／送料が公式の根拠つきで確認済み／経費が数値／取得元の許可。
  人が手で入力した行は、human_confirmed と、購入条件・商品状態の個別の確認が True のときだけ。さらに手動入力であることは許可の根拠にならない
  （取得元の利用許可・保存許可・仕入れ許可は、手動の行も台帳で判定する）。
商品状態は補完しない（condition.py）。買取が新品未開封なら、購入側も新品未開封と確認できたものだけを組み合わせる。
購入先と買取先は、条件が一致する組み合わせをすべて評価し、実行可能 > 調査待ち（仕入れ可否 UNKNOWN）> 参考 の順に、経費込みの利益が最大のものを選ぶ
（不適格な最安値・最高価格を先に選んで、有効な別の組み合わせを見落とさない）。
保存する結果（候補・利益・順位・通知候補）は、内部で使え、かつ保存してよい取得元の行だけから作る（保存できない取得元の価格や派生値を残さない）。
独立した買取先は「運営会社」で数える（運営会社が不明な店舗は数えない。同じ運営会社は 1 社）。
利益は 4 つに分ける: 価格差／仮定を含む参考利益（送料 0 円の仮定）／見積経費込み利益（送料が確認済みのときだけ）／全経費確認済み利益。
許可の判定は呼び出し側が Permissions を明示して渡す（既定値で許可しない）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from src.collectors import buyback_rudeya_items as rudeya
from src.market import condition as cnd
from src.market import confidence as cf
from src.market import permissions as perm
from src.market import product_candidates as pcand
from src.market import profit_classes as pc
from src.market import reverse_history as rh

BUY_MAX_AGE_H, STOCK_MAX_AGE_H = 24.0, 3.0
WAIT_STATES = {"OUT_OF_STOCK": "restock_wait", "LOTTERY": "lottery_wait", "PREORDER": "lottery_wait", "LOTTERY_OPEN": "lottery_wait"}
MANUAL = "manual_entry"
MANUAL_CONFIRMS = ("conditions", "item_condition")          # 人が確認できる事実だけ。仕入れ許可・取得元の利用許可は台帳（permissions）で決め、CSV では与えない


def _ident(obs: dict) -> dict:
    a = pcand.attributes(obs)
    return {"family_key": pcand.family_key(obs, a), "jan": a["jan"], "model_number": (a["model_number"] or "").lower(), "capacity": a["capacity"],
            "color": (obs.get("color") or a["color"] or "").lower(), "region": obs.get("region") or a["region"], "edition": a["edition"],
            "color_scope": obs.get("color_scope")}


def _match(me: dict, o: dict) -> dict:
    """候補と観測の同一性。JAN・型番は、両方にあるのに食い違えば別商品。名前（機種名）だけの一致は basis=name（実行可能の根拠にしない）。"""
    if me["jan"] and o["jan"] and me["jan"] != o["jan"]:
        return {"ok": False, "why": "jan_mismatch"}
    if me["model_number"] and o["model_number"] and me["model_number"] != o["model_number"]:
        return {"ok": False, "why": "model_number_mismatch"}
    jan_m = bool(me["jan"] and o["jan"] and me["jan"] == o["jan"])
    mod_m = bool(me["model_number"] and o["model_number"] and me["model_number"] == o["model_number"])
    if not (jan_m or mod_m):
        if me["family_key"] != o["family_key"] or me["family_key"].startswith(("jan:", "mn:", "mpn:")):
            return {"ok": False, "why": "identity_not_matched"}          # 識別子のある商品を、機種名の類似だけで同一にしない
    if (me["capacity"] or o["capacity"]) and me["capacity"] != o["capacity"]:
        return {"ok": False, "why": "capacity_mismatch"}
    for k in ("region", "edition"):
        if me[k] not in ("", "unknown") and o[k] not in ("", "unknown") and me[k] != o[k]:
            return {"ok": False, "why": k + "_mismatch"}
    return {"ok": True, "jan_match": jan_m, "model_match": mod_m, "basis": "jan" if jan_m else "model_number" if mod_m else "name"}


def _color(buy_side: dict, sell_obs_ident: dict) -> tuple:
    """購入できる商品の色が、買取の対象か。(True/False/None, 根拠)。色を問わない買取は、買取側が color_scope=any と明記した場合だけ。"""
    bc, rc = buy_side["color"], sell_obs_ident["color"]
    if buy_side.get("color_scope") == "any":
        return True, "買取は色を問わないと明記"
    if bc and rc:
        return (bc == rc), ("色が一致" if bc == rc else "購入する商品と買取の色が違う")
    if not bc and not rc:
        return True, "色の区別なし"
    return None, "購入する商品または買取の色が不明"


def _fresh(at, now, hours) -> bool:
    t = pc.parse_dt(at)
    return t is not None and t <= now + timedelta(minutes=5) and (now - t).total_seconds() / 3600 <= hours


def _age_h(at, now):
    t = pc.parse_dt(at)
    return None if t is None else max(0.0, (now - t).total_seconds() / 3600)


def _manual_ok(o: dict) -> bool:
    """人が手で入力した行が、実行可能の根拠として使えるか（確認者の記入だけでは足りない）。"""
    if o.get("data_source") != MANUAL:
        return True
    c = o.get("manual_confirmations") or {}
    return o.get("human_confirmed") is True and all(c.get(k) is True for k in MANUAL_CONFIRMS)


def _costs(defaults: dict, offer: dict | None):
    """(参考の経費, 見積の経費, 経費の確認状況, 送料が確認済みか)。送料は購入先の観測の shipping_yen と basis から。"""
    ref = pc.build_costs(buy_shipping=0, buy_shipping_basis="assumed_zero_unverified", defaults=defaults)
    if not offer or offer.get("shipping_yen") is None:
        return ref, None, "unknown", False
    basis = str(offer.get("shipping_basis") or "unknown")
    est = pc.build_costs(buy_shipping=offer["shipping_yen"], buy_shipping_basis=basis, defaults=defaults)
    return ref, est, pc.cost_status(est), basis.startswith("official:")


def run(signals: list, *, idx: dict, buyback_obs: list, retail_obs: list, cost_defaults: dict, now: datetime, permissions: perm.Permissions,
        source_kinds: dict | None = None) -> dict:
    if not isinstance(permissions, perm.Permissions):
        raise TypeError("permissions（許可の設定）を明示して渡してください。既定値で許可しません")
    built = pcand.build(signals, idx, now, source_kinds=source_kinds, storable=permissions.storable, allowed=permissions.allowed)
    cands = built["candidates"]
    stats = {"buyback_rows_not_allowed": 0, "retail_rows_not_allowed": 0, "buyback_rows_not_storable": 0, "retail_rows_not_storable": 0,
             "buyback_weak_evidence": 0, "buyback_manual_unconfirmed": 0, "buyback_operator_unknown": 0, "research_resale_unknown": 0,
             "buyback_condition_not_new_unopened": 0, "offer_condition_not_new_unopened": 0}
    bb, rt = [], []
    for o in buyback_obs:
        sid = o.get("source_id", "")
        if not permissions.allowed(sid):                         # 手動入力でも、取得元の許可は台帳で判定する（手動は許可の根拠にならない）
            stats["buyback_rows_not_allowed"] += 1
            continue
        if not permissions.storable(sid):                        # 保存する結果の計算に使わない（保存できない価格・派生値を残さない）
            stats["buyback_rows_not_storable"] += 1
            continue
        bb.append((o, _ident(o)))
    for o in retail_obs:
        sid = o.get("source_id", "")
        if not permissions.allowed(sid):
            stats["retail_rows_not_allowed"] += 1
            continue
        if not permissions.storable(sid):
            stats["retail_rows_not_storable"] += 1
            continue
        rt.append((o, _ident(o)))
    results = []
    for c in cands:
        if "restricted" in c:
            results.append({**c, "status": "参考", "reasons": ["保存許可の無い取得元だけ"], "priority": "normal", "net_estimated": None, "executable": False,
                            "notify": False})
            continue
        me = {k: (c[k] or "") for k in ("family_key", "jan", "capacity", "color", "region", "edition")}
        me["model_number"] = (c["model_number"] or "").lower()
        me["color_scope"] = None
        reasons = []
        # --- 買取: 候補と同じ商品の新品未開封の買取。根拠の強いものは運営会社ごと、弱いものは参考にだけ使う ---
        strong, weak = [], []
        for o, ident in bb:
            m = _match(me, ident)
            if not (m["ok"] and pc._money(o.get("price")) and _fresh(o.get("observed_at"), now, BUY_MAX_AGE_H)):
                continue
            if not cnd.is_buyback_target(o.get("condition")):
                stats["buyback_condition_not_new_unopened"] += 1
                continue
            store = rudeya.STORE_MASTER.get(str(o.get("source_id") or ""))
            op_known = bool(store and (not o.get("operator") or o["operator"] == store["operator"]))
            ev_ok = op_known and (rudeya.evidence_reason(o) is None)          # evidence を補完しない（無い・不正・UNKNOWN は根拠なし）
            if ev_ok and not _manual_ok(o):
                ev_ok = False
                stats["buyback_manual_unconfirmed"] += 1
            if not op_known:
                stats["buyback_operator_unknown"] += 1
            entry = (o, ident, m, store["operator"] if store else None)
            if ev_ok:
                strong.append(entry)
            else:
                weak.append(entry)
                stats["buyback_weak_evidence"] += 1
        best_weak = max(weak, key=lambda e: e[0]["price"]) if weak else None
        # --- 購入側 ---
        offers = [(o, ident, _match(me, ident)) for o, ident in rt]
        offers = [(o, ident, m) for o, ident, m in offers if m["ok"]]
        resale_of = {id(o): permissions.resale(o, c.get("category")) for o, i, m in offers}
        stock_all = [(o, i, m) for o, i, m in offers if o.get("stock_state") == "IN_STOCK" and _fresh(o.get("checked_at"), now, STOCK_MAX_AGE_H)
                     and pc._money(o.get("price"))]
        stock = [t for t in stock_all if resale_of[id(t[0])] != perm.NG]               # 転売目的の仕入れ不可の経路は、購入できる在庫として扱わない
        waiting = [o for o, i, m in offers if o.get("stock_state") in WAIT_STATES and _fresh(o.get("checked_at"), now, 24.0)]
        ng = [o for o, i, m in offers if resale_of[id(o)] == perm.NG]
        rng = bool(c["sources"] and any(v.get("price_range") for v in c["sources"].values()))
        official = c["official_price"]

        def evaluate(offer, o_id):
            """1 つの購入先について、条件が一致する買取先の中から最良の組み合わせを評価する（経費は購入先の送料から）。"""
            compat = []
            for b_o, b_id, b_m, op in strong:
                cross = _match(b_id, o_id)
                color_ok, color_basis = _color(b_id, o_id)
                if cross["ok"] and color_ok is True and cnd.purchase_satisfies(b_o.get("condition"), offer.get("item_condition")) \
                        and b_id["region"] in ("domestic", "国内版") and o_id["region"] in ("domestic", "国内版") \
                        and (cross.get("jan_match") or cross.get("model_match")):
                    compat.append((b_o, b_id, b_m, op, cross, color_basis))
            ops = {e[3] for e in compat}
            ref_costs, est_costs, cstat, ship_ok = _costs(cost_defaults, offer)
            ref_total, est_total = pc.costs_total(ref_costs), (pc.costs_total(est_costs) if est_costs else None)
            price = offer["price"]
            if compat:                                           # 経費込みの利益が最大になる買取先を選ぶ（最高値を先に選ばない）
                pick = max(compat, key=lambda e: e[0]["price"])
            else:
                pick = None
            facts = conf = None
            gate_ok = False
            if pick:
                b_o, b_id, b_m, _op, cross, color_basis = pick
                facts = {"jan_match": bool(cross.get("jan_match")), "model_match": bool(cross.get("model_match")),
                         "identity_ok": True,
                         "capacity_ok": bool(me["capacity"]) and b_id["capacity"] == o_id["capacity"] == me["capacity"] or (not me["capacity"] and not b_id["capacity"] and not o_id["capacity"]),
                         "color_ok": True, "color_basis": color_basis, "region_ok": True, "condition_new_ok": True,
                         "buyback_evidence_ok": True, "buyback_fresh_ok": _fresh(b_o.get("observed_at"), now, BUY_MAX_AGE_H), "buyback_age_h": _age_h(b_o.get("observed_at"), now),
                         "stock_ok": True, "stock_age_h": _age_h(offer.get("checked_at"), now), "price_confirmed": bool(not rng and pc._money(price)),
                         "resale_ok": resale_of[id(offer)] == perm.OK, "shipping_confirmed": ship_ok, "costs_numeric": est_total is not None, "costs_status": cstat,
                         "permitted": permissions.allowed(offer.get("source_id", "")) and _manual_ok(offer),
                         "purchase_conditions_ok": bool(offer.get("purchase_conditions_confirmed") is True),
                         "buyback_conditions_ok": bool(b_o.get("buyback_conditions_confirmed") is True),
                         "independent_sources": len(ops), "retail_item_url_ok": bool(offer.get("url"))}
                conf = cf.compute(facts)
                gate_ok = not conf["gate_failures"]
            bbp = pick[0]["price"] if pick else None
            est = (bbp - price - est_total) if (bbp is not None and est_total is not None and ship_ok) else None
            ref = (bbp - price - ref_total) if (bbp is not None and ref_total is not None) else None
            tier = cf.tier(est, conf) if (conf and est is not None) else "none"
            res_state = resale_of[id(offer)]
            if gate_ok and tier in ("S", "A", "B"):
                rank = 3
            elif pick and res_state == perm.UNKNOWN and (ref or 0) >= 5000 and not [g for g in (conf or {}).get("gate_failures", []) if g not in ("resale_ok",)]:
                rank = 2                                          # 仕入れ可否の確認だけが残っている（調査待ち）
            elif pick:
                rank = 1
            else:
                rank = 0
            return {"offer": offer, "o_id": o_id, "pick": pick, "facts": facts, "conf": conf, "gate_ok": gate_ok, "bbp": bbp, "est": est, "ref": ref,
                    "ref_total": ref_total, "est_total": est_total, "cstat": cstat, "ship_ok": ship_ok, "rank": rank, "ops": len(ops), "tier": tier}

        evals = [evaluate(o, i) for o, i, m in stock]
        evals += [evaluate(o, i) for o, i, m in offers if o.get("stock_state") == "IN_STOCK" and False]
        best = max(evals, key=lambda e: (e["rank"], e["est"] if e["est"] is not None else (e["ref"] if e["ref"] is not None else -10 ** 9), -e["offer"]["price"])) if evals else None
        offer = best["offer"] if best else None
        purchase_price = offer["price"] if offer else None
        if not offers:
            reasons.append("在庫不明（販売店の観測なし）")
        if official is None and purchase_price is None:
            reasons.append("価格欠落")
        ref_price = purchase_price if purchase_price is not None else official
        if rng and purchase_price is None:
            hi = max((v["price_range"]["high"] for v in c["sources"].values() if v.get("price_range") and v["price_range"].get("high")), default=None)
            ref_price = official if official is not None else hi
            reasons.append("価格範囲（上限で保守的に計算）")
        elif rng:
            reasons.append("価格範囲（上限で保守的に計算）")
        for o, i, m in stock_all:
            if not cnd.purchase_satisfies("new_unopened", o.get("item_condition")):
                stats["offer_condition_not_new_unopened"] += 1
        ref_costs, est_costs, cstat, ship_ok = _costs(cost_defaults, offer)
        ref_total, est_total = pc.costs_total(ref_costs), (pc.costs_total(est_costs) if est_costs else None)
        # 買取の価格: 選んだ組み合わせの買取。組み合わせが無いときは、候補と同じ商品の最良の買取（参考）
        if best and best["pick"]:
            ref_bb = best["pick"]
        else:
            ref_bb = (max(strong, key=lambda e: e[0]["price"]) if strong else None) or best_weak
        bbp = ref_bb[0]["price"] if ref_bb else None
        profit = {"price_gap": (bbp - ref_price) if (bbp is not None and ref_price is not None) else None,
                  "reference_profit": (bbp - ref_price - ref_total) if (bbp is not None and ref_price is not None and ref_total is not None) else None,
                  "reference_assumption": "送料 0 円の仮定を含む（確認していない）",
                  "estimated_profit": (bbp - ref_price - est_total) if (bbp is not None and ref_price is not None and est_total is not None and ship_ok) else None,
                  "fully_verified_profit": (bbp - ref_price - est_total) if (bbp is not None and ref_price is not None and est_total is not None and cstat == "all_verified") else None}
        net_ref = profit["estimated_profit"] if profit["estimated_profit"] is not None else profit["reference_profit"]
        rec_dt = pc.parse_dt(c.get("release_date")) if c.get("release_date") else None
        pre_release = bool(rec_dt and rec_dt > now)
        if pre_release:
            reasons.append("発売前")
        if not (best and best["pick"]):
            reasons.append("採用できる買取価格が無い（根拠・鮮度・運営会社・同一性・状態・色・購入先との組み合わせのいずれかを満たさない）" if ref_bb else "新品未開封の買取価格が未確認・期限切れ")
        conf = best["conf"] if best else None
        gate_ok = bool(best and best["gate_ok"])
        # --- 区分 ---
        res_unknown = bool(best and best["rank"] == 2)
        if ng and not stock and net_ref is not None and net_ref > 0:
            status, prio = "除外", "paused"
            reasons.append("転売目的の仕入れ不可の販売経路")
        elif net_ref is None:
            status, prio = "参考", "normal"
        elif net_ref < 0:
            status, prio, reasons = "除外", "paused", reasons + ["赤字"]
        else:
            if best and best["rank"] == 3:
                status, prio = "実行可能" + best["tier"], "profit_candidate"
            elif res_unknown:
                status, prio = "調査候補", "research"
                reasons.append("転売目的の仕入れ可否が未確認（UNKNOWN）。確認できるまで実行可能にしない")
                stats["research_resale_unknown"] += 1
            elif net_ref >= 5000:
                status = "監視候補"
                waits = {WAIT_STATES[o["stock_state"]] for o in waiting}
                prio = "lottery_wait" if "lottery_wait" in waits or pre_release else "restock_wait" if waits else "profit_candidate"
                if not offers:
                    reasons.append("購入側の在庫確認が必要")
                if conf and conf["gate_failures"]:
                    reasons.append("実行可能の必須条件が未達: " + "・".join(conf["gate_failures"]))
                elif offer and not ship_ok:
                    reasons.append("送料が未確認（確定利益・実行可能にしない）")
            else:
                status, prio = "参考", "normal"
        results.append({**c, "status": status, "reasons": reasons, "priority": prio, "net_estimated": net_ref, "profit": profit, "confidence": conf,
                        "best_buyback": bbp, "best_buyback_evidence": "strong" if (best and best["pick"]) or (ref_bb and ref_bb in strong) else "weak" if best_weak else None,
                        "purchase_price": purchase_price, "limits": rh.limits(bbp, est_total if est_total is not None else ref_total),
                        "over_list": bool(bbp and official and bbp > official), "independent_buyback_operators": (best["ops"] if best else len({e[3] for e in strong})),
                        "resale_status": resale_of.get(id(offer)) if offer else (perm.NG if ng else None), "executable": status.startswith("実行可能"), "notify": False,
                        "pairs_evaluated": len(evals)})
    results.sort(key=lambda r: (not r["status"].startswith("実行可能"), r["status"] != "監視候補", -(r.get("net_estimated") if r.get("net_estimated") is not None else -10 ** 9)))
    notif = [{"kind": "executable" if r["executable"] else "watch_candidate", "candidate_id": r["candidate_id"], "name": r.get("name"),
              "net_estimated": r.get("net_estimated"), "notify": False} for r in results if r["status"].startswith("実行可能") or r["status"] == "監視候補"]
    return {"candidates": results, "announcements": built["announcements"], "duplicates_removed": built["duplicates_removed"], "dropped": built["dropped"],
            "stats": stats, "notification_candidates": notif, "delivered": False, "permissions": permissions.label}
