# -*- coding: utf-8 -*-
"""発見の入口: 取得済みの本文（RSS・Atom・サイトマップ・商品一覧・JSON-LD・CSV・手動の URL）を、共通の「発見の信号（signal）」に変える。

この module は本文を読むだけ（通信しない）。取得の可否（台帳・robots・規約の確認）は呼び出し側が決める。承認の無い取得元では、
許可されたサンプル・公開データ・合成データを渡して動かす。
信号の形: {kind, source_id, name, brand, mpn, model_number, jan, sku, price, currency, availability, condition, url, observed_at,
          release_date, signal_type(product|announcement), via}
守ること: XML の DOCTYPE・ENTITY は読まない（XXE・膨張攻撃の防止）。壊れた本文は例外にせず、読めた分だけ返す。価格は正の整数だけ。
"""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urljoin

MAX_BYTES = 5_000_000
_NS = re.compile(r"^\{[^}]*\}")
_YEN = re.compile(r"(?:[¥￥]\s?([\d,]{3,9})|([\d,]{3,9})\s?円)")
_DATE = re.compile(r"(20\d{2})[-/年.](\d{1,2})[-/月.](\d{1,2})")
_SIGNAL_WORDS = ("発売", "予約", "抽選", "再販", "再入荷", "発表", "先行", "受注", "限定", "新製品", "新商品")


def _sig(**k) -> dict:
    base = {"kind": "signal", "source_id": "", "name": "", "brand": "", "mpn": "", "model_number": "", "jan": "", "sku": "", "price": None,
            "currency": "JPY", "availability": "", "condition": "", "url": "", "observed_at": "", "release_date": "", "signal_type": "product", "via": ""}
    base.update({a: b for a, b in k.items() if b is not None})
    return base


def _price(v) -> int | None:
    try:
        s = unicodedata.normalize("NFKC", str(v)).replace(",", "").replace("¥", "").replace("円", "").strip()      # 全角の数字・カンマ（１２，８００円）も読む
        f = float(s)
    except (TypeError, ValueError):
        return None
    return int(f) if f == f and 0 < f < 10 ** 9 and f == int(f) else None


def _date(s: str) -> str:
    m = _DATE.search(str(s or ""))
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    try:                                            # RSS の RFC822 形式（Thu, 17 Dec 2026 09:00:00 +0900）
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(str(s)).strftime("%Y-%m-%d")
    except (TypeError, ValueError, IndexError):
        return ""


def valid_jan(code: str) -> bool:
    """JAN/EAN（8・13 桁）のチェックディジット検証。依存を足さず自前で行う（OSS 実比較: python-stdnum と同じ結果）。"""
    c = re.sub(r"\D", "", str(code or ""))
    if len(c) not in (8, 13):
        return False
    d = [int(x) for x in c]
    tot = sum(v * (3 if i % 2 == 0 else 1) for i, v in enumerate(reversed(d[:-1])))
    return (10 - tot % 10) % 10 == d[-1]


def _xml(text: str):
    t = text if isinstance(text, str) else str(text or "")
    if len(t) > MAX_BYTES or "<!DOCTYPE" in t.upper() or "<!ENTITY" in t.upper():
        return None
    try:
        return ET.fromstring(t.strip())
    except ET.ParseError:
        return None


def _tag(e) -> str:
    return _NS.sub("", e.tag)


def _kids(e, name):
    return [c for c in e if _tag(c) == name]


def _txt(e, name) -> str:
    for c in _kids(e, name):
        if (c.text or "").strip():
            return c.text.strip()
    return ""


