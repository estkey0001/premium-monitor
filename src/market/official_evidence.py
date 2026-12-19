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


# ── 識別項目の正規化（URL のクエリ・観測データ・商品マスター・公式レジストリで同じ意味の項目は同じ「種類」にそろえる）──
# 種類: capacity（容量）/ color（色）/ jan（JAN）/ model_number（型番）/ model_name（モデル名）/ sku（SKU・部品番号）/
#       code（販売店の商品コード。RICOH の S0001551 など）/ edition（版）/ region（地域）/ bundle（本体・セット）
# 名称が似ていても意味が違うものは統合しない: 型番(model_number) ≠ モデル名(model_name) ≠ SKU・部品番号(sku) ≠ 販売店の商品コード(code)。
# 観測データの product_id は当方の商品 ID（site の商品コードではない）なので、観測側の別名表には入れない。
_QUERY_ALIASES = {"capacity": "capacity", "storage": "capacity", "color": "color", "colour": "color", "jan": "jan", "janx": "jan", "jan_code": "jan",
                  "model_number": "model_number", "modelnumber": "model_number", "model": "model_name", "model_name": "model_name",
                  "sku": "sku", "partnumber": "sku", "part_number": "sku", "part": "sku", "variant_sku": "sku",
                  "pid": "code", "productid": "code", "product_id": "code", "itemid": "code", "item_code": "code", "product_code": "code",
                  "edition": "edition", "variant": "edition", "region": "region", "market": "region",
                  "bundle": "bundle", "set": "bundle", "kit": "bundle", "lens": "bundle"}
_OBS_ALIASES = {"capacity": "capacity", "storage": "capacity", "storage_capacity": "capacity", "color": "color", "colour": "color",
                "jan": "jan", "jan_code": "jan", "model_number": "model_number", "modelnumber": "model_number", "model": "model_name", "model_name": "model_name",
                "sku": "sku", "part_number": "sku", "partnumber": "sku", "variant_sku": "sku", "product_code": "code",
                "edition": "edition", "variant": "edition", "region": "region", "market": "region", "bundle": "bundle", "body_kit": "bundle"}
_TRACKING = re.compile(r"^(utm_[a-z0-9_]+|gclid|fbclid|msclkid|yclid|dclid|gbraid|wbraid|_ga|_gl|igshid|mc_cid|mc_eid|cid|sc_cid|scid)$", re.I)
_REGION_BAD = re.compile(r"海外|輸入|並行|グローバル|global|overseas|import|\bus\b|\beu\b|\buk\b", re.I)
_REGION_OK = re.compile(r"国内|日本|\bjp\b|japan", re.I)
_BUNDLE_KIT = re.compile(r"セット|同梱|bundle|キット|\bkit\b|パック|付き|\bset\b", re.I)
_BUNDLE_BODY = re.compile(r"本体|ボディ|body|単体|not_applicable|^none$", re.I)
_LISTING_PATH = re.compile(r"(productlist|/list|/category|/search)", re.I)
_MODEL_VARIANT_WORDS = {"pro", "max", "plus", "air", "mini", "ultra", "duo", "e", "se", "mk", "mark"}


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


def _evidence(product_id: str):
    o = _registry()
    return ((getattr(o, "IDENTITY_EVIDENCE", {}) or {}).get(product_id) or {}, (getattr(o, "OFFICIAL_DIRECT_OFFERS", {}) or {}).get(product_id) or {})


def variant_skus(product_id: str) -> dict:
    """登録された正規 SKU（部品番号）→ (容量, 色, 価格)。1 商品に複数の正規 SKU（色違い）がある。正規化した SKU をキーにする。"""
    ev, _ = _evidence(product_id)
    return {_n(k): v for k, v in (ev.get("variant_skus") or {}).items()}


def _master_capacity(product: dict, offer: dict) -> str:
    cap = _n((product or {}).get("capacity")) or _n((offer or {}).get("capacity"))
    if cap:
        return cap
    m = re.search(r"(\d+)\s*(GB|TB)", str((product or {}).get("name") or ""), re.I)
    return _n(m.group(0)) if m else ""


