# -*- coding: utf-8 -*-
"""販売店ごとの購入側の観測（価格・在庫・条件）。公式価格1件に複数の販売店価格を上書きしない。

1観測 = 1商品 × 1販売店 × 1回の取得。保持する項目:
  product_id / store_id / expected_*（設定値: 型番・JAN・容量・色）/ observed_*（ページに書かれていた値）/ identity_status /
  condition / price_tax_included / price_tax_basis / shipping_jpy / shipping_basis / purchase_limit / membership_required /
  stock_state / stock_evidence / price_observed_at / stock_checked_at / attempted_at / attempt_ok / url
設定値と観測値を分ける。設定値を、ページで確認済みの値として保存しない。
最安値の選択は purchase_eligibility.choose（購入側の唯一の適格性規則）を使う。
公開範囲は publication_guard が決める（非公開の既定。公開許可のない価格は公開側のファイルに出さない）。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from src.market import availability_classifier as ac

SCHEMA = "retail_observations/1"
IDENT = ("model_number", "jan", "capacity", "color")
OBS_KEYS = (("product_id", "store_id") + tuple(f"expected_{k}" for k in IDENT) + tuple(f"observed_{k}" for k in IDENT) +
            ("identity_status", "condition", "price_tax_included", "price_tax_basis", "shipping_jpy", "shipping_basis",
             "purchase_limit", "membership_required", "stock_state", "stock_evidence", "price_observed_at",
             "stock_checked_at", "attempted_at", "attempt_ok", "url", "fetched_at", "parsed_at", "from_cache"))


def make_observation(**kw) -> dict:
    o = {k: kw.get(k) for k in OBS_KEYS}
    o["stock_state"] = o["stock_state"] or ac.UNKNOWN
    return o


def history_key(o: dict) -> str:
    """在庫履歴のキー。販売店ごとに別の行（channel_id が store_id になる）。"""
    return f"retail:{o['product_id']}:{o['store_id']}"


def to_history_observation(o: dict, store_name: str = "") -> dict | None:
    """update_stock_history の観測に変換する。取得に成功したページ（attempt_ok）の観測だけ。
    在庫の状態が分からないページ（unknown）も unknown として残す（過去の在庫ありを上書きして復活させない）。"""
    if not o.get("attempt_ok") or not o.get("attempted_at"):
        return None
    state = {ac.IN_STOCK: "IN_STOCK", ac.OUT_OF_STOCK: "OUT_OF_STOCK", ac.PREORDER: "RESERVATION"}.get(o.get("stock_state"), "UNKNOWN")
    at = o.get("stock_checked_at") or o["attempted_at"]
    h = {"key": history_key(o), "product_id": o["product_id"], "product_name": "", "category": "",
         "store": store_name or o["store_id"], "source_type": "retail_store", "event_type": "", "variant": "",
         "condition": o.get("condition") or "", "state": state, "observed_at": at,
         "price": o.get("price_tax_included"), "price_observed_at": o.get("price_observed_at") or "",
         "url": o.get("url") or "", "source_url": o.get("url") or "", "purchase_limit": o.get("purchase_limit") or ""}
    for k in ("store_id", "identity_status", "price_tax_basis", "shipping_jpy", "shipping_basis", "membership_required",
              "stock_evidence", "fetched_at", "parsed_at", "from_cache") + tuple(f"expected_{k}" for k in IDENT) + tuple(f"observed_{k}" for k in IDENT):
        h[k] = o.get(k)
    return h


def to_row(o: dict) -> dict:
    """適格性の判定に渡す行（在庫履歴の行と同じ形）。"""
    h = to_history_observation(o) or {}
    h = dict(h)
    h["last_checked_at"] = h.get("observed_at") or ""
    h["latest_attempt_at"] = o.get("attempted_at")
    h["latest_attempt_ok"] = bool(o.get("attempt_ok")) and o.get("stock_state") != ac.UNKNOWN
    return h


def pick_cheapest(observations: list, target: dict, now: datetime, hours: float = 24.0, registry: dict | None = None,
                  stock_ttl_hours: float | None = None):
    """(採った観測, 見送った観測と理由の一覧)。価格・在庫・条件・識別は採った1行の値だけ。購入側の適格性の規則は1か所。"""
    from src.market import purchase_eligibility as pe
    rows = [to_row(o) for o in observations]
    best, results = pe.choose([r for r in rows if r], now=now, price_hours=hours, stock_ttl_hours=stock_ttl_hours,
                              target=target, registry=registry)
    skipped = [{"store_id": x["row"].get("store_id"), "reason": x["reasons"][0]} for x in results if not x["eligible"]]
    chosen = next((o for o, r in zip(observations, rows) if best is not None and r is best), None)
    return chosen, skipped


def save(path: Path, observations: list, now: datetime, suppressed: dict | None = None) -> None:
    """保存する。suppressed は保存しなかった行の件数（理由の区分 → 件数）だけ。価格・URL・商品の情報は入れない。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    d = {"schema": SCHEMA, "generated_at": now.isoformat(timespec="seconds"), "observations": observations}
    if suppressed:
        d["suppressed_counts"] = {str(k): int(v) for k, v in suppressed.items()}
    path.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def load(path: Path) -> list:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [o for o in d.get("observations") or [] if isinstance(o, dict)] if d.get("schema") == SCHEMA else []


def attach_latest_attempts(history_rows: list, observations: list) -> list:
    """在庫履歴の行に、その販売店・商品の「最新の取得の結果」（latest_attempt_at / latest_attempt_ok）を付ける。
    最新の取得が失敗・不明なら ok=False になり、過去の在庫あり（履歴）を購入判断に復活させない根拠になる。"""
    latest: dict = {}
    for o in observations:
        if not o.get("attempted_at"):
            continue
        k = history_key(o)
        if k not in latest or str(o["attempted_at"]) > str(latest[k]["attempted_at"]):
            latest[k] = o
    out = []
    for r in history_rows:
        o = latest.get(r.get("key"))
        if o is not None:
            r = dict(r, latest_attempt_at=o["attempted_at"],
                     latest_attempt_ok=bool(o.get("attempt_ok")) and o.get("stock_state") != ac.UNKNOWN)
        out.append(r)
    return out
