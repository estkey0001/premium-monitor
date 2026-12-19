# -*- coding: utf-8 -*-
"""実行可能な候補の信頼度（実際の証拠から計算する。固定値を使わない）。

- 必須条件（gate）が 1 つでも欠けたら実行可能にしない（他の項目の高い点数で相殺できない）。信頼度は上限 0.50 に抑える。
- 点数（score）は、項目ごとの重みと、その項目を満たした根拠の合計（合計 1.00）。内訳（breakdown）と根拠（basis）を返す。
- 区分: S = 見積利益 3 万円以上かつ信頼度 0.80 以上／A = 1 万円以上かつ 0.70 以上／B = 5,000 円以上（信頼度の下限なし。ただし必須条件を満たす）。
"""
from __future__ import annotations

WEIGHTS = {
    "id_jan": 0.15, "id_model": 0.15, "capacity": 0.07, "color": 0.06, "region": 0.05, "condition_new": 0.06,
    "buyback_item_evidence": 0.10, "buyback_fresh": 0.06, "stock_fresh": 0.06, "purchase_conditions": 0.05, "buyback_conditions": 0.04,
    "independent_sources": 0.08, "costs_verified": 0.05, "retail_item_url": 0.02,
}
assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9
GATES = ("identity", "capacity", "color", "region", "condition_new", "buyback_evidence", "buyback_fresh", "stock_in_stock_fresh", "price_confirmed",
         "resale_ok", "shipping_confirmed", "costs_numeric", "permitted")
CAP_WHEN_GATE_FAILS = 0.50


def compute(f: dict) -> dict:
    """f: 証拠の事実（True/False/None と数値）。None・欠落は「確認できていない」で、満たしたことにしない。"""
    earned = {}

    def part(k, frac, basis):
        earned[k] = {"weight": WEIGHTS[k], "earned": round(WEIGHTS[k] * max(0.0, min(1.0, frac)), 4), "basis": basis}

    part("id_jan", 1.0 if f.get("jan_match") is True else 0.0, "JAN が両方にあり一致" if f.get("jan_match") is True else "JAN の一致を確認できない")
    part("id_model", 1.0 if f.get("model_match") is True else 0.0, "型番が両方にあり一致" if f.get("model_match") is True else "型番の一致を確認できない")
    part("capacity", 1.0 if f.get("capacity_ok") is True else 0.0, "容量が一致" if f.get("capacity_ok") is True else "容量の一致を確認できない")
    part("color", 1.0 if f.get("color_ok") is True else 0.0, f.get("color_basis") or "色の一致・対象を確認できない")
    part("region", 1.0 if f.get("region_ok") is True else 0.0, "国内版の確認" if f.get("region_ok") is True else "国内版・海外版を確認できない")
    part("condition_new", 1.0 if f.get("condition_new_ok") is True else 0.0, "新品・未開封" if f.get("condition_new_ok") is True else "新品・未開封を確認できない")
    part("buyback_item_evidence", 1.0 if f.get("buyback_evidence_ok") is True else 0.0, "採用した買取価格の商品単位の根拠" if f.get("buyback_evidence_ok") is True else "採用した買取価格に商品単位の根拠が無い")
    age = f.get("buyback_age_h")
    part("buyback_fresh", (1.0 - min(age, 24.0) / 24.0 * 0.5) if isinstance(age, (int, float)) and age <= 24.0 else 0.0,
         f"買取の取得から {age:.1f} 時間" if isinstance(age, (int, float)) else "買取の取得日時が無い")
    sa = f.get("stock_age_h")
    part("stock_fresh", (1.0 - min(sa, 3.0) / 3.0 * 0.5) if isinstance(sa, (int, float)) and sa <= 3.0 else 0.0,
         f"在庫の確認から {sa:.1f} 時間" if isinstance(sa, (int, float)) else "在庫の確認日時が無い")
    part("purchase_conditions", 1.0 if f.get("purchase_conditions_ok") is True else 0.0, "購入条件を確認" if f.get("purchase_conditions_ok") is True else "購入条件を確認できない")
    part("buyback_conditions", 1.0 if f.get("buyback_conditions_ok") is True else 0.0, "買取条件を確認" if f.get("buyback_conditions_ok") is True else "買取条件を確認できない")
    n = int(f.get("independent_sources") or 0)
    part("independent_sources", 0.5 if n == 1 else 1.0 if n >= 2 else 0.0, f"運営会社が確認できた独立した買取先 {n} 社")
    cs = f.get("costs_status")
    part("costs_verified", 1.0 if cs == "all_verified" else 0.4 if cs == "estimate_included" else 0.0, f"経費の確認状況: {cs or 'unknown'}")
    part("retail_item_url", 1.0 if f.get("retail_item_url_ok") is True else 0.0, "購入先の商品単位の URL" if f.get("retail_item_url_ok") is True else "購入先の商品単位の URL が無い")
    score = round(sum(e["earned"] for e in earned.values()), 4)
    gate_map = {"identity": f.get("identity_ok"), "capacity": f.get("capacity_ok"), "color": f.get("color_ok"), "region": f.get("region_ok"),
                "condition_new": f.get("condition_new_ok"), "buyback_evidence": f.get("buyback_evidence_ok"), "buyback_fresh": f.get("buyback_fresh_ok"),
                "stock_in_stock_fresh": f.get("stock_ok"), "price_confirmed": f.get("price_confirmed"), "resale_ok": f.get("resale_ok"),
                "shipping_confirmed": f.get("shipping_confirmed"), "costs_numeric": f.get("costs_numeric"), "permitted": f.get("permitted")}
    failures = [g for g in GATES if gate_map.get(g) is not True]
    capped = bool(failures)
    final = min(score, CAP_WHEN_GATE_FAILS) if capped else score
    return {"score": score, "confidence": round(final, 4), "gate_failures": failures, "capped_by_gate": capped, "breakdown": earned}


def tier(net, conf: dict) -> str:
    """区分。必須条件に欠けがあれば none（実行可能にしない）。net は見積経費込みの利益（送料確認済み）。"""
    if net is None or conf["gate_failures"]:
        return "none"
    c = conf["confidence"]
    if net >= 30000 and c >= 0.80:
        return "S"
    if net >= 10000 and c >= 0.70:
        return "A"
    if net >= 5000:
        return "B"
    return "below"