def _expected(kind: str, pid: str, product: dict) -> set:
    """その種類で、この商品として認めてよい値の集合（正規化済み）。空なら照合先なし（識別情報が登録されていない）。"""
    ev, offer = _evidence(pid)
    vs = variant_skus(pid)
    if kind == "capacity":
        return {x for x in (_master_capacity(product, offer),) if x}
    if kind == "color":
        c = _n((product or {}).get("color") or ev.get("color"))
        return {c} if c else {_n(v[1]) for v in vs.values() if len(v) > 1}                  # 色の指定が無い商品は、登録された色違いの SKU の色の範囲
    if kind == "jan":
        return {x for x in (_n(ev.get("jan_code") or (product or {}).get("jan_code")),) if x}
    if kind == "model_number":
        return {x for x in (_n(ev.get("model_number") or (product or {}).get("model_number")),) if x}
    if kind == "model_name":
        return {x for x in (_n(ev.get("model_name")),) if x}
    if kind == "sku":
        return set(vs) | {x for x in (_n(ev.get("model_number")),) if x and not vs}         # SKU・部品番号は、登録された正規 SKU（色違い含む）か、SKU を型番として登録した商品の型番
    if kind == "code":
        return {x for x in (_n(ev.get("model_number")),) if x}                              # 販売店の商品コード（RICOH の S-code）は、登録の型番欄
    if kind == "edition":
        return {x for x in (_n(ev.get("edition") or (product or {}).get("edition")),) if x}
    return set()


def _region_class(v) -> str:
    s = str(v or "")
    if _REGION_BAD.search(s):
        return "overseas"
    return "domestic" if _REGION_OK.search(s) else ""


def _bundle_class(v) -> str:
    s = str(v or "")
    if _BUNDLE_KIT.search(s):
        return "kit"
    return "body" if _BUNDLE_BODY.search(s) else "other"


def _name_matches_model(model_name: str, name: str) -> bool:
    """商品名が登録のモデル名の続きとして一致するか（iPhone 17 と iPhone 17 Pro を取り違えない）。モデル名が登録されていなければ判定しない。"""
    mt = [t for t in re.split(r"\s+", str(model_name or "").lower().strip()) if t]
    nt = [t for t in re.split(r"[\s　]+", str(name or "").lower().strip()) if t]
    if not mt or not nt:
        return True
    if nt[:len(mt)] != mt:
        return False
    return not (len(nt) > len(mt) and nt[len(mt)] in _MODEL_VARIANT_WORDS)


def _identity_mismatch(product_id: str, product: dict) -> str:
    """商品マスターと登録内容の矛盾（商品ID・モデル名・容量・色・型番・JAN・国内/海外・本体/セット）。無ければ空。"""
    ev, offer = _evidence(product_id)
    product = product or {}
    if product.get("id") and str(product.get("id")) != str(product_id):
        return "product_id_mismatch"
    if ev.get("model_name") and not _name_matches_model(ev["model_name"], product.get("name")):
        return "model_name_mismatch"
    for pk, rk in (("model_number", "model_number"), ("jan_code", "jan_code")):
        a, b = _n(product.get(pk)), _n(ev.get(rk))
        if a and b and a != b:
            return f"{pk}_mismatch"
    cap_a, cap_b = _n(product.get("capacity")) or _master_capacity({"name": product.get("name")}, {}), _n(offer.get("capacity"))
    if cap_a and cap_b and cap_a != cap_b:
        return "capacity_mismatch"
    for pk in ("edition", "variant"):
        a, b = _n(product.get(pk)), _n(ev.get(pk) or offer.get(pk))
        if a and b and a != b:
            return f"{pk}_mismatch"
    vs = variant_skus(product_id)
    pc = _n(product.get("color"))
    if pc and vs and pc not in {_n(v[1]) for v in vs.values() if len(v) > 1}:
        return "color_mismatch"
    if pc and not vs and _n(ev.get("color")) and pc != _n(ev.get("color")):
        return "color_mismatch"
    name = f"{product.get('name') or ''} {product.get('edition') or ''}"
    reg_edition = str(ev.get("edition") or "")
    if _REGION_BAD.search(name) and (not reg_edition or _REGION_OK.search(reg_edition)):
        return "region_mismatch"
    reg_bundle = str(ev.get("bundle") or "")
    if reg_bundle and _bundle_class(reg_bundle) == "body" and _BUNDLE_KIT.search(name):
        return "bundle_mismatch"
    return ""


