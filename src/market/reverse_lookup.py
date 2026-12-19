# -*- coding: utf-8 -*-
"""買取価格から仕入れ先を逆引きする試作（ネットワークに出ない純粋な関数。正式な監視対象には追加しない）。

流れ: 買取情報の商品候補を発見 → 型番・JAN・容量・色を正規化 → 公式定価・現行価格・買取価格を区別して比較 →
価格差で優先順位 → 購入側の証拠（購入価格・在庫・購入条件・識別）がそろうかを確認 → 経費込みの利益 → 参考候補と実行可能候補を分離。

守ること:
- 買取価格が定価を上回るだけでは「実行可能」にしない。購入価格と在庫の実測（購入側の観測）が必要
- 既存の信頼度基準は緩めない: 実行可能 = 購入が現在可能（購入側の状態 buy_now）＋新品系の状態＋識別一致＋買取側が新品系の条件に一致＋
  経費がすべて数値。どれか欠ければ参考候補（確定利益にしない）
- 不明な経費は 0 円にしない。ポイント・クーポンは現金利益に足さない。販売・出品価格を買取価格に流用しない
- 発見した候補は参考候補として保持する。正式な監視対象への追加は別途判断（このモジュールは追加しない）
"""
from __future__ import annotations

import re
from datetime import datetime

from src.discovery.engine.extract.evidence import jan_ok
from src.market import profit_classes as pc
from src.market import stock_probe as sp

TIER_S, TIER_A, TIER_B, TIER_WATCH, TIER_NONE = "S", "A", "B", "watch", "none"
THRESHOLDS = ((30000, TIER_S), (10000, TIER_A), (5000, TIER_B))     # 経費込みの利益（円）
EXECUTABLE, REFERENCE = "executable", "reference"

_CAP = re.compile(r"(\d{2,4})\s*(GB|TB)", re.I)
_MODEL = re.compile(r"(?<![A-Za-z0-9])(M[A-Z0-9]{3}\d[A-Z]{1,2}/A|[A-Z]{2,5}-?\d{1,2}[A-Z0-9]{0,4}(?:-[A-Z0-9]+)?)(?![A-Za-z0-9])")
_COLORS = ("ブラック", "ホワイト", "シルバー", "ブルー", "ゴールド", "グリーン", "パープル", "レッド", "ピンク", "グレー",
           "ナイトスカイ", "コズミックオレンジ", "ディープブルー", "ミストブルー", "スペースブラック", "ライトゴールド", "クラウドホワイト")