# ---- RSS / Atom ----------------------------------------------------------------------------------------------------
def parse_feed(text: str, *, source_id: str = "", observed_at: str = "") -> list:
    """RSS 2.0・Atom。題名に発売・予約・抽選・再販などの語があるものを「発表」の信号にする（商品名・価格は推測しない）。"""
    root = _xml(text)
    if root is None:
        return []
    out = []
    if _tag(root) == "rss":
        entries = [i for ch in _kids(root, "channel") for i in _kids(ch, "item")]
    else:
        entries = _kids(root, "entry")
    for e in entries:
        title = _txt(e, "title")
        link = _txt(e, "link")
        if not link:                                                  # Atom: <link href="..."/>
            for c in _kids(e, "link"):
                if c.get("href") and c.get("rel", "alternate") == "alternate":
                    link = c.get("href")
                    break
        when = _date(_txt(e, "pubDate") or _txt(e, "updated") or _txt(e, "published") or _txt(e, "date"))
        if not title or not link:
            continue
        sigword = [w for w in _SIGNAL_WORDS if w in title]
        out.append(_sig(source_id=source_id, name=title, url=link, observed_at=observed_at, release_date=when if "発売" in title else "",
                        signal_type="announcement" if sigword else "announcement_unmatched", via="feed", availability=",".join(sigword)))
    return out


# ---- XML サイトマップ・サイトマップインデックス ----------------------------------------------------------------------------
def parse_sitemap(text: str, *, source_id: str = "", observed_at: str = "") -> dict:
    """{urls: [(url, lastmod)], sitemaps: [子サイトマップの URL]}。インデックスの子は呼び出し側が（許可・上限の範囲で）取りに行く。"""
    root = _xml(text)
    if root is None:
        return {"urls": [], "sitemaps": [], "is_index": False}
    kind = _tag(root)
    if kind == "sitemapindex":
        return {"urls": [], "is_index": True, "sitemaps": [_txt(s, "loc") for s in _kids(root, "sitemap") if _txt(s, "loc")]}
    if kind == "urlset":
        return {"is_index": False, "sitemaps": [], "urls": [(_txt(u, "loc"), _txt(u, "lastmod")) for u in _kids(root, "url") if _txt(u, "loc")]}
    return {"urls": [], "sitemaps": [], "is_index": False}


def sitemap_signals(parsed: dict, *, source_id: str = "", observed_at: str = "", url_hint=("product", "item", "goods", "detail", "p/")) -> list:
    """サイトマップの URL → 商品ページ候補の信号（名前・価格は無い。商品ページを読む段階で埋める）。"""
    return [_sig(source_id=source_id, url=u, observed_at=observed_at, release_date="", signal_type="url_only", via="sitemap", availability=lm)
            for u, lm in parsed.get("urls", []) if any(h in u for h in url_hint)]


