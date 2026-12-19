# -*- coding: utf-8 -*-
"""価格の観測の同一性（観測キー）と、カテゴリごとに必要な識別条件。

観測キーは、その価格を「どの商品を・どの取得元が・いつ・いくらで・どの状態として」観測したかを 1 つの値にする。
店舗名と価格が同じだけでは同一の観測と言わない（同額・同一店舗・別商品、同額・別日時、同額・状態違いを別の観測にする）。
購入側の集計（product_acquisition_status）と逆引き（reverse_history）が、同じ関数で同じ観測を指していることを確かめる。
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

KEY_FIELDS = ("product_id", "source_id", "source_name", "price_type", "price", "condition", "observed_at", "evidence_url", "model_number", "jan", "capacity", "color")

# カテゴリごとに、実行可能と判断するために観測が持つべき識別情報。足りない観測は参考にとどめる（実行可能にしない）。
# 全カテゴリ共通: 商品ID・取得元ID・価格種別・価格・状態・取得日時・根拠URL
REQUIRED_BY_CATEGORY = {
    "camera": ("model_or_jan",),                     # 型番か JAN（カメラは容量・色の違いで価格が変わりにくい。色違いは商品IDで分かれる）
    "smartphone": ("model_or_jan", "capacity"),      # 容量違いで価格が大きく変わる。色は商品マスターが指定するときだけ
    "game_console": ("model_or_jan",),
    "tcg": ("model_or_jan",),                        # JAN（BOX）か型番・セット識別子
}
_COMMON = ("product_id", "source_id", "price_type", "price", "condition", "observed_at", "evidence_url")


def _n(v) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(v or ""))).lower()


def _capacity(text) -> str:
    m = re.search(r"(\d+)\s*(gb|tb)", unicodedata.normalize("NFKC", str(text or "")).lower())
    return (m.group(1) + m.group(2)) if m else ""


def fields_of(row: dict) -> dict:
    """観測 1 行から、同一性に使う値を取り出す（正規化済みの観測・購入側の売値の表示の両方から）。"""
    row = row or {}
    return {"product_id": _n(row.get("product_id")), "source_id": _n(row.get("source_id")), "source_name": _n(row.get("source_name") or row.get("store")),
            "price_type": _n(row.get("canonical_price_type") or row.get("price_type")), "price": str(row.get("price") if row.get("price") is not None else ""),
            "condition": _n(row.get("condition")), "observed_at": str(row.get("observed_at") or ""),
            "evidence_url": str(row.get("item_url") or row.get("source_url") or row.get("evidence_url") or ""),
            "model_number": _n(row.get("model_number")), "jan": _n(row.get("jan") or row.get("jan_code")),
            "capacity": _n(row.get("capacity") or row.get("storage") or _capacity(row.get("product_name") or row.get("extracted_title"))),
            "color": _n(row.get("color"))}


def observation_key(row: dict) -> str:
    """観測キー。識別に必要な値（商品・取得元・価格種別・価格・状態・取得日時）のどれかが欠けていれば空（同一性を保証できない）。"""
    f = fields_of(row)
    if not all(f[k] for k in ("product_id", "price_type", "price", "condition", "observed_at")) or not (f["source_id"] or f["source_name"]):
        return ""
    return hashlib.sha256("|".join(f[k] for k in KEY_FIELDS).encode("utf-8")).hexdigest()[:32]


def identity_gaps(row: dict, product: dict | None = None) -> list:
    """実行可能と判断するために足りない識別情報（空なら十分）。商品マスターが指定する容量・色は、観測が持っていて一致するときだけ十分とみなす。"""
    f = fields_of(row)
    gaps = [k for k in _COMMON if not f[k]]
    cat = str((product or {}).get("genre") or (product or {}).get("category") or "")
    req = REQUIRED_BY_CATEGORY.get(cat, ("model_or_jan",))
    if "model_or_jan" in req and not (f["model_number"] or f["jan"]) and (row or {}).get("is_exact_product_match") is not True:
        gaps.append("model_or_jan")
    p = product or {}
    pcap = _n(p.get("storage") or p.get("capacity") or _capacity(p.get("name")))
    if "capacity" in req and pcap:
        if not f["capacity"]:
            gaps.append("capacity")
        elif f["capacity"] != pcap:
            gaps.append("capacity_mismatch")
    pcol = _n(p.get("color"))
    if pcol and f["color"] and f["color"] != pcol and (row or {}).get("color_scope") != "any":
        gaps.append("color_mismatch")
    return gaps
