# -*- coding: utf-8 -*-
"""TCGdex（ポケモンカードの識別用メタデータ。データは MIT。カード画像・イラスト・ロゴ・商標・説明文は権利者のもので、取らない）。

取る項目: セットの ID・名前・シリーズ・発売日・カード数。画像の URL・ロゴ・シンボル・説明文は、レスポンスにあっても捨てる。
"""
from __future__ import annotations

import json
import re

SOURCE_ID = "tcgdex"
BASE = "https://api.tcgdex.net/v2/ja"
OFFICIAL_URLS = {"site": "https://www.tcgdex.dev", "faq": "https://www.tcgdex.dev/faq", "data_license": "https://github.com/tcgdex/cards-database"}


def sets_url() -> str:
    return BASE + "/sets"


def set_url(set_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", set_id):
        raise ValueError("set_id が不正")
    return f"{BASE}/sets/{set_id}"


def _count(c) -> dict:
    if not isinstance(c, dict):
        return {}
    return {k: c[k] for k in ("total", "official") if isinstance(c.get(k), int)}


def _one(d) -> dict | None:
    if not isinstance(d, dict) or not d.get("id") or not d.get("name"):
        return None
    serie = d.get("serie") if isinstance(d.get("serie"), dict) else {}
    rel = str(d.get("releaseDate") or "")
    return {"set_id": str(d["id"]), "name": str(d["name"]), "serie_id": str(serie.get("id") or ""), "serie_name": str(serie.get("name") or ""),
            "release_date": rel if re.fullmatch(r"\d{4}-\d\d-\d\d", rel) else "", "card_count": _count(d.get("cardCount")), "language": "ja", "source_id": SOURCE_ID}


def parse_sets(body: str) -> list:
    try:
        data = json.loads(body)
    except ValueError:
        return []
    return [x for x in (_one(d) for d in data) if x] if isinstance(data, list) else []


def parse_set(body: str) -> dict | None:
    try:
        return _one(json.loads(body))
    except ValueError:
        return None
