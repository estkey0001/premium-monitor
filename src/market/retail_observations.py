# -*- coding: utf-8 -*-
"""販売店ごとの購入側の観測（価格・在庫・条件）。公式価格1件に複数の販売店価格を上書きしない。

1観測 = 1商品 × 1販売店 × 1回の取得。保持する項目:
  product_id / store_id / model_number / jan / capacity / color / condition / price_tax_included / shipping_jpy /
  shipping_basis / purchase_limit / membership_required / stock_state / stock_evidence /
  price_observed_at / stock_checked_at / url
最安値の選択（pick_cheapest）は、価格・在庫・条件が「同じ商品の同じ販売経路の同じ1行」に属するものだけを比べる。
- 商品の識別（型番・JAN・容量・色・版）が対象と一致しない／確認できない行は採らない（類似度では確定しない）
- 在庫は effective_state（期限内の在庫あり）だけ。価格の観測時刻・在庫の確認時刻がどちらも hours 以内
- 状態（condition）が新品系でない・不明の行は採らない（補完しない）
- 他店の中央値から大きく外れる価格（price_anomaly）は採らず、理由を残す
- 送料が不明の行は shipping_jpy を None のままにする（0円にしない）
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime, timedelta
from pathlib import Path

from src.market import availability_classifier as ac

SCHEMA = "retail_observations/1"
OBS_KEYS = ("product_id", "store_id", "model_number", "jan", "capacity", "color", "condition", "price_tax_included",
            "shipping_jpy", "shipping_basis", "purchase_limit", "membership_required", "stock_state", "stock_evidence",
            "price_observed_at", "stock_checked_at", "url")
ANOMALY_RATIO = 0.5          # 他店の中央値から 50% 以上外れた価格は異常として採らない（3店以上の価格があるときだけ判定）


def make_observation(**kw) -> dict:
    o = {k: kw.get(k) for k in OBS_KEYS}
    o["stock_state"] = o["stock_state"] or ac.UNKNOWN
    return o


def history_key(o: dict) -> str:
    """在庫履歴のキー。販売店ごとに別の行（channel_id が store_id になる）。"""
    return f"retail:{o['product_id']}:{o['store_id']}"


def to_history_observation(o: dict, store_name: str = "") -> dict | None:
    """update_stock_history の観測に変換する。在庫の根拠（確認時刻）が無い・状態が不明の観測は履歴に入れない。"""
    state = {ac.IN_STOCK: "IN_STOCK", ac.OUT_OF_STOCK: "OUT_OF_STOCK", ac.PREORDER: "RESERVATION"}.get(o.get("stock_state"))
    if not state or not o.get("stock_checked_at"):
        return None
    return {"key": history_key(o), "product_id": o["product_id"], "product_name": "", "category": "",
            "store": store_name or o["store_id"], "source_type": "retail_store", "event_type": "", "variant": "",
            "condition": o.get("condition") or "", "state": state, "observed_at": o["stock_checked_at"],
            "price": o.get("price_tax_included"), "price_observed_at": o.get("price_observed_at") or "",
            "url": o.get("url") or "", "source_url": o.get("url") or "", "purchase_limit": o.get("purchase_limit") or "",
            "store_id": o["store_id"], "model_number": o.get("model_number") or "", "jan": o.get("jan") or "",
            "capacity": o.get("capacity") or "", "color": o.get("color") or "",
            "shipping_jpy": o.get("shipping_jpy"), "shipping_basis": o.get("shipping_basis") or "",
            "membership_required": o.get("membership_required"), "stock_evidence": o.get("stock_evidence") or ""}


def _dt(v):
    from src.market.stock_history import _dt as parse
    return parse(v)


def identity_matches(o: dict, target: dict) -> tuple[bool, str]:
    """対象商品（model_number / jan / capacity / color 等）との一致。対象にある項目が観測に無ければ不一致扱い。"""
    for k, want in (target or {}).items():
        if not want:
            continue
        got = o.get(k)
        if not got:
            return False, f"identity_unverified:{k}"
        if str(got).strip().upper() != str(want).strip().upper():
            return False, f"identity_mismatch:{k}"
    return True, ""


def price_anomaly(price: int, all_prices: list) -> bool:
    """全店（自分を含む）の価格の中央値から ANOMALY_RATIO 以上外れたら異常。3店未満は判定しない。"""
    others = all_prices
    if len(others) < 3 or not price:
        return False
    med = statistics.median(others)
    return med > 0 and abs(price - med) / med >= ANOMALY_RATIO


def pick_cheapest(observations: list, target: dict, now: datetime, hours: float = 24.0,
                  condition_ok=lambda c: c in ("new", "new_unopened")):
    """(採った観測, 見送った観測と理由の一覧)。価格・在庫・条件は採った1行の値だけ。"""
    skipped, cand = [], []
    for o in observations:
        def skip(why, o=o):
            skipped.append({"store_id": o.get("store_id"), "reason": why})
        ok, why = identity_matches(o, target)
        if not ok:
            skip(why); continue
        if not isinstance(o.get("price_tax_included"), int) or o["price_tax_included"] <= 0:
            skip("no_price"); continue
        pa, ca = _dt(o.get("price_observed_at")), _dt(o.get("stock_checked_at"))
        if pa is None or ca is None or now - pa > timedelta(hours=hours) or now - ca > timedelta(hours=hours):
            skip("stale_or_untimed"); continue
        if ac.effective_state(o.get("stock_state") or ac.UNKNOWN, ca, now) != ac.IN_STOCK:
            skip("not_in_stock_now"); continue
        if not condition_ok(o.get("condition") or ""):
            skip("condition_not_new"); continue
        if o.get("membership_required") is True:
            skip("membership_required"); continue
        allp = [x["price_tax_included"] for x in observations if isinstance(x.get("price_tax_included"), int)]
        if price_anomaly(o["price_tax_included"], allp):
            skip("price_anomaly"); continue
        cand.append(o)
    if not cand:
        return None, skipped
    return min(cand, key=lambda o: (o["price_tax_included"], o.get("store_id") or "")), skipped


def save(path: Path, observations: list, now: datetime) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": SCHEMA, "generated_at": now.isoformat(timespec="seconds"),
                                "observations": observations}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def load(path: Path) -> list:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [o for o in d.get("observations") or [] if isinstance(o, dict)] if d.get("schema") == SCHEMA else []
