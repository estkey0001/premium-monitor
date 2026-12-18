# -*- coding: utf-8 -*-
"""既存の価格履歴（買取・公式）から、利益候補を逆引きする（ネットワークに出ない純粋な関数。内部分析専用）。

守ること:
- 日付ごとに照合する。過去の高い買取価格と、現在の低い（または別の日の）仕入れ価格を組み合わせない
  （「その日の買取」と「その日時点の公式価格」だけを比べる）
- 観測日数が足りない（既定 3 日未満）窓は、中央値・推移を計算しない（推測で補わない）
- 発売時定価（商品マスターの定価）と現行価格（公式の履歴の最新）を区別する
- 履歴の買取には状態（新品・未開封）の記録が無い。現在の観測（NPO）で状態が確認できたものだけを、新品系として扱う
- 購入可能（実行可能）にできるのは、購入側の実測（在庫・価格・条件）がそろい、転売目的の仕入れが禁止されていない経路だけ
- 経費は見積（設定値）。全経費が確認済みかは別に表示する
"""
from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta

from src.market import price_timeline as pt

MIN_DAYS = 3                                    # 窓の統計に必要な観測日数
SURGE_RATIO = 1.10                              # 直近の価格が、それ以前（8〜30日前）の中央値より10%以上高い
NARROW_RATIO = 0.5                              # 価格差が以前の半分未満に縮小
TIERS = ((30000, 0.80, "S"), (10000, 0.70, "A"), (5000, 0.0, "B"))
TARGETS = (0, 5000, 10000, 30000)
# 信頼度は固定値の対応表にしない（market/confidence.py が実際の証拠から計算する）
# 転売目的の仕入れ可否（購入経路の規約。UNKNOWN は「可」ではない）。規約の再調査（2026-12-17）による
RESALE_SOURCING = {"store.canon.jp": "NG", "sony.jp": "NG", "store.sony.jp": "NG", "nij.nikon.com": "UNKNOWN"}