def _check_value(kind: str, pid: str, product: dict, val) -> str:
    """1 つの値を、その種類の期待値と照合する。矛盾・照合先なしなら理由、問題なければ空。"""
    if kind == "region":
        c = _region_class(val)
        reg = _region_class(_evidence(pid)[0].get("edition"))
        return "region_mismatch" if (c == "overseas" or (c and reg and c != reg) or not c) else ""
    if kind == "bundle":
        reg = _evidence(pid)[0].get("bundle")
        if not reg:
            return "bundle_unverifiable"
        return "bundle_mismatch" if _bundle_class(val) != _bundle_class(reg) else ""
    if kind == "model_name":
        mn = _evidence(pid)[0].get("model_name")
        if not mn:
            return "model_name_unverifiable"
        return "" if _n(val) == _n(mn) else "model_name_mismatch"
    exp = _expected(kind, pid, product)
    label = {"jan": "jan_code", "code": "product_code"}.get(kind, kind)
    if not exp:
        return f"{label}_unverifiable"
    return "" if _n(val) in exp else f"{label}_mismatch"


def _sku_consistency(pid: str, sku_vals: set, cap_vals: set, color_vals: set, product: dict) -> str:
    """登録された正規 SKU は、その SKU の容量・色と観測の容量・色が矛盾しないこと（容量違いの SKU は別商品）。"""
    vs = variant_skus(pid)
    for k in sku_vals:
        v = vs.get(k)
        if not v:
            continue
        if cap_vals and _n(v[0]) not in cap_vals:
            return "sku_capacity_mismatch"
        if color_vals and len(v) > 1 and _n(v[1]) not in color_vals:
            return "sku_color_mismatch"
        exp = _expected("capacity", pid, product)
        if exp and _n(v[0]) not in exp:
            return "sku_capacity_mismatch"
        mc = _n((product or {}).get("color"))
        if mc and len(v) > 1 and _n(v[1]) != mc:
            return "sku_color_mismatch"
    return ""


def collect_identity(fields: dict | None, aliases: dict) -> tuple:
    """観測・クエリの項目を意味の種類ごとに集める。(種類→値の集合, 理由)。同じ種類の別名で値が矛盾する・複数の値があるときは理由を返す。"""
    by: dict = {}
    reason = ""
    for k, v in (fields or {}).items():
        kind = aliases.get(str(k).lower())
        if kind is None or v in (None, "", [], (), set()):
            continue
        vals = list(v) if isinstance(v, (list, tuple, set)) else [v]
        norm = {_n(x) if kind not in ("region", "bundle", "model_name", "edition") else str(x) for x in vals if str(x).strip()}
        if len(vals) > 1 and len(norm) > 1:
            reason = reason or f"{kind}_ambiguous"                  # 同一ページの複数 SKU など、対象を 1 つに決められない
        by.setdefault(kind, set()).update(norm)
    for kind, vs_ in by.items():
        if len(vs_) > 1 and not reason:
            reason = f"{kind}_conflict"                               # storage と capacity が矛盾する、sku と part_number が違う、など
    return by, reason


def observation_identity_mismatch(product_id: str, obs: dict | None, product: dict | None = None) -> str:
    """観測データの識別情報（容量・色・型番・JAN・商品コード・SKU・部品番号・版・地域・セット）が、商品マスター・登録内容と矛盾しないか。
    観測に無い項目は矛盾とみなさない。矛盾・複数の値・照合先なしは理由を返す。"""
    if not isinstance(obs, dict):
        return ""
    product = product or master_product(product_id) or {}
    if obs.get("product_id") and str(obs["product_id"]) != str(product_id):
        return "product_id_mismatch"
    by, why = collect_identity(obs, _OBS_ALIASES)
    if why:
        return why
    for kind, vals in by.items():
        for val in vals:
            r = _check_value(kind, product_id, product, val)
            if r:
                return r
    if "sku" in by and "model_number" in by and not variant_skus(product_id) and by["sku"] != by["model_number"]:
        return "model_sku_conflict"                                   # 型番と SKU の矛盾
    r = _sku_consistency(product_id, by.get("sku", set()), by.get("capacity", set()), by.get("color", set()), product)
    return r


def multi_sku_page(product_id: str) -> bool:
    """登録 URL の商品ページが複数の容量・色の SKU を同じ URL で売るか（URL の一致だけでは個別 SKU の価格を確定できない）。"""
    ev, offer = _evidence(product_id)
    return bool(ev.get("variant_skus")) or bool(str(offer.get("capacity") or "").strip())


def _selected_sku_evidence(product_id: str, obs: dict | None) -> bool:
    """観測が、対象の SKU（登録された正規 SKU）か対象の容量を実際に選択して取得したことを示しているか。"""
    by, why = collect_identity(obs, _OBS_ALIASES)
    if why:
        return False
    return bool(by.get("sku", set()) & set(variant_skus(product_id))) or bool(by.get("capacity"))