def _nfkc(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKC", str(s or ""))


def normalize(name: str, *, model_number: str = "", jan: str = "") -> dict:
    """商品名などから、型番・JAN・容量・色を取り出す。取れなかった項目は空（推測で埋めない）。"""
    n = _nfkc(name)
    cap = _CAP.search(n)
    capacity = f"{int(cap.group(1))}{cap.group(2).upper()}" if cap else ""
    models = [m for m in _MODEL.findall(n) if not _CAP.fullmatch(m)]
    mn = _nfkc(model_number).strip()
    j = re.sub(r"\D", "", _nfkc(jan))
    if not j:
        m13 = re.search(r"(?<!\d)\d{13}(?!\d)", n)               # 商品名に13桁が含まれていれば JAN の候補（検証に通るものだけ採る）
        j = m13.group(0) if m13 else ""
    return {"name": n.strip(), "model_number": mn or (models[0] if models else ""), "capacity": capacity,
            "color": next((c for c in _COLORS if c in n), ""), "jan": j if jan_ok(j) else "",
            "jan_invalid": bool(j) and not jan_ok(j)}


def identity_key(norm: dict) -> str:
    """同一商品の候補キー。JAN があれば JAN、なければ型番＋容量＋色。名前の類似だけでは作らない（空）。"""
    if norm.get("jan"):
        return "jan:" + norm["jan"]
    if norm.get("model_number"):
        return "mn:" + "|".join((norm["model_number"], norm.get("capacity", ""), norm.get("color", "")))
    return ""


def gap_kinds(buyback: int | None, *, list_price: int | None = None, current_price: int | None = None) -> dict:
    """買取価格と、公式定価（発売時）・現行価格との差を、別々の値で返す（混ぜない）。"""
    def d(base):
        return buyback - base if isinstance(buyback, int) and isinstance(base, int) and base > 0 else None
    return {"over_list_price": d(list_price), "over_current_price": d(current_price)}


def tier_for(net: int | None) -> str:
    if net is None:
        return TIER_NONE
    for floor, t in THRESHOLDS:
        if net >= floor:
            return t
    return TIER_WATCH if net > 0 else TIER_NONE         # 利益が出ていても5,000円未満は監視候補。赤字は別の根拠（価格差・在庫変化）が要る


def evaluate(cand: dict, purchase: dict | None, now: datetime, defaults: dict) -> dict:
    """候補1件の評価。cand: {name, buyback_price, buyback_url, buyback_checked_at, buyback_condition, list_price?, current_price?}
    purchase（購入側の観測。無ければ None）: {price, url, entry（在庫履歴の1行）, condition, identity_ok, shipping, shipping_basis}。"""
    norm = normalize(cand.get("name", ""), model_number=cand.get("model_number", ""), jan=cand.get("jan", ""))
    key = identity_key(norm)
    out = {"key": key, "normalized": norm, "buyback_price": cand.get("buyback_price"), "buyback_url": cand.get("buyback_url"),
           "buyback_checked_at": cand.get("buyback_checked_at"), **gap_kinds(cand.get("buyback_price"),
           list_price=cand.get("list_price"), current_price=cand.get("current_price")),
           "level": REFERENCE, "tier": TIER_NONE, "net_profit": None, "missing": [], "purchase": None}
    if not key:
        out["missing"].append("identity_unconfirmed")                      # 名前の類似だけでは同一商品にしない
    if not pc._money(cand.get("buyback_price")):
        out["missing"].append("buyback_price")
    if cand.get("buyback_condition") not in pc.BUYBACK_COMPARABLE:
        out["missing"].append("buyback_condition_not_new")
    if purchase is None:
        out["missing"].append("purchase_price_and_stock")                  # 定価を上回る買取だけでは実行可能にしない
        spread = (out["over_current_price"] if out["over_current_price"] is not None else out["over_list_price"])
        out["tier"] = TIER_WATCH if isinstance(spread, int) and spread > 0 else TIER_NONE
        return out
    state = sp.buy_state(purchase.get("entry") or {}, now)
    costs = pc.build_costs(buy_shipping=purchase.get("shipping"), buy_shipping_basis=purchase.get("shipping_basis", ""),
                           defaults=defaults)
    net = pc.compute_net(purchase.get("price"), cand.get("buyback_price"), costs)
    out["purchase"] = {"price": purchase.get("price"), "url": purchase.get("url"), "buy_kind": state["kind"],
                       "checked_at": state.get("checked_at"), "valid_until": state.get("valid_until"),
                       "condition": purchase.get("condition"), "costs": costs, "cost_status": pc.cost_status(costs)}
    if state["kind"] != "buy_now":
        out["missing"].append("not_purchasable_now:" + state["kind"])
    if purchase.get("condition") not in pc.BUYBACK_COMPARABLE:
        out["missing"].append("purchase_condition_not_new")
    if not purchase.get("identity_ok"):
        out["missing"].append("purchase_identity_unconfirmed")
    if net is None:
        out["missing"].append("costs_unknown:" + ",".join(pc.unknown_costs(costs)))
    out["net_profit"] = net
    tier = tier_for(net)
    spread = out["over_current_price"] if out["over_current_price"] is not None else out["over_list_price"]
    if tier == TIER_NONE and ((isinstance(spread, int) and spread > 0) or state["kind"] == "restocked"):
        tier = TIER_WATCH                                # 利益は出ないが、価格差や在庫の復活があるものは監視候補
    if not out["missing"]:
        out["level"] = EXECUTABLE
    out["tier"] = tier
    return out


def rank(results: list[dict]) -> list[dict]:
    """実行可能 → 参考の順。同じ中では利益の大きい順（利益が計算できないものは最後）。"""
    order = {TIER_S: 0, TIER_A: 1, TIER_B: 2, TIER_WATCH: 3, TIER_NONE: 4}
    return sorted(results, key=lambda r: (r["level"] != EXECUTABLE, order[r["tier"]], -(r["net_profit"] or -10 ** 9)))


def discover(buyback_items: list[dict], known_keys: set, now: datetime, max_age_hours: float = 24.0) -> list[dict]:
    """買取情報から、まだ監視していない商品候補を作る（参考候補として保持するだけ。監視対象には加えない）。
    buyback_items: {name, price, url, fetched_at, condition, model_number?, jan?}。期限切れ・価格なし・識別できない行は捨てる。"""
    seen, out = {}, []
    for it in buyback_items:
        at = pc.parse_dt(it.get("fetched_at"))
        if at is None or (now - at).total_seconds() / 3600 > max_age_hours or at > now:
            continue
        norm = normalize(it.get("name", ""), model_number=it.get("model_number", ""), jan=it.get("jan", ""))
        key = identity_key(norm)
        if not key or key in known_keys or not pc._money(it.get("price")):
            continue
        # 同じ候補が複数の買取先にあれば、買取先ごとの価格を保持する（高い方に寄せない）
        cur = seen.setdefault(key, {"key": key, "normalized": norm, "buybacks": [], "status": "discovered_reference"})
        cur["buybacks"].append({"price": it["price"], "url": it.get("url"), "checked_at": it["fetched_at"],
                                "condition": it.get("condition") or pc.COND_UNKNOWN})
    out = list(seen.values())
    for c in out:
        c["max_price"] = max(b["price"] for b in c["buybacks"])
        c["independent_sources"] = len({(b["url"] or "").split("/")[2] if (b["url"] or "").count("/") > 2 else "" for b in c["buybacks"]})
    return sorted(out, key=lambda c: -c["max_price"])