def _day(v) -> date | None:
    s = str(v or "")[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def daily(points: list) -> dict:
    """{日付: その日の最後の価格}。価格が正でない・日付が読めない点は捨てる。"""
    out = {}
    for p in sorted((p for p in points or [] if isinstance(p, dict)), key=lambda p: str(p.get("at"))):
        d, pr = _day(p.get("at")), p.get("price")
        if d is not None and isinstance(pr, (int, float)) and not isinstance(pr, bool) and pr > 0:
            out[d] = int(pr)
    return out


def window(dm: dict, today: date, days: int) -> dict:
    vals = [v for d, v in dm.items() if today - timedelta(days=days) < d <= today]
    n = len(vals)
    base = {"days": days, "observed_days": n, "sufficient": n >= MIN_DAYS}
    if n == 0:
        return {**base, "min": None, "median": None, "max": None}
    if n < MIN_DAYS:                              # 観測が足りない窓は中央値を出さない（最小・最大も参考値）
        return {**base, "min": min(vals), "median": None, "max": max(vals)}
    return {**base, "min": min(vals), "median": int(statistics.median(vals)), "max": max(vals)}


def official_asof(retail: dict, msrp, d: date):
    """その日時点の公式価格と根拠。公式の履歴にその日以前の点が無いときは発売時定価（商品マスター）で、根拠を分ける。"""
    prior = [x for x in retail if x <= d]
    if prior:
        return retail[max(prior)], "official_history"
    if isinstance(msrp, (int, float)) and msrp > 0:
        return int(msrp), "current_only"        # 商品マスターの retail_price は現在の公式価格（発売時定価ではない）
    return None, "none"


def over_list_days(bb: dict, retail: dict, msrp, today: date, days: int) -> list:
    out = []
    for d in sorted(bb):
        if today - timedelta(days=days) < d <= today:
            off, basis = official_asof(retail, msrp, d)
            if off is not None and bb[d] > off:
                out.append({"date": d.isoformat(), "buyback": bb[d], "official": off, "basis": basis, "gap": bb[d] - off})
    return out


def surge(bb: dict, today: date) -> dict | None:
    recent = [v for d, v in bb.items() if today - timedelta(days=3) < d <= today]
    prior = [v for d, v in bb.items() if today - timedelta(days=30) < d <= today - timedelta(days=7)]
    if not recent or len(prior) < MIN_DAYS:
        return None
    base = statistics.median(prior)
    cur = max(recent)
    return {"current": cur, "prior_median_8_30d": int(base), "ratio": round(cur / base, 3)} if cur >= base * SURGE_RATIO else None


def gap_trend(bb: dict, retail: dict, msrp, today: date) -> dict | None:
    """現在の価格差（その日の買取 − その日時点の公式）と、14〜30日前の価格差の平均。縮小しているか。"""
    def gap(d):
        off, _ = official_asof(retail, msrp, d)
        return None if off is None else bb[d] - off
    if not bb:
        return None
    last = max(bb)
    cur = gap(last)
    old = [g for d in bb if today - timedelta(days=30) < d <= today - timedelta(days=14) and (g := gap(d)) is not None]
    if cur is None or len(old) < MIN_DAYS:
        return None
    base = statistics.mean(old)
    return {"current_gap": cur, "gap_14_30d_mean": int(base), "narrowed": base > 0 and cur < base * NARROW_RATIO}


def limits(sell, costs_total) -> dict:
    """損益分岐の仕入れ価格と、目標利益ごとの仕入れ上限。経費が不明なら None。"""
    if not sell or costs_total is None:
        return {f"max_buy_for_{t}": None for t in TARGETS}
    return {f"max_buy_for_{t}": int(sell - costs_total - t) for t in TARGETS}


def _age_h(at, now):
    from src.market import profit_classes as _pc
    t = _pc.parse_dt(at)
    if t is None:
        return None
    h = (now - t).total_seconds() / 3600
    return None if h < -0.1 else max(0.0, h)            # 未来の日時（時計の誤り・不正）は鮮度を確認できない（新しいものとして扱わない）


BUYBACK_FRESH_H = 24
BUY_FRESH_H = 24


def count_operators(observations: list) -> int:
    """独立した買取先の数 = 運営会社の数（店舗名の数ではない）。運営会社が分からない取得元・重複した転載は数えない。"""
    from src.collectors import buyback_rudeya_items as br
    ops = set()
    for o in observations or []:
        st = br.STORE_MASTER.get(str((o or {}).get("source_id") or ""))
        if st:
            ops.add(st["operator"])
    return len(ops)


def tier(net, confidence) -> str:
    if net is None:
        return "none"
    for floor, conf, t in TIERS:
        if net >= floor and (confidence or 0) >= conf:
            return t
    return "below"


def resale_status(url_or_domain: str, registry: dict | None = None, now=None, category: str | None = None) -> str:
    """転売目的の仕入れ可否（OK / NG / UNKNOWN）。OK は台帳（config/resale_sourcing.yaml）に根拠つきで載っている経路だけ。UNKNOWN は可ではない。"""
    from src.market import permissions as perm
    return perm.resale_for_url(url_or_domain, registry, now, category)


def analyze_product(p: dict, bb_series: dict, retail_pts: list, current_sell: dict | None, acquisition: dict | None,
                    costs_total, now: datetime, history_comparable=None, resale_registry: dict | None = None, permit=None,
                    independent_operators: int = 0) -> dict:
    """1商品の逆引き（送料が確認できない利益は「参考利益」。実行可能は見積経費込みの利益と、必須条件の充足が要る）。bb_series: {取得元: 点の一覧}（取得元ごとに別。混ぜない）。current_sell: NPO の現在の買取観測（状態確認済み）。"""
    today = now.date()
    retail = daily(retail_pts)
    msrp = p.get("retail_price")
    per_source = {}
    for src, pts in (bb_series or {}).items():
        dm = daily(pts)
        if not dm:
            continue
        per_source[src] = {"last_date": max(dm).isoformat(), "last_price": dm[max(dm)],
                           "windows": {str(w): window(dm, today, w) for w in (7, 30, 90)},
                           "over_list_30d": pt.classify_over_list(p, dm, retail, today, 30, comparable=history_comparable or (lambda d: False)),
                           "over_list_90d": pt.classify_over_list(p, dm, retail, today, 90, comparable=history_comparable or (lambda d: False)),
                           "surge": surge(dm, today), "gap_trend": gap_trend(dm, retail, msrp, today), "_dm": dm}
    fresh = {s: v for s, v in per_source.items() if (today - date.fromisoformat(v["last_date"])).days <= 3}
    best_src = max(fresh, key=lambda s: fresh[s]["last_price"]) if fresh else None
    sell = fresh[best_src]["last_price"] if best_src else None
    cur_official = retail[max(retail)] if retail else None
    official_basis = "official_history" if retail else ("config_msrp" if msrp else "none")
    official = cur_official if cur_official else (int(msrp) if msrp else None)
    net_ref = (sell - official - costs_total) if (sell and official and costs_total is not None) else None       # 送料 0 円の仮定を含む参考の利益
    from src.market import condition as cnd
    cs = current_sell or {}
    age_cs = _age_h(cs.get("observed_at"), now)
    ts_ok = age_cs is not None and age_cs <= BUYBACK_FRESH_H                                     # 未来・不正・期限切れの観測日時は確認済みにしない
    cond_ok = bool(current_sell) and cnd.is_buyback_target(cs.get("condition"))                  # 新品未開封と確認できた買取だけ。欠落・曖昧な前方一致・補完はしない
    exact = cs.get("is_exact_product_match") is True
    evidence_ok = bool(cs.get("item_url") or cs.get("evidence") in ("item", "list_row_unique"))
    price_ok = isinstance(cs.get("price"), (int, float)) and not isinstance(cs.get("price"), bool) and cs.get("price") > 0
    permitted = bool(current_sell) and callable(permit) and bool(permit(cs))                     # 利用許可は正式な台帳から（観測があるだけでは許可にしない）
    obs_valid = bool(cond_ok and exact and evidence_ok and ts_ok and price_ok and permitted)
    observed_buyback = int(cs["price"]) if obs_valid else None
    acq = acquisition or {}
    buy = (acq.get("buy") or {})
    purchasable = bool(acq.get("buy_now"))
    buy_age = _age_h(buy.get("stock_checked_at") or buy.get("last_checked_at"), now)          # 在庫の確認時刻（未来・不正は確認できない）
    price_age = _age_h(buy.get("price_observed_at"), now)                                    # 価格の確認時刻は独立。在庫の確認時刻で代用しない（在庫だけの再確認で価格の鮮度を延ばさない）
    buy_price_confirmed = bool(buy.get("price")) and buy_age is not None and buy_age <= BUY_FRESH_H and price_age is not None and price_age <= BUY_FRESH_H
    asell = acq.get("sell") or {}
    from src.market import observation_id as oid
    ok_key = oid.observation_key(cs)
    id_gaps = oid.identity_gaps(cs, p) if cs else ["no_observation"]
    identity_complete = not id_gaps
    # 同一観測: 観測キー（商品・取得元・価格種別・価格・状態・取得日時・根拠）が両方にあり一致するときだけ。店舗名と価格だけの一致は同一とみなさない
    same_obs = bool(obs_valid and ok_key and asell.get("obs_key") and asell.get("obs_key") == ok_key)
    resale = resale_status(buy.get("source_url") or buy.get("store"), resale_registry, now, p.get("category") or p.get("genre"))
    # 見積経費込みの利益: 購入できる在庫があり、送料が公式の根拠つきで確認でき、同一の買取観測で、購入側の集計の純利益が出ているとき
    ship_ok = bool(purchasable and acq.get("cost_status") in ("estimate_included", "all_verified"))
    est_profit = acq.get("net_profit") if (ship_ok and same_obs and identity_complete and isinstance(acq.get("net_profit"), int) and not isinstance(acq.get("net_profit"), bool)) else None
    ver_profit = est_profit if acq.get("cost_status") == "all_verified" else None
    conditions_match = bool(purchasable and obs_valid and cnd.purchase_satisfies(cs.get("condition"), buy.get("condition")))
    pcol, ocol = str(p.get("color") or "").lower(), str(cs.get("color") or "").lower()
    facts = {"jan_match": bool(exact and p.get("jan_code")), "model_match": bool(exact and p.get("model_number")), "identity_ok": exact,
             "capacity_ok": True if exact else None,
             "color_ok": (True if (cs.get("color_scope") == "any" or (pcol and pcol == ocol) or (not pcol and not ocol)) else (None if not (pcol and ocol) else False)) if exact else None,
             "region_ok": True if cs.get("region") == "domestic" else None, "condition_new_ok": cond_ok,
             "buyback_evidence_ok": bool(exact and evidence_ok),
             "buyback_fresh_ok": ts_ok, "buyback_age_h": age_cs,
             "stock_ok": purchasable, "stock_age_h": buy_age, "price_confirmed": bool(purchasable and buy_price_confirmed),
             "resale_ok": resale == "OK", "shipping_confirmed": ship_ok, "costs_numeric": est_profit is not None, "costs_status": acq.get("cost_status"),
             "permitted": permitted, "purchase_conditions_ok": bool(acq.get("class") == "C" and conditions_match), "buyback_conditions_ok": cond_ok,
             "independent_sources": int(independent_operators or 0), "retail_item_url_ok": bool(buy.get("source_url") or buy.get("url"))}
    from src.market import confidence as cf
    conf = cf.compute(facts)
    rec = {"product_id": p["id"], "name": p.get("name"), "category": p.get("genre"),
           "msrp_config": msrp, "official_current": cur_official, "official_basis": official_basis,
           "sources": {s: {k: v for k, v in d.items() if k != "_dm"} for s, d in per_source.items()},
           "best_source": best_src, "current_buyback": sell, "reference_buyback": sell, "observed_buyback": observed_buyback,
           "observed_buyback_valid": obs_valid, "identity_complete": identity_complete, "identity_gaps": id_gaps, "obs_key": ok_key, "permitted": permitted, "same_observation": same_obs, "conditions_match": conditions_match,
           "buyback_observed": bool(sell or current_sell), "buy_price_confirmed": buy_price_confirmed, "independent_operators": int(independent_operators or 0),
           "independent_sources_fresh": len(fresh),
           "buyback_condition_confirmed": cond_ok, "confidence": conf["confidence"], "confidence_detail": conf,
           "est_costs_total": costs_total, "price_gap": (sell - official) if (sell and official) else None, "reference_profit": net_ref,
           "estimated_profit": est_profit, "verified_profit": ver_profit,
           "net_estimated": est_profit if est_profit is not None else net_ref, "tier_by_net": cf.tier(est_profit, conf),
           "limits": limits(sell, costs_total), "purchasable_now": purchasable, "resale_sourcing": resale,
           "actual_buy_price": buy.get("price") if purchasable else None,
           "buy_channel": (buy.get("channel") or "") if purchasable else "", "buy_url": (buy.get("source_url") or buy.get("url") or "") if purchasable else "",
           "any_over_list_30d": any(v["over_list_30d"]["achievement"] for v in per_source.values()),
           "any_over_list_90d": any(v["over_list_90d"]["achievement"] for v in per_source.values()),
           "ref_over_list_30d": any(v["over_list_30d"]["reference_only"] or v["over_list_30d"]["not_comparable"] for v in per_source.values()),
           "ref_over_list_90d": any(v["over_list_90d"]["reference_only"] or v["over_list_90d"]["not_comparable"] for v in per_source.values()),
           "price_kinds": pt.price_kinds(p, today), "future": pt.scenarios(sell, p, costs_total, today),
           "any_surge": any(v["surge"] for v in per_source.values()),
           "narrowed": any((v["gap_trend"] or {}).get("narrowed") for v in per_source.values()),
           "availability": (acq.get("diagnostics") or {}).get("availability") or "", "acq_class": acq.get("class")}
    rec["status"], rec["status_reason"] = classify(rec)
    return rec


def classify(r: dict) -> tuple[str, str]:
    """実行可能 / 監視 / 参考 / 除外。購入可能でない商品を、S・A・B の実行可能に入れない。"""
    net = r.get("net_estimated")
    if r.get("current_buyback") is None:
        return "除外", "買取価格が古い・観測なし"
    if net is None:
        return "参考", "公式価格または経費が不明"
    if net < 0:
        return "除外", "赤字"
    if r.get("resale_sourcing") == "NG" and r.get("purchasable_now"):
        return "除外", "転売目的の仕入れ不可の経路"
    t = r.get("tier_by_net")
    if (r.get("purchasable_now") and r.get("observed_buyback_valid") and r.get("same_observation") and r.get("permitted") and r.get("conditions_match") and r.get("identity_complete")
            and r.get("buyback_condition_confirmed") and r.get("resale_sourcing") == "OK" and t in ("S", "A", "B")):
        return "実行可能" + t, "必須条件（識別・根拠・鮮度・仕入れ可・送料確認）を満たし、信頼度基準を満たす"
    if r.get("purchasable_now") and r.get("resale_sourcing") == "UNKNOWN" and (r.get("net_estimated") or 0) >= 5000:
        return "参考", "転売目的の仕入れ可否が未確認（UNKNOWN）。確認できるまで実行可能にしない"
    if str(r.get("availability") or "").startswith(("LOTTERY", "PREORDER")) or r.get("acq_class") == "B":
        return "監視", "抽選・予約・再入荷待ち"
    return "参考", "購入条件または買取条件が未確認" if net >= 0 else "除外"


def funnel(recs: list) -> dict:
    """段階ごとの商品数。前の段階を満たさない商品を、後の段階に数えない（買取観測があるだけでは利益比較済みにしない。参考利益・購入不能は実行可能の閾値から分離）。"""
    ex = [r for r in recs if str(r.get("status", "")).startswith("実行可能")]
    ref_ge = lambda n, rs: sum(1 for r in rs if (r.get("reference_profit") or -10**9) >= n)      # noqa: E731
    est = lambda r: r.get("estimated_profit")                                                       # noqa: E731
    return {"monitored": len(recs),
            "buyback_observed": sum(1 for r in recs if r.get("buyback_observed")),
            "valid_new_buyback": sum(1 for r in recs if r.get("observed_buyback_valid")),
            "buy_price_confirmed": sum(1 for r in recs if r.get("buy_price_confirmed")),
            "reference_comparable": sum(1 for r in recs if r.get("buy_price_confirmed") and (r.get("observed_buyback_valid") or r.get("reference_buyback"))),
            "purchasable_now": sum(1 for r in recs if r.get("purchasable_now")),
            "conditions_match": sum(1 for r in recs if r.get("conditions_match")),
            "profit_computable": sum(1 for r in recs if est(r) is not None),
            "est_black": sum(1 for r in recs if (est(r) or 0) > 0),
            "verified_black": sum(1 for r in recs if (r.get("verified_profit") or 0) > 0 and r.get("est_costs_total") is not None),
            "executable_ge_5000": sum(1 for r in ex if (est(r) or 0) >= 5000), "executable_ge_10000": sum(1 for r in ex if (est(r) or 0) >= 10000),
            "executable_ge_30000": sum(1 for r in ex if (est(r) or 0) >= 30000),
            "independent_ge_2": sum(1 for r in recs if (r.get("independent_operators") or 0) >= 2),
            "lottery_or_restock_watch": sum(1 for r in recs if r.get("status") == "監視"),
            "reference_profit_ge_5000": ref_ge(5000, recs), "reference_profit_ge_10000": ref_ge(10000, recs), "reference_profit_ge_30000": ref_ge(30000, recs),
            "not_purchasable_reference_ge_5000": ref_ge(5000, [r for r in recs if not r.get("purchasable_now")])}