# ---- JSON-LD（Product・Offer・AggregateOffer・ItemList・@graph）-----------------------------------------------------------
class _LD(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.on, self.blocks, self.buf = False, [], []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type", "").lower() == "application/ld+json":
            self.on, self.buf = True, []

    def handle_endtag(self, tag):
        if tag == "script" and self.on:
            self.on = False
            self.blocks.append("".join(self.buf))

    def handle_data(self, data):
        if self.on:
            self.buf.append(data)


def _walk(node):
    if isinstance(node, list):
        for n in node:
            yield from _walk(n)
    elif isinstance(node, dict):
        yield node
        for k in ("@graph", "itemListElement", "item", "mainEntity", "hasVariant", "isVariantOf"):
            if k in node:
                yield from _walk(node[k])


def _types(n) -> set:
    t = n.get("@type")
    return {t} if isinstance(t, str) else set(t or [])


def _offers(n) -> list:
    o = n.get("offers")
    out = []
    for x in (o if isinstance(o, list) else [o] if o else []):
        if isinstance(x, dict):
            if "AggregateOffer" in _types(x):
                inner = x.get("offers") or []
                out += [y for y in (inner if isinstance(inner, list) else [inner]) if isinstance(y, dict)]
                out.append({**x, "_aggregate": True})
            else:
                out.append(x)
    return out


def parse_jsonld(html: str, *, base_url: str = "", source_id: str = "", observed_at: str = "") -> list:
    """JSON-LD の Product（複数・@graph・ItemList・Offer・AggregateOffer）。JAN は gtin13/gtin/gtin8、MPN は mpn、型番は model・sku。
    壊れた JSON のブロックは捨てて続ける。価格範囲（AggregateOffer の lowPrice/highPrice）は price を決めず、範囲として保持する。"""
    p = _LD()
    try:
        p.feed(html[:MAX_BYTES] if isinstance(html, str) else "")
    except Exception:  # noqa: BLE001 - 壊れた HTML は読めた分だけ
        pass
    out, seen = [], set()
    for b in p.blocks:
        try:
            data = json.loads(b)
        except ValueError:
            continue
        for n in _walk(data):
            if "Product" not in _types(n) and "IndividualProduct" not in _types(n) and "ProductModel" not in _types(n):
                continue
            name = str(n.get("name") or "").strip()
            if not name:
                continue
            brand = n.get("brand")
            brand = (brand.get("name") if isinstance(brand, dict) else brand) or ""
            jan = next((re.sub(r"\D", "", str(n.get(k))) for k in ("gtin13", "gtin", "gtin8", "gtin12") if n.get(k)), "")
            offs = _offers(n) or [{}]
            for o in offs:
                agg = o.get("_aggregate")
                price = _price(o.get("price")) if not agg else None
                rng = {"low": _price(o.get("lowPrice")), "high": _price(o.get("highPrice"))} if agg else None
                url = urljoin(base_url, str(o.get("url") or n.get("url") or "")) if (o.get("url") or n.get("url")) else base_url
                key = (name, jan, str(n.get("mpn") or ""), price, url, str(rng))
                if key in seen:
                    continue
                seen.add(key)
                cond = str(o.get("itemCondition") or "").rsplit("/", 1)[-1].replace("Condition", "")
                s = _sig(source_id=source_id, name=name, brand=str(brand), mpn=str(n.get("mpn") or ""), model_number=str(n.get("model") or ""),
                         jan=jan, sku=str(n.get("sku") or ""), price=price, currency=str(o.get("priceCurrency") or "JPY"),
                         availability=str(o.get("availability") or "").rsplit("/", 1)[-1], condition=cond.lower(), url=url,
                         observed_at=observed_at, release_date=_date(n.get("releaseDate") or ""), via="jsonld")
                if rng:
                    s["price_range"] = rng
                if o.get("priceValidUntil"):
                    s["price_valid_until"] = str(o["priceValidUntil"])
                out.append(s)
    return out


# ---- 商品一覧（公式の一覧ページ。カード: リンク＋名前＋価格）-----------------------------------------------------------------
class _Cards(HTMLParser):
    """<a href> の中の文字と、同じカード（li・article・div）内の価格を集める。構造が違えば読めた分だけ。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards, self.cur, self.depth = [], None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "") + " " + (a.get("id") or "")
        if tag in ("li", "article", "div") and re.search(r"product|item|goods|card", cls, re.I) and self.cur is None:
            self.cur, self.depth = {"href": "", "text": []}, 1
        elif self.cur is not None:
            if tag in ("li", "article", "div"):
                self.depth += 1
            if tag == "a" and a.get("href") and not self.cur["href"]:
                self.cur["href"] = a["href"]

    def handle_endtag(self, tag):
        if self.cur is not None and tag in ("li", "article", "div"):
            self.depth -= 1
            if self.depth == 0:
                self.cards.append(self.cur)
                self.cur = None

    def handle_data(self, data):
        if self.cur is not None and data.strip():
            self.cur["text"].append(data.strip())


def parse_product_list(html: str, *, base_url: str = "", source_id: str = "", observed_at: str = "") -> list:
    p = _Cards()
    try:
        p.feed(html[:MAX_BYTES] if isinstance(html, str) else "")
    except Exception:  # noqa: BLE001
        pass
    out = []
    for c in p.cards:
        txt = [t for t in c["text"] if t]
        price = None
        for t in txt:
            m = _YEN.search(t)
            if m:
                price = _price(m.group(1) or m.group(2))
                break
        names = [t for t in txt if not _YEN.search(t) and len(t) >= 3]
        if not names or not c["href"]:
            continue
        out.append(_sig(source_id=source_id, name=max(names, key=len), price=price, url=urljoin(base_url, c["href"]), observed_at=observed_at,
                        release_date=_date(" ".join(txt)), via="list"))
    return out


# ---- CSV（利用許可のあるデータ・担当者の手動入力）----------------------------------------------------------------------------
_COLS = {"name": ("name", "商品名", "title"), "brand": ("brand", "ブランド", "メーカー"), "mpn": ("mpn",), "model_number": ("model_number", "型番", "model"),
         "jan": ("jan", "jan_code", "gtin"), "price": ("price", "購入価格", "価格", "公式価格"), "url": ("url", "購入先url", "商品url"),
         "condition": ("condition", "商品状態", "状態"), "release_date": ("release_date", "発売日"), "availability": ("availability", "在庫"),
         "observed_at": ("observed_at", "確認日時"), "source_id": ("source_id", "販売店", "取得元")}


def parse_csv(text: str, *, source_id: str = "", observed_at: str = "") -> list:
    """ヘッダー付き CSV（日本語・英語の列名）。名前の無い行・価格が数値でない行の価格は読まない。"""
    try:
        rows = list(csv.DictReader(io.StringIO(text if isinstance(text, str) else "")))
    except csv.Error:
        return []
    out = []
    for r0 in rows[:100000]:
        r = {str(k).strip().lower(): v for k, v in r0.items() if k is not None and v is not None}      # 列名は大文字小文字を区別しない
        g = lambda k: next((str(r[c]).strip() for c in _COLS[k] if c in r and str(r[c]).strip()), "")  # noqa: E731
        if not g("name"):
            continue
        out.append(_sig(source_id=g("source_id") or source_id, name=g("name"), brand=g("brand"), mpn=g("mpn"), model_number=g("model_number"),
                        jan=re.sub(r"\D", "", g("jan")), price=_price(g("price")), url=g("url"), condition=g("condition"),
                        release_date=_date(g("release_date")), availability=g("availability"), observed_at=g("observed_at") or observed_at, via="csv"))
    return out


def from_manual_urls(urls: list, *, source_id: str = "manual", observed_at: str = "") -> list:
    """担当者が手動で入力した商品 URL（本文はまだ読んでいない。商品ページを読む段階で名前・価格を埋める）。"""
    return [_sig(source_id=source_id, url=u.strip(), observed_at=observed_at, signal_type="url_only", via="manual_url")
            for u in urls if isinstance(u, str) and u.strip().startswith(("http://", "https://"))]


# ---- 公式 API（JSON）。項目の対応は呼び出し側が持つ（APIごとに違う）。キー・規約の承認が無ければ、サンプルの JSON で動かす ------------------
def parse_api_json(data, *, items_path: str = "items", mapping: dict | None = None, source_id: str = "", observed_at: str = "") -> list:
    """data（JSON を読んだ値）の items_path（. 区切り）にある配列を、mapping（信号の項目名 → API の項目名）で信号にする。"""
    node = data
    for k in [k for k in items_path.split(".") if k]:
        node = node.get(k) if isinstance(node, dict) else None
    m = {"name": "name", "price": "price", "url": "url", "jan": "jan", "mpn": "mpn", "brand": "brand", "release_date": "release_date", **(mapping or {})}
    out = []
    for it in node if isinstance(node, list) else []:
        if not isinstance(it, dict) or not str(it.get(m["name"]) or "").strip():
            continue
        out.append(_sig(source_id=source_id, name=str(it[m["name"]]).strip(), brand=str(it.get(m["brand"]) or ""), mpn=str(it.get(m["mpn"]) or ""),
                        jan=re.sub(r"\D", "", str(it.get(m["jan"]) or "")), price=_price(it.get(m["price"])), url=str(it.get(m["url"]) or ""),
                        release_date=_date(it.get(m["release_date"])), observed_at=observed_at, via="api"))
    return out


FORMATS = ("rss", "atom", "xml_sitemap", "sitemap_index", "product_list", "jsonld_product", "jsonld_offer", "csv", "manual_url", "official_api_json")
