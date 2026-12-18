# -*- coding: utf-8 -*-
"""公式価格の根拠 URL・観測日時の検証（公式商品レジストリ src/market/official_registry.py の登録内容だけを根拠にする）。

「HTTPS である」「台帳の第三者ドメインではない」は根拠にならない。公式価格として採用してよい URL は、次のすべてを満たすものだけ。
- https・ユーザー情報なし・既定のポート・フラグメントなし（除去）・ホストが登録された公式ホストと完全一致（サブドメイン・類似ドメインは不可）
- パスが、その商品 ID に登録された公式 URL（VERIFIED_URLS / OFFICIAL_DIRECT_OFFERS / IDENTITY_EVIDENCE）のどれかと一致（トップページ・別商品・別容量・別世代は不可）
- クエリは、登録された URL が持つ商品識別用のクエリだけを残し、それ以外は除去（認証情報・トークン・セッション ID らしいキーが 1 つでもあれば URL ごと拒否）
- 商品マスターがあれば、メーカー・型番・JAN・容量・版（限定版）が登録内容と矛盾しない（片方に無い項目は矛盾とみなさない）
- 公式価格の種類が登録されている（定価・公式直販価格・オープン価格）
レジストリに無い商品は「不明」（採用しない。別商品の公式価格を代用しない）。保存する URL は、正規化した公式 URL だけ（元の URL・クエリは保存しない）。
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, unquote, urlsplit

_SENSITIVE = re.compile(r"(token|secret|passw|pwd|sess|sid$|^sid|auth|bearer|jwt|cookie|credential|signature|(^|[_-])sig($|[_-])|api[_-]?key|(^|[_-])key($|[_-])|access|oauth|otp|ticket|login|session)", re.I)
HOST_BRAND = {"www.apple.com": "apple", "store.canon.jp": "canon", "personal.canon.jp": "canon", "mall-jp.fujifilm.com": "fujifilm", "nij.nikon.com": "nikon",
              "store-jp.nintendo.com": "nintendo", "pur.store.sony.jp": "sony", "ricohimagingstore.com": "ricoh"}
EARLIEST_OBSERVED = "2020-01-01"


def _registry():
    from src.market import official_registry as o
    return o


def _canon_parts(url: str, keep_query: bool = False):
    """URL を (host, path, query の組) に正規化する。不正（https 以外・ユーザー情報・ポート指定・パス偽装）は None。第 3 要素は (登録 URL 側の)クエリの組。"""
    if not isinstance(url, str) or not url or len(url) > 2000 or any(c in url for c in "\r\n\t "):
        return None
    try:
        sp = urlsplit(url)
        host, port = (sp.hostname or "").lower(), sp.port
    except ValueError:
        return None
    if sp.scheme != "https" or not host or sp.username is not None or sp.password is not None or port not in (None, 443) or "@" in sp.netloc:
        return None
    raw_path = unquote(sp.path or "/")
    segs = raw_path.split("/")
    if any(x in (".", "..") for x in segs) or "\\" in raw_path or "%" in raw_path or "//" in raw_path.rstrip("/"):
        return None
    path = raw_path
    q = tuple(sorted(parse_qsl(sp.query, keep_blank_values=True)))
    return host, path.rstrip("/") or "/", q


def registered_urls(product_id: str) -> list:
    """商品 ID に登録された公式 URL（レジストリの 3 か所）。"""
    o = _registry()
    out = []
    for src in (o.VERIFIED_URLS, o.OFFICIAL_DIRECT_OFFERS, o.IDENTITY_EVIDENCE):
        e = (src or {}).get(product_id)
        if isinstance(e, dict) and e.get("url"):
            out.append(str(e["url"]))
    return out


def _identity_mismatch(product_id: str, product: dict) -> str:
    """商品マスターと登録内容の矛盾（両方にある項目で異なる）。無ければ空。"""
    o = _registry()
    ev = (getattr(o, "IDENTITY_EVIDENCE", {}) or {}).get(product_id) or {}
    offer = (getattr(o, "OFFICIAL_DIRECT_OFFERS", {}) or {}).get(product_id) or {}

    def norm(v):
        return re.sub(r"[\s\-_/]", "", str(v or "")).upper()
    for pk, rk in (("model_number", "model_number"), ("jan_code", "jan_code")):
        a, b = norm((product or {}).get(pk)), norm(ev.get(rk))
        if a and b and a != b:
            return f"{pk}_mismatch"
    cap_a, cap_b = norm((product or {}).get("capacity")), norm(offer.get("capacity"))
    if cap_a and cap_b and cap_a != cap_b:
        return "capacity_mismatch"
    for pk in ("color", "edition", "variant"):
        a = norm((product or {}).get(pk))
        b = norm(ev.get(pk) or offer.get(pk))
        if a and b and a != b:
            return f"{pk}_mismatch"
    return ""


def official_url_check(product_id: str, url: str, product: dict | None = None):
    """(採用してよいか, 理由, 正規化した公式 URL)。レジストリに無い商品・登録 URL と一致しない URL は採用しない。"""
    reg = registered_urls(str(product_id or ""))
    if not reg:
        return False, "not_in_registry", ""
    p = _canon_parts(url)
    if p is None:
        return False, "url_invalid", ""
    host, path, query = p
    if any(_SENSITIVE.search(k) or _SENSITIVE.search(v or "") for k, v in query):
        return False, "credential_like_query", ""
    for r in reg:
        rp = _canon_parts(r)
        if rp is None:
            continue
        rhost, rpath, rquery = rp
        if host != rhost:
            continue
        if path != rpath:
            continue
        keep = tuple(kv for kv in query if kv in set(rquery))        # 登録 URL が持つ商品識別用のクエリだけを残す
        if set(rquery) - set(keep):
            continue                                                  # 登録 URL の識別用クエリが足りない
        if product is not None:
            tok = HOST_BRAND.get(host)
            brand = str(product.get("brand") or "").lower()
            if tok and brand and tok not in brand:
                return False, "maker_mismatch", ""
            mm = _identity_mismatch(product_id, product)
            if mm:
                return False, mm, ""
        if _registry().price_kind_of(product_id) not in _registry().PRICE_KINDS:
            return False, "price_kind_unregistered", ""
        qs = "&".join(f"{k}={v}" for k, v in keep)
        return True, "ok", f"https://{host}{'' if path == '/' else path}{'?' + qs if qs else ''}"
    return False, "not_registered_url", ""


def observed_at_ok(at, now: datetime) -> bool:
    """観測日時が正当か（日付または日時。未来・不正・古すぎるものは不可）。"""
    from src.tcg.models import JST, parse_dt
    s = str(at or "").strip()
    if not s or len(s) < 10:
        return False
    d = parse_dt((s + "T00:00:00+09:00") if len(s) == 10 else s.replace(" ", "T", 1))
    if d is None:
        return False
    if len(s) == 10:
        d = d + timedelta(hours=23, minutes=59)
    return s[:10] >= EARLIEST_OBSERVED and d <= now.astimezone(JST) + timedelta(minutes=5)


def point_ok(pt, product_id: str, product: dict | None, now: datetime) -> tuple:
    """公式価格の履歴 1 点を採用してよいか。(可否, 理由)。価格・観測日時・根拠 URL の全部を確かめる。"""
    if not isinstance(pt, dict):
        return False, "not_a_point"
    pr = pt.get("price")
    if not isinstance(pr, (int, float)) or isinstance(pr, bool) or pr <= 0:
        return False, "bad_price"
    if not observed_at_ok(pt.get("at"), now):
        return False, "bad_observed_at"
    ok, why, canon = official_url_check(product_id, str(pt.get("url") or ""), product)
    if not ok:
        return False, why
    # 保存された URL は正規化済みであること（正規化と異なる URL をそのまま信じない）
    return True, "ok"
