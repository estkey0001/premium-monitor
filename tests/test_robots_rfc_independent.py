# -*- coding: utf-8 -*-
"""差分 27 ケースの独立確認: 標準ライブラリ・Protego のどちらにも依存しない、RFC 9309 の手書きの評価器で答えを出し、保存してある答え（cases.json）と照合する。
評価器の規則: グループの選択（最も具体的な User-agent、無ければ *）、最長一致、同じ長さは Allow、`*` は任意の列、末尾の `$` は終端、
パスは % エンコードの正規化（予約でない文字の % 表記は復号して比較、大文字小文字は区別）、`/robots.txt` は常に許可、解析できない行は無視。"""
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit, quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.collectors import robots_compare as rc  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "robots"


_UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def _norm(path: str) -> str:
    """RFC 3986 の正規化: 予約されていない文字の % 表記は復号、それ以外の % 表記は大文字の 16 進にそろえ（%2F は区切りの / と別物のまま）、非 ASCII は UTF-8 の % 表記にする。"""
    out, i, raw = [], 0, path
    while i < len(raw):
        ch = raw[i]
        if ch == "%" and i + 2 < len(raw) + 0 and re.fullmatch(r"[0-9A-Fa-f]{2}", raw[i + 1:i + 3] or ""):
            c = chr(int(raw[i + 1:i + 3], 16))
            out.append(c if c in _UNRESERVED else "%" + raw[i + 1:i + 3].upper())
            i += 3
        elif ord(ch) > 127:
            out.append("".join("%%%02X" % b for b in ch.encode("utf-8")))
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _pattern(p: str):
    anchored = p.endswith("$")
    core = p[:-1] if anchored else p
    rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in _norm(core))
    return re.compile("^" + rx + ("$" if anchored else ""))


def evaluate(body: str, agent: str, url: str) -> bool:
    u = urlsplit(url)
    path = (u.path or "/") + (("?" + u.query) if u.query else "")
    if u.path == "/robots.txt":
        return True
    groups, cur, seen_rule = [], None, False
    for raw in body.lstrip("\ufeff").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = (x.strip() for x in line.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            if cur is None or seen_rule:
                cur, seen_rule = {"agents": [], "rules": []}, False
                groups.append(cur)
            cur["agents"].append(v.lower())
        elif k in ("allow", "disallow") and cur is not None:
            seen_rule = True
            if v:                                           # 空の Disallow は「何も禁止しない」。空の Allow も効果なし
                cur["rules"].append((k == "allow", _pattern(v), len(_norm(v.rstrip("$")))))
            continue
    a = agent.lower().split("/", 1)[0].strip()             # 製品名（版 /1.0 は照合に使わない。RFC は大文字小文字を区別しない）
    best = None
    for g in groups:                                       # 同じ製品名の複数のグループは併合する。製品名のグループが 1 つでもあれば * は使わない
        if a in g["agents"]:
            best = g if best is None else {"agents": [a], "rules": best["rules"] + g["rules"]}
    if best is None:
        for g in groups:
            if "*" in g["agents"]:
                best = g if best is None else {"agents": ["*"], "rules": best["rules"] + g["rules"]}
    if best is None:
        return True
    hit, hit_len, hit_allow = None, -1, True
    for allow, rx, ln in best["rules"]:
        if rx.match(_norm(path)) and (ln > hit_len or (ln == hit_len and allow and not hit_allow)):
            hit, hit_len, hit_allow = rx, ln, allow
    return True if hit is None else hit_allow


def _differences():
    rep = rc.compare_cases(rc.load_cases(FIX))
    return rep, rep["looser"] + rep["safer"]


def test_差分27件の期待値を独立の評価器で再計算し_保存済みの答えと一致する():
    rep, diffs = _differences()
    if not rep["protego_available"]:
        assert rep["status"] in ("not_run", "completed")
        return
    assert len(diffs) == 27
    cases = {c["id"]: c for c in rc.load_cases(FIX)}
    mism = []
    for r in diffs:
        c = cases[r["id"]]
        body = c["body"]
        mine = evaluate(body, c["user_agent"], c["url"])
        if c.get("rfc") is not None and mine != c["rfc"]:
            mism.append((r["id"], mine, c["rfc"]))
    assert mism == [], mism


def test_独立の評価器は_差分のない全ケースでも保存済みの答えと一致する():
    bad = []
    for c in rc.load_cases(FIX):
        if c.get("rfc") is None:
            continue
        body = c["body"]
        if evaluate(body, c["user_agent"], c["url"]) != c["rfc"]:
            bad.append(c["id"])
    assert bad == [], bad
