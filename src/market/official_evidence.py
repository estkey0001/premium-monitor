# -*- coding: utf-8 -*-
"""公式価格の根拠 URL・観測日時の検証（公式商品レジストリ src/market/official_registry.py の登録内容だけを根拠にする）。

「HTTPS である」「台帳の第三者ドメインではない」は根拠にならない。公式価格として採用してよい URL は、次のすべてを満たすものだけ。
- https・ユーザー情報なし・既定のポート・フラグメントなし（除去）・ホストが登録された公式ホストと完全一致（サブドメイン・類似ドメインは不可）
- パスが、その商品 ID に登録された公式 URL（VERIFIED_URLS / OFFICIAL_DIRECT_OFFERS / IDENTITY_EVIDENCE）のどれかと一致（トップページ・別商品・別容量・別世代は不可）
- クエリは 3 種類に分ける: 追跡用（utm_* など。除去）／登録 URL が持つ商品識別用（1 回だけ・登録と同じ値）／登録 URL に無い識別用（容量・色・型番など。商品マスター・登録内容の値と一致するときだけ残す。
  食い違い・照合先が無い・同じキーの重複は拒否）。識別用か判断できないキーは、除去して公式と認めず拒否する。認証情報・トークン・セッション ID らしいキーが 1 つでもあれば URL ごと拒否
- 一覧・カテゴリのページの価格は、観測が対象商品の行（商品コード）を示したときだけ確定。示さなければ「参考」（採用しない）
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
HOST_SOURCE = {"ricohimagingstore.com": "src_ricoh_imaging"}   # ホスト → 取得元（SOURCE_PRICE_KINDS で価格の意味を引く。価格の意味が登録された取得元だけ）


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


# ── クエリの分類（追跡用 / 商品識別用 / 登録 URL が持つもの / 不明）──
# 追跡用: 商品を決めない計測用のキー。除去してよい（識別には使わない）。
_TRACKING = re.compile(r"^(utm_[a-z0-9_]+|gclid|fbclid|msclkid|yclid|dclid|gbraid|wbraid|_ga|_gl|igshid|mc_cid|mc_eid|cid|sc_cid|scid)$", re.I)
# 商品識別用（値が商品を変えうる）。登録 URL が持たないキーは、商品マスター・登録内容の値と一致するときだけ許す
_IDENT_KEYS = {"capacity": "capacity", "storage": "capacity", "size": "capacity", "color": "color", "colour": "color",
               "model": "model", "modelnumber": "model", "model_number": "model", "sku": "model", "partnumber": "model", "part": "model",
               "jan": "jan", "janx": "jan", "pid": "model", "product": "model", "productid": "model", "product_id": "model", "itemid": "model",
               "edition": "edition", "variant": "edition", "bundle": "bundle", "set": "bundle", "kit": "bundle", "lens": "bundle"}
_REGION_BAD = re.compile(r"海外|輸入|並行|グローバル|global|overseas|import", re.I)
_REGION_OK = re.compile(r"国内|日本")
_BUNDLE_WORDS = re.compile(r"セット|同梱|bundle|キット|\bkit\b|パック|付き|\bset\b", re.I)
_LISTING_PATH = re.compile(r"(productlist|/list|/category|/search)", re.I)


def _n(v) -> str:
    return re.sub(r"[\s\-_/]", "", str(v or "")).upper()


def master_product(product_id: str) -> dict | None:
    """商品マスター（config/products.yaml）の 1 商品。読めなければ None（根拠不足として扱う）。"""
    global _MASTER
    if _MASTER is None:
        _MASTER = {}
        try:
            import os

            import yaml
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "config", "products.yaml")
            with open(path, encoding="utf-8") as f:
                d = yaml.safe_load(f)
            for p in (d.get("products", d) if isinstance(d, dict) else d) or []:
                if isinstance(p, dict) and p.get("id"):
                    _MASTER[str(p["id"])] = p
        except Exception:
            _MASTER = {}
    return _MASTER.get(str(product_id or ""))


_MASTER = None


def _master_capacity(product: dict, offer: dict) -> str:
    cap = _n((product or {}).get("capacity")) or _n((offer or {}).get("capacity"))
    if cap:
        return cap
    m = re.search(r"(\d+)\s*(GB|TB)", str((product or {}).get("name") or ""), re.I)
    return _n(m.group(0)) if m else ""


def _expected_for(kind: str, product_id: str, product: dict) -> str:
    o = _registry()
    ev = (getattr(o, "IDENTITY_EVIDENCE", {}) or {}).get(product_id) or {}
    offer = (getattr(o, "OFFICIAL_DIRECT_OFFERS", {}) or {}).get(product_id) or {}
    if kind == "capacity":
        return _master_capacity(product, offer)
    if kind == "color":
        return _n((product or {}).get("color") or ev.get("color"))
    if kind == "jan":
        return _n(ev.get("jan_code") or (product or {}).get("jan_code"))
    if kind == "model":
        return _n(ev.get("model_number") or (product or {}).get("model_number"))
    if kind == "edition":
        return _n(ev.get("edition") or (product or {}).get("edition"))
    if kind == "bundle":
        return _n(ev.get("bundle") or (product or {}).get("bundle"))
    return ""


def _identity_mismatch(product_id: str, product: dict) -> str:
    """商品マスターと登録内容の矛盾（容量・色・型番・JAN・国内/海外・本体/セット）。無ければ空。"""
    o = _registry()
    ev = (getattr(o, "IDENTITY_EVIDENCE", {}) or {}).get(product_id) or {}
    offer = (getattr(o, "OFFICIAL_DIRECT_OFFERS", {}) or {}).get(product_id) or {}
    product = product or {}
    for pk, rk in (("model_number", "model_number"), ("jan_code", "jan_code")):
        a, b = _n(product.get(pk)), _n(ev.get(rk))
        if a and b and a != b:
            return f"{pk}_mismatch"
    cap_a, cap_b = _n(product.get("capacity")) or _master_capacity({"name": product.get("name")}, {}), _n(offer.get("capacity"))
    if cap_a and cap_b and cap_a != cap_b:
        return "capacity_mismatch"
    for pk in ("color", "edition", "variant"):
        a = _n(product.get(pk))
        b = _n(ev.get(pk) or offer.get(pk))
        if a and b and a != b:
            return f"{pk}_mismatch"
    name = f"{product.get('name') or ''} {product.get('edition') or ''}"
    reg_edition = str(ev.get("edition") or "")
    if _REGION_BAD.search(name) and (not reg_edition or _REGION_OK.search(reg_edition)):
        return "region_mismatch"
    reg_bundle = str(ev.get("bundle") or "")
    if reg_bundle and re.search(r"本体のみ|ボディ", reg_bundle) and _BUNDLE_WORDS.search(name):
        return "bundle_mismatch"
    return ""


def observation_identity_mismatch(product_id: str, obs: dict | None, product: dict | None = None) -> str:
    """観測データ側が持つ識別情報（容量・色・型番・JAN・商品コード・SKU・版・セット）が、商品マスター・登録内容と矛盾しないか。
    観測に無い項目は矛盾とみなさない。同じ項目に複数の値（同一ページの複数 SKU）があれば曖昧として拒否。"""
    if not isinstance(obs, dict):
        return ""
    product = product or master_product(product_id) or {}
    pairs = (("capacity", "capacity"), ("color", "color"), ("model_number", "model"), ("jan_code", "jan"), ("product_code", "model"),
             ("sku", "model"), ("part_number", "model"), ("edition", "edition"), ("bundle", "bundle"))
    for key, kind in pairs:
        v = obs.get(key)
        if v in (None, "", [], ()):
            continue
        vals = [v] if not isinstance(v, (list, tuple, set)) else list(v)
        norm = {_n(x) for x in vals if _n(x)}
        if len(norm) > 1:
            return f"{key}_ambiguous"                     # 同一ページの複数 SKU・矛盾する値
        if norm:
            exp = _expected_for(kind, product_id, product)
            if not exp:
                return f"{key}_unverifiable"              # 観測に識別情報があるが、照合先が無い
            if next(iter(norm)) != exp:
                return f"{key}_mismatch"
    return ""


def _classify_query(query: tuple, reg_query: tuple, product_id: str, product: dict):
    """(拒否の理由 or 空, 残すクエリの組)。追跡用は除去、登録 URL のキーは 1 回だけ・同じ値、識別用は期待値と一致、不明は拒否。"""
    reg = dict(reg_query)
    counts: dict = {}
    for k, _v in query:
        counts[k.lower()] = counts.get(k.lower(), 0) + 1
    keep = []
    for k, v in query:
        kl = k.lower()
        if _SENSITIVE.search(k) or _SENSITIVE.search(v or ""):
            return "credential_like_query", ()
        if k in reg:
            if counts[kl] > 1:
                return "duplicate_query_key", ()
            if reg[k] != v:
                return "identity_query_mismatch", ()
            keep.append((k, v))
            continue
        if _TRACKING.match(kl):
            continue
        kind = _IDENT_KEYS.get(kl)
        if kind is None:
            return "unknown_query_key", ()                # 識別用か判断できないものは、除去して公式と認めない
        if counts[kl] > 1:
            return "duplicate_query_key", ()
        exp = _expected_for(kind, product_id, product)
        if not exp:
            return "identity_query_unverifiable", ()
        if _n(v) != exp:
            return "identity_query_mismatch", ()
        keep.append((k, v))
    for k in reg:
        if counts.get(k.lower(), 0) == 0:
            return "registered_query_missing", ()
    return "", tuple(keep)


def official_url_assess(product_id: str, url: str, product: dict | None = None, observation: dict | None = None) -> dict:
    """公式 URL の評価。{"ok","reason","url","status"}。status: confirmed（確定）/ reference（識別情報が足りず参考）/ rejected。"""
    out = {"ok": False, "reason": "", "url": "", "status": "rejected"}
    pid = str(product_id or "")
    reg = registered_urls(pid)
    if not reg:
        out["reason"] = "not_in_registry"
        return out
    product = product if product is not None else (master_product(pid) or {})
    p = _canon_parts(url)
    if p is None:
        out["reason"] = "url_invalid"
        return out
    host, path, query = p
    if any(_SENSITIVE.search(k) or _SENSITIVE.search(v or "") for k, v in query):
        out["reason"] = "credential_like_query"
        return out
    reason_last = "not_registered_url"
    for r in reg:
        rp = _canon_parts(r)
        if rp is None:
            continue
        rhost, rpath, rquery = rp
        if host != rhost or path != rpath:
            continue
        why, keep = _classify_query(query, rquery, pid, product)
        if why:
            reason_last = why
            continue
        tok = HOST_BRAND.get(host)
        brand = str((product or {}).get("brand") or "").lower()
        if tok and brand and tok not in brand:
            out["reason"] = "maker_mismatch"
            return out
        mm = _identity_mismatch(pid, product) or observation_identity_mismatch(pid, observation, product)
        if mm:
            out["reason"] = mm
            return out
        o = _registry()
        kind = o.price_kind_of(pid, HOST_SOURCE.get(host, ""))
        if kind not in o.PRICE_KINDS:
            out["reason"] = "price_kind_unregistered"
            return out
        qs = "&".join(f"{k}={v}" for k, v in keep)
        canon = f"https://{host}{'' if path == '/' else path}{'?' + qs if qs else ''}"
        listing = bool(_LISTING_PATH.search(path)) or (o.VERIFIED_URLS.get(pid) or {}).get("link_type") == "category"
        if listing:                                       # 一覧・カテゴリのページは、対象商品の行（商品コード）を観測が示したときだけ確定
            code = _n((observation or {}).get("product_code"))
            exp = _expected_for("model", pid, product)
            if not code or not exp or code != exp:
                out.update(reason="row_unidentified", url=canon, status="reference")
                return out
        out.update(ok=True, reason="ok", url=canon, status="confirmed")
        return out
    out["reason"] = reason_last
    return out


def official_url_check(product_id: str, url: str, product: dict | None = None, observation: dict | None = None):
    """(採用してよいか, 理由, 正規化した公式 URL)。参考（reference）・拒否は採用しない。"""
    a = official_url_assess(product_id, url, product, observation)
    return a["ok"], a["reason"], a["url"] if a["ok"] else ""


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
    ok, why, canon = official_url_check(product_id, str(pt.get("url") or ""), product, {"product_code": pt.get("code")} if pt.get("code") else None)
    if not ok:
        return False, why
    # 保存された URL は正規化済みであること（正規化と異なる URL をそのまま信じない）
    return True, "ok"