def _classify_query(query: tuple, reg_query: tuple, product_id: str, product: dict):
    """(拒否の理由 or 空, 残すクエリの組)。追跡用は除去、登録 URL のキーは 1 回だけ・同じ値、識別用は期待値と一致、不明は拒否。
    同じ意味の別名（storage と capacity など）が矛盾した場合も拒否する。"""
    reg = dict(reg_query)
    counts: dict = {}
    for k, _v in query:
        counts[k.lower()] = counts.get(k.lower(), 0) + 1
    keep, seen = [], {}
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
        kind = _QUERY_ALIASES.get(kl)
        if kind is None:
            return "unknown_query_key", ()                # 識別用か判断できないものは、除去して公式と認めない
        if counts[kl] > 1:
            return "duplicate_query_key", ()
        if kind in seen and seen[kind] != (_n(v) if kind not in ("region", "bundle", "model_name", "edition") else v):
            return "identity_query_conflict", ()          # 同じ意味の別名どうしが矛盾（storage=512GB と capacity=256GB など）
        seen[kind] = _n(v) if kind not in ("region", "bundle", "model_name", "edition") else v
        why = _check_value(kind, product_id, product, v)
        if why:
            return ("identity_query_unverifiable" if why.endswith("unverifiable") else "identity_query_mismatch"), ()
        keep.append((k, v))
    for k in reg:
        if counts.get(k.lower(), 0) == 0:
            return "registered_query_missing", ()
    return "", tuple(keep)


def official_url_assess(product_id: str, url: str, product: dict | None = None, observation: dict | None = None) -> dict:
    """公式 URL の評価。{"ok","reason","url","status"}。status: confirmed（確定）/ reference（識別情報が足りず参考）/ rejected。
    公式サイトの URL であること（ok の前提）と、対象 SKU の価格が確認できたこと（confirmed）は別。"""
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
            if mm.endswith(("_ambiguous", "_conflict")):             # 複数の SKU が同時に含まれる・同じ意味の項目が矛盾: 対象を決められない（参考。確定価格にしない）
                out["status"] = "reference"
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
            by, _w = collect_identity(observation, _OBS_ALIASES)
            exp = _expected("code", pid, product)
            if not exp or not (by.get("code") and by["code"] <= exp):
                out.update(reason="row_unidentified", url=canon, status="reference")
                return out
        if multi_sku_page(pid) and not _selected_sku_evidence(pid, observation):
            out.update(reason="sku_unselected", url=canon, status="reference")                # 共通ページ: URL 一致だけでは個別 SKU の価格を確定できない
            return out
        out.update(ok=True, reason="ok", url=canon, status="confirmed")
        return out
    out["reason"] = reason_last
    return out


def official_url_check(product_id: str, url: str, product: dict | None = None, observation: dict | None = None):
    """(採用してよいか, 理由, 正規化した公式 URL)。参考（reference）・拒否は採用しない。"""
    a = official_url_assess(product_id, url, product, observation)
    return a["ok"], a["reason"], a["url"] if a["ok"] else ""


def registry_price(product_id: str):
    """公式レジストリが（確認日・URL・同一性の証拠つきで）記録している価格。無ければ None。"""
    o = _registry()
    v = (o.VERIFIED_URLS.get(product_id) or {}).get("price")
    if v is None:
        v = ((getattr(o, "LIST_PRICES", {}) or {}).get(product_id) or {}).get("price")
    return v


def registry_basis_ok(product_id: str, price, observation: dict | None = None) -> bool:
    """URL を持たない公式価格の観測が、レジストリの記録と同じ価格で、識別情報に矛盾が無いか（レジストリ由来の根拠）。"""
    rp = registry_price(product_id)
    if rp is None or not isinstance(price, (int, float)) or isinstance(price, bool) or int(price) != int(rp):
        return False
    product = master_product(product_id) or {}
    return not (_identity_mismatch(product_id, product) or observation_identity_mismatch(product_id, observation, product))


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
    obs = {k: pt.get(k) for k in ("code", "sku", "capacity", "color") if pt.get(k)}
    if obs.get("code"):
        obs["product_code"] = obs.pop("code")
    ok, why, canon = official_url_check(product_id, str(pt.get("url") or ""), product, obs or None)
    if not ok:
        return False, why
    # 保存された URL は正規化済みであること（正規化と異なる URL をそのまま信じない）
    return True, "ok"
