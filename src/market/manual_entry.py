# -*- coding: utf-8 -*-
"""担当者が手で入力した「購入側（販売店）と買取側」の CSV の検証と、逆引きの観測（retail / buyback）への変換（内部・非公開）。

テンプレート: config/manual_market_entry_template.csv（1 行 = 1 商品について、購入側・買取側のどちらか、または両方）。
守ること:
- **human_confirmed は、`confirmed_by`（人の確認者の識別子）と確認日時（checked_at）が入っているときだけ True。** 空・列が無い・CSV に human_confirmed=true と
  書いてあっても、確認者が空なら False（人の確認をしていない行を確認済みにしない）。この関数が確認済みにすることはない。
- 確認日時（checked_at）が無い行、未来の日時、期限（expires_at）を過ぎた行、価格が数値でない行（価格範囲・「要問合せ」など）は観測にしない（理由つきで返す）。
- 観測日時は書き換えない（checked_at をそのまま使う）。実行日の日時を付けない。
- 購入価格だけ・買取価格だけの行も可。商品状態（item_condition）が未開封の新品系でなければ、買取の観測は「新品系でない」として使わない。
- 取得元の許可（台帳）は、この入力経路では「人が見たページ」なので取得の許可は要らないが、公開の許可とは別（公開の関門が判定する）。
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta

from src.market import profit_classes as pc

COLUMNS = ["product_name", "model_number", "jan", "purchase_price", "retail_store", "purchase_url", "stock_state", "item_condition", "purchase_conditions",
           "buyback_price", "buyback_store", "buyback_url", "buyback_conditions", "checked_at", "expires_at", "confirmed_by", "confirmation_note",
           "region", "item_color", "color_scope", "resale_ok", "resale_evidence_url", "shipping_yen", "shipping_evidence_url",
           "conditions_confirmed", "item_condition_confirmed", "resale_confirmed", "source_use_confirmed"]
YES = ("yes", "true", "1", "はい", "確認済み")
STOCK = {"IN_STOCK", "OUT_OF_STOCK", "PREORDER", "LOTTERY", "UNKNOWN"}
STOCK_JA = {"在庫あり": "IN_STOCK", "在庫なし": "OUT_OF_STOCK", "売り切れ": "OUT_OF_STOCK", "予約": "PREORDER", "抽選": "LOTTERY", "不明": "UNKNOWN"}
NEW_CONDITIONS = ("new", "new_unopened", "新品", "未開封", "新品未開封")


def _price(v):
    s = str(v or "").strip().replace(",", "").replace("¥", "").replace("円", "")
    if not s:
        return None, "empty"
    if not s.isdigit():
        return None, "not_a_number"
    n = int(s)
    return (n, "ok") if n > 0 else (None, "zero_or_negative")


def parse(text: str, now: datetime, *, max_age_hours: float = 24.0) -> dict:
    """CSV 本文を検証する。戻り値: rows（検証済みの行。観測へ変換できる）・rejected（行番号と理由）・template_ok（必須の列があるか）。"""
    rd = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    cols = [c.strip() for c in (rd.fieldnames or [])]
    missing = [c for c in ("product_name", "checked_at") if c not in cols]
    if missing:
        return {"rows": [], "rejected": [{"line": 1, "reason": f"必須の列が無い: {','.join(missing)}"}], "template_ok": False}
    rows, rejected = [], []
    for i, raw in enumerate(rd, start=2):
        r = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
        if not any(r.values()):
            continue
        why = []
        name = r.get("product_name", "")
        if not name:
            why.append("商品名が空")
        at = pc.parse_dt(r.get("checked_at"))
        if at is None:
            why.append("確認日時（checked_at）が無い・読めない")
        elif at > now + timedelta(minutes=5):
            why.append("確認日時が未来")
        exp = pc.parse_dt(r.get("expires_at")) if r.get("expires_at") else None
        if r.get("expires_at") and exp is None:
            why.append("有効期限（expires_at）を読めない")
        elif exp is not None and exp < now:
            why.append("有効期限切れ")
        pp, pstat = _price(r.get("purchase_price"))
        bp, bstat = _price(r.get("buyback_price"))
        if r.get("purchase_price") and pp is None:
            why.append(f"購入価格が数値でない（{pstat}）")
        if r.get("buyback_price") and bp is None:
            why.append(f"買取価格が数値でない（{bstat}）")
        if pp is None and bp is None and not why:
            why.append("購入価格も買取価格も無い")
        if pp is not None and not (r.get("retail_store") and r.get("purchase_url")):
            why.append("購入価格に販売店または購入先URLが無い（根拠なし）")
        if bp is not None and not (r.get("buyback_store") and r.get("buyback_url")):
            why.append("買取価格に買取店または買取先URLが無い（根拠なし）")
        st = STOCK_JA.get(r.get("stock_state", ""), r.get("stock_state", "").upper() or "UNKNOWN")
        if st not in STOCK:
            why.append(f"在庫の値が不正（{r.get('stock_state')}）")
        if why:
            rejected.append({"line": i, "product_name": name, "reason": "／".join(why)})
            continue
        stale = (now - at).total_seconds() / 3600 > max_age_hours
        confirmed = bool(r.get("confirmed_by") and at)            # 確認者の入力があるときだけ。この関数が確認済みにすることはない
        yes = lambda k: bool(confirmed and r.get(k, "").lower() in YES)      # noqa: E731
        conf4 = {"conditions": yes("conditions_confirmed"), "item_condition": yes("item_condition_confirmed"),
                 "resale": bool(yes("resale_confirmed") and r.get("resale_evidence_url")), "source_use": yes("source_use_confirmed")}
        ship = r.get("shipping_yen", "").replace(",", "")
        rows.append({"line": i, "name": name, "model_number": r.get("model_number") or None, "jan": r.get("jan") or None,
                     "purchase_price": pp, "retail_store": r.get("retail_store") or None, "purchase_url": r.get("purchase_url") or None,
                     "stock_state": st, "condition": r.get("item_condition") or None, "purchase_conditions": r.get("purchase_conditions") or None,
                     "buyback_price": bp, "buyback_store": r.get("buyback_store") or None, "buyback_url": r.get("buyback_url") or None,
                     "buyback_conditions": r.get("buyback_conditions") or None, "checked_at": r["checked_at"], "expires_at": r.get("expires_at") or None,
                     "stale": stale, "human_confirmed": confirmed, "confirmed_by_present": bool(r.get("confirmed_by")),
                     "confirmation_note": r.get("confirmation_note") or None,
                     "region": r.get("region") or None, "color": r.get("item_color") or None, "color_scope": r.get("color_scope") or None,
                     "resale_ok": (True if r.get("resale_ok", "").lower() in YES else False if r.get("resale_ok", "").lower() in ("no", "false", "0", "いいえ") else None),
                     "resale_evidence_url": r.get("resale_evidence_url") or None,
                     "shipping_yen": int(ship) if ship.isdigit() else None, "shipping_evidence_url": r.get("shipping_evidence_url") or None,
                     "manual_confirmations": conf4,
                     "claimed_human_confirmed": str(raw.get("human_confirmed", "")).strip().lower() in ("true", "1", "yes")})
    return {"rows": rows, "rejected": rejected, "template_ok": True}


def to_observations(rows: list, now: datetime) -> dict:
    """検証済みの行を、逆引きの観測へ。古い行（stale）と期限切れは含めない。買取は新品系の状態だけ。"""
    buyback, retail, skipped = [], [], []
    for r in rows:
        if r["stale"]:
            skipped.append({"line": r["line"], "reason": "確認日時が古い（再確認が必要）"})
            continue
        base = {"name": r["name"], "model_number": r["model_number"], "jan": r["jan"], "observed_at": r["checked_at"], "checked_at": r["checked_at"],
                "human_confirmed": r["human_confirmed"], "data_source": "manual_entry", "manual_confirmations": r["manual_confirmations"],
                "region": r["region"], "color": r["color"]}
        if r["buyback_price"] is not None:
            if r["condition"] and not str(r["condition"]).startswith(NEW_CONDITIONS):
                skipped.append({"line": r["line"], "reason": "買取の商品状態が新品系でない"})
            else:
                buyback.append({**base, "source_id": r["buyback_store"], "price": r["buyback_price"], "condition": r["condition"] or "unknown",
                                "url": r["buyback_url"], "evidence": "item", "color_scope": r["color_scope"],
                                "buyback_conditions_confirmed": r["manual_confirmations"]["conditions"]})
        if r["purchase_price"] is not None:
            retail.append({**base, "source_id": r["retail_store"], "price": r["purchase_price"], "stock_state": r["stock_state"], "url": r["purchase_url"],
                           "item_condition": r["condition"], "resale_ok": r["resale_ok"], "resale_evidence_url": r["resale_evidence_url"],
                           "shipping_yen": r["shipping_yen"],
                           "shipping_basis": ("official:" + r["shipping_evidence_url"]) if (r["shipping_yen"] is not None and r["shipping_evidence_url"]) else "manual_unverified",
                           "purchase_conditions_confirmed": r["manual_confirmations"]["conditions"]})
    return {"buyback": buyback, "retail": retail, "skipped": skipped}
