# -*- coding: utf-8 -*-
"""Wikidata（構造化データは CC0）。商品名・メーカー・発売日などの識別用データだけを取る。

User-Agent には公開してよい連絡先（Wikimedia の方針）が必要。個人情報を入れない。呼び出し側が与え、ここでは値を持たない。
新機種の反映は遅れうる。単独の発見源ではなく、名前・発売日の補完。価格は持たない。
"""
from __future__ import annotations

import json
import re
from typing import Optional
from urllib.parse import urlencode

SOURCE_ID = "wikidata"
ENDPOINT = "https://query.wikidata.org/sparql"
OFFICIAL_URLS = {"license": "https://www.wikidata.org/wiki/Wikidata:Licensing", "data_access": "https://www.wikidata.org/wiki/Wikidata:Data_access",
                 "user_agent_policy": "https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy"}


def user_agent_ok(ua: str) -> bool:
    """連絡先（URL またはメールアドレス）を含み、ブラウザを名乗らないこと。"""
    if not ua or re.search(r"mozilla|chrome|safari|firefox", ua, re.I):
        return False
    return bool(re.search(r"https?://|@", ua))


def build_query(class_qid: str, *, limit: int = 100) -> str:
    """class_qid（例: Q22645 = smartphone）のインスタンスの、日本語ラベル・メーカー・発売日。"""
    if not re.fullmatch(r"Q\d+", class_qid):
        raise ValueError("class_qid は Q 番号")
    limit = max(1, min(int(limit), 500))
    return (f'SELECT ?item ?itemLabel ?makerLabel ?released WHERE {{ ?item wdt:P31/wdt:P279* wd:{class_qid}. OPTIONAL {{ ?item wdt:P176 ?maker. }} '
            f'OPTIONAL {{ ?item wdt:P577 ?released. }} SERVICE wikibase:label {{ bd:serviceParam wikibase:language "ja,en". }} }} LIMIT {limit}')


def build_url(query: str) -> str:
    return ENDPOINT + "?" + urlencode({"format": "json", "query": query})


def parse(body: str) -> list:
    """SPARQL の JSON → [{qid, name, maker, released}]。QID・名前が無い行は捨てる。価格・URL 以外の自由文は持たない。"""
    try:
        data = json.loads(body)
        rows = data["results"]["bindings"]
    except (ValueError, KeyError, TypeError):
        return []
    out = []
    for r in rows:
        iri = (r.get("item") or {}).get("value", "")
        m = re.search(r"/entity/(Q\d+)$", iri)
        name = (r.get("itemLabel") or {}).get("value", "")
        if not m or not name or re.fullmatch(r"Q\d+", name):            # ラベルが無いと QID がそのまま返る
            continue
        rel = (r.get("released") or {}).get("value", "")
        out.append({"qid": m.group(1), "name": name, "maker": (r.get("makerLabel") or {}).get("value", ""), "released": rel[:10] if re.match(r"\d{4}-\d\d-\d\d", rel) else "",
                    "source_id": SOURCE_ID})
    return out
