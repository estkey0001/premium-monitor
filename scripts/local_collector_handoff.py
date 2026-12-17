#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mac mini 収集環境の試作: 収集結果の「受け渡しバンドル」の検証と、非公開の置き場への書き出し。

launchd への登録・常駐化・runner の登録・外部サービスへの接続は行わない（ローカルで検証するだけ）。
設計の根拠は internal/audits/2026-12-15_価格取得基盤/ と ops/mac_mini_collector/README.md。

守ること（公開リポジトリに入れてはいけないものを、書き出す前に止める）:
  - 生HTML・Cookie・認証情報・トークン・絶対パスを含むバンドルは受け付けない
  - 書き出し先が git の作業ツリー（公開リポジトリ）の中なら拒否する
  - 公開してよいかは、収集データ自身の public_ok では決めない。独立した「公開許可台帳」（publication_ledger/1）に
    取得元が登録され、承認済み・期限内・許可の種類が合う場合だけ公開側に出す（未登録・期限切れ・未承認は非公開）
  - 公開用の出力は必要な項目だけを明示的に選んで作る（元の行をそのまま出さない。未知の項目は落とす）
  - 観測時刻（observed_at）は収集の成功した時刻だけ。失敗の時刻を観測時刻にしない・書き換えない

バンドル形式: {"schema": "collector_handoff/1", "collected_at": ISO, "collector": 名前, "rows": [行...]}
行: {"product_id","shop","price_type","price","observed_at","source_url","status"}（public_ok は参考。信用しない）
公開許可台帳: {"schema": "publication_ledger/1", "sources": [{"source_id","official_domains","fetch_allowed","internal_use_allowed",
  "storage_allowed","price_republish_allowed","aggregate_publish_allowed","evidence_urls","verified_at","expires_at",
  "approval_status"}]}。source_id は行の shop と一致させる
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
import statistics
from pathlib import Path
from urllib.parse import urlparse

SCHEMA = "collector_handoff/1"
LEDGER_SCHEMA = "publication_ledger/1"
JST = timezone(timedelta(hours=9))
LEDGER_KEYS = ("source_id", "official_domains", "fetch_allowed", "internal_use_allowed", "storage_allowed",
               "price_republish_allowed", "aggregate_publish_allowed", "aggregate_kinds", "evidence_urls",
               "verified_at", "expires_at", "approval_status")
# 集計として公開してよい種類。台帳に明示した種類だけを出す（店舗数が足りていても、種類の許可が無ければ出さない）
AGGREGATE_KINDS = ("count", "max", "min", "mean", "median")
LEDGER_FLAGS = ("fetch_allowed", "internal_use_allowed", "storage_allowed", "price_republish_allowed",
                "aggregate_publish_allowed")
# 公開側に出してよい項目（これ以外は元の行にあっても出さない）
# 台帳の任意の許可（既定は false＝非公開）。個別価格の公開（price_republish_allowed）とは独立に管理する
OPTIONAL_LEDGER_FLAGS = ("evidence_url_publish_allowed", "stock_publish_allowed")
PUBLIC_ROW_FIELDS = ("product_id", "shop", "price_type", "price", "observed_at", "source_url")
MIN_SOURCES_FOR_AGGREGATE = 2     # 1店だけの「集計」はその店の価格そのものなので、集計として出さない
REQUIRED = ("product_id", "shop", "price_type", "price", "observed_at", "source_url", "status")
ALLOWED_ROW_KEYS = {"product_id", "shop", "price_type", "price", "observed_at", "source_url", "status", "public_ok"}
PRICE_TYPES = {"buyback_new", "buyback_used", "buyback_reference_max", "retail_listing"}   # 混ぜない
STATUSES = {"ok", "site_blocked", "not_listed", "price_not_found", "not_attempted"}
FORBIDDEN_KEYS = {"html", "raw_html", "body", "cookie", "cookies", "set-cookie", "authorization", "token", "api_key",
                  "apikey", "password", "secret", "session"}
_PATH = re.compile(r"(?:/Users/|/home/|/private/|[A-Za-z]:\\\\)")
_SECRET = re.compile(r"(?:ghp_|github_pat_|sk-[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{12,}|xox[bp]-)")


def validate(bundle: dict) -> list[str]:
    """問題のリスト。空なら受け付けてよい。"""
    errs: list[str] = []
    if not isinstance(bundle, dict) or bundle.get("schema") != SCHEMA:
        return [f"schema が {SCHEMA} ではない"]
    rows = bundle.get("rows")
    if not isinstance(rows, list):
        return ["rows が配列ではない"]

    def walk(o, where):
        if isinstance(o, dict):
            for k, v in o.items():
                if str(k).lower() in FORBIDDEN_KEYS:
                    errs.append(f"{where}: 持ち込めない項目 {k}")
                walk(v, f"{where}.{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{where}[{i}]")
        elif isinstance(o, str):
            if _PATH.search(o):
                errs.append(f"{where}: 絶対パスを含む")
            if _SECRET.search(o):
                errs.append(f"{where}: 認証情報らしい文字列を含む")
            if len(o) > 2000 or re.search(r"<\s*(?:html|body|script|div)\b", o, re.I):
                errs.append(f"{where}: 生HTMLらしい長い文字列")
    walk(bundle, "bundle")
    for i, r in enumerate(rows):
        w = f"rows[{i}]"
        if not isinstance(r, dict):
            errs.append(f"{w}: 行が辞書ではない")
            continue
        extra = sorted(set(r) - ALLOWED_ROW_KEYS)
        if extra:
            errs.append(f"{w}: 未知の項目 {extra}（持ち込まない）")
        miss = [k for k in REQUIRED if k not in r]
        if miss:
            errs.append(f"{w}: 必須項目なし {miss}")
            continue
        if r["price_type"] not in PRICE_TYPES:
            errs.append(f"{w}: price_type が不正 {r['price_type']}")
        if r["status"] not in STATUSES:
            errs.append(f"{w}: status が不正 {r['status']}")
        why = _url_problem(r.get("source_url"))
        if why:
            errs.append(f"{w}: source_url が不正（{why}）")
        ok = r["status"] == "ok"
        if ok and not (isinstance(r["price"], int) and not isinstance(r["price"], bool) and r["price"] > 0):
            errs.append(f"{w}: 成功の行は正の整数の価格が要る")
        if not ok and r["price"] not in (None,):
            errs.append(f"{w}: 失敗・未試行の行に価格を入れない（0円にしない）")
        if not ok and r.get("observed_at"):
            errs.append(f"{w}: 失敗・未試行の行に観測時刻を入れない（失敗の時刻を観測にしない）")
        if ok and not r.get("observed_at"):
            errs.append(f"{w}: 成功の行は観測時刻が要る")
    return errs


def _url_problem(url) -> str:
    """URL の問題（空なら良い）。https のみ・認証情報（user:pass@）なし・クエリにトークンらしい項目なし。"""
    if not url:
        return ""
    try:
        u = urlparse(str(url))
    except ValueError:
        return "解釈できない"
    if u.scheme != "https":
        return "https ではない"
    if u.username or u.password or "@" in (u.netloc or ""):
        return "URL に認証情報"
    if re.search(r"(?i)(token|key|secret|password|session|auth)=", u.query or ""):
        return "クエリに認証情報らしい項目"
    return ""


def _dt(v):
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=JST)


def validate_ledger(ledger) -> list[str]:
    """公開許可台帳の形の問題。空なら読んでよい。"""
    if not isinstance(ledger, dict) or ledger.get("schema") != LEDGER_SCHEMA:
        return [f"台帳の schema が {LEDGER_SCHEMA} ではない"]
    errs, seen = [], set()
    for i, e in enumerate(ledger.get("sources") or []):
        w = f"sources[{i}]"
        if not isinstance(e, dict):
            errs.append(f"{w}: 辞書ではない")
            continue
        extra = sorted(set(e) - set(LEDGER_KEYS) - set(OPTIONAL_LEDGER_FLAGS))
        miss = [k for k in LEDGER_KEYS if k not in e]
        if extra or miss:
            errs.append(f"{w}: 項目の過不足 余分={extra} 不足={miss}")
            continue
        if e["source_id"] in seen:
            errs.append(f"{w}: source_id が重複")
        seen.add(e["source_id"])
        if not isinstance(e["official_domains"], list) or not e["official_domains"]:
            errs.append(f"{w}: official_domains が空")
        for f in LEDGER_FLAGS:
            if not isinstance(e[f], bool):
                errs.append(f"{w}: {f} は true/false")
        for f in OPTIONAL_LEDGER_FLAGS:
            if f in e and not isinstance(e[f], bool):
                errs.append(f"{w}: {f} は true/false")
        kinds = e["aggregate_kinds"]
        if not isinstance(kinds, list) or any(k not in AGGREGATE_KINDS for k in kinds):
            errs.append(f"{w}: aggregate_kinds は {list(AGGREGATE_KINDS)} の部分集合の配列")
        elif kinds and not e["aggregate_publish_allowed"]:
            errs.append(f"{w}: aggregate_kinds があるのに aggregate_publish_allowed が false")
        if e["approval_status"] not in ("approved", "pending", "rejected"):
            errs.append(f"{w}: approval_status が不正")
        if not e["evidence_urls"] or any(_url_problem(u) or not u for u in e["evidence_urls"]):
            errs.append(f"{w}: 根拠 URL が空・不正")
    return errs


def permission(ledger, source_id: str, flag: str, now: datetime | None = None) -> tuple[bool, str]:
    """取得元 source_id に、許可の種類 flag（LEDGER_FLAGS のどれか）があるか。(可否, 理由)。

    未登録・承認されていない・期限切れ・確認日が読めない・その許可が false は、すべて不可（既定は非公開）。
    """
    now = now or datetime.now(JST)
    if validate_ledger(ledger):
        return False, "ledger_invalid"
    e = next((x for x in ledger["sources"] if x["source_id"] == source_id), None)
    if e is None:
        return False, "not_registered"
    if e["approval_status"] != "approved":
        return False, "not_approved"
    exp, ver = _dt(e["expires_at"]), _dt(e["verified_at"])
    if exp is None or ver is None:
        return False, "date_unreadable"
    if exp <= now:
        return False, "expired"
    if ver > now + timedelta(minutes=5):
        return False, "verified_in_future"
    if not e.get(flag):
        return False, f"{flag}_false"
    return True, "ok"


def _domain_ok(url, domains) -> bool:
    host = (urlparse(str(url or "")).hostname or "").lower()
    return bool(host) and any(host == d.lower() or host.endswith("." + d.lower()) for d in domains)


def _consistent(row: dict, ledger: dict) -> bool:
    """行の取得元（shop）と URL が、台帳の公式ドメインと食い違わない。"""
    e = next((x for x in ledger["sources"] if x["source_id"] == row.get("shop")), None)
    return bool(e) and _domain_ok(row.get("source_url"), e["official_domains"])


# 保存してよい条件: 取得・内部利用・保存の3つの許可がすべて有効で、取得元と URL が整合する。
# 公開の許可（再掲載・集計）はこの条件を満たした行にだけ意味があり、保存・取得の禁止を打ち消さない。
STORE_FLAGS = ("fetch_allowed", "internal_use_allowed", "storage_allowed")


def store_decision(row, ledger, now: datetime | None = None) -> tuple[bool, str]:
    """この行を永続保存してよいか。(可否, 理由)。台帳なし・不正・未登録・未承認・期限切れ・禁止・対象外ドメインは不可。"""
    if not isinstance(ledger, dict) or validate_ledger(ledger):
        return False, "ledger_invalid_or_missing"
    if not isinstance(row, dict):
        return False, "row_invalid"
    shop = str(row.get("shop"))
    if not any(x["source_id"] == shop for x in ledger["sources"]):
        return False, "not_registered"
    for flag in STORE_FLAGS:
        ok, why = permission(ledger, shop, flag, now)
        if not ok:
            return False, why
    if not _consistent(row, ledger):
        return False, "source_mismatch"
    return True, "ok"


def _count(d: dict, key: str) -> None:
    d[key] = d.get(key, 0) + 1


def split_rows(bundle: dict, ledger, now: datetime | None = None) -> tuple[list[dict], dict]:
    """行を「保存してよい行」と、保存しない理由ごとの件数（価格・URL は含めない）に分ける。"""
    now = now or datetime.now(JST)
    keep, withheld = [], {}
    for r in bundle.get("rows") or []:
        ok, why = store_decision(r, ledger, now)
        if ok:
            keep.append(r)
        else:
            _count(withheld, why)
    return keep, withheld


def _aggregate_values(kind: str, prices: list[int]):
    if kind == "count":
        return len(prices)
    if kind == "max":
        return max(prices)
    if kind == "min":
        return min(prices)
    if kind == "mean":
        return round(sum(prices) / len(prices))
    if kind == "median":
        return int(statistics.median(prices))
    raise ValueError(kind)


def public_view(bundle: dict, ledger, now: datetime | None = None) -> dict:
    """公開側に出してよい内容。保存してよい行（store_decision）の中から、公開の許可があるものだけ。

    rows: 価格の再掲載が許可された取得元の成功行（項目は PUBLIC_ROW_FIELDS を明示して選ぶ）
    aggregates: 集計の公開だけが許可された取得元。商品×価格の種類ごとに、2店以上で、関わる全取得元が
                その種類（count・max・min・mean・median）を aggregate_kinds に明示しているときだけ、その種類を出す。
                店舗数だけでは出さない。最高値・最低値は個別価格そのものになりうるため、台帳に明示した場合に限る。
    台帳が無い・読めない・何も許可が無ければ、どちらも空。
    """
    now = now or datetime.now(JST)
    out = {"rows": [], "aggregates": [], "withheld": {}}
    if not isinstance(ledger, dict) or validate_ledger(ledger):
        out["withheld"]["ledger"] = "invalid_or_missing"
        return out
    pool = {}
    for r in bundle.get("rows") or []:
        if not isinstance(r, dict) or r.get("status") != "ok":
            continue
        ok, why = store_decision(r, ledger, now)
        if not ok:
            _count(out["withheld"], why)
            continue
        shop = str(r.get("shop"))
        if permission(ledger, shop, "price_republish_allowed", now)[0]:
            out["rows"].append({k: r.get(k) for k in PUBLIC_ROW_FIELDS})
            continue
        if permission(ledger, shop, "aggregate_publish_allowed", now)[0]:
            key = (r["product_id"], r["price_type"])
            cur = pool.setdefault(key, {})
            cur[shop] = max(cur.get(shop, 0), r["price"])
        else:
            _count(out["withheld"], "publish_not_allowed")
    kinds_of = {x["source_id"]: set(x["aggregate_kinds"]) for x in ledger["sources"]}
    for (pid, pt), by_shop in sorted(pool.items()):
        if len(by_shop) < MIN_SOURCES_FOR_AGGREGATE:
            _count(out["withheld"], "aggregate_single_source")
            continue
        common = set.intersection(*(kinds_of[s] for s in by_shop))
        if not common:
            _count(out["withheld"], "aggregate_kinds_unspecified")
            continue
        prices = list(by_shop.values())
        item = {"product_id": pid, "price_type": pt, "source_count": len(by_shop)}
        for k in AGGREGATE_KINDS:
            if k in common and k != "count":
                item[k + "_price"] = _aggregate_values(k, prices)
        out["aggregates"].append(item)
    return out


def _inside_git_worktree(path: Path) -> bool:
    p = path if path.exists() else path.parent
    r = subprocess.run(["git", "-C", str(p), "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() == "true"


def write_private(bundle: dict, dest: Path, ledger=None, now: datetime | None = None) -> dict:
    """検証して dest（git の作業ツリーの外）に書く。

    保存の前に、行ごとに取得・内部利用・保存の許可を確認し、許可のない行は価格も URL も書かない。
    台帳が無い・不正なら何も書かない。公開用ファイルは、保存してよい行のうち公開許可があるものだけ。
    """
    errs = validate(bundle)
    if errs:
        raise ValueError("受け渡しバンドルを拒否: " + "; ".join(errs[:5]))
    dest = Path(dest).expanduser().resolve()
    if _inside_git_worktree(dest):
        raise ValueError("書き出し先が git の作業ツリーの中（公開リポジトリに入りうる）。作業ツリーの外を指定する")
    now = now or datetime.now(JST)
    keep, withheld = split_rows(bundle, ledger, now)
    result = {"ledger": None, "public": None, "rows": len(bundle["rows"]), "stored_rows": len(keep),
              "public_rows": 0, "public_aggregates": 0, "withheld": dict(withheld)}
    if not keep:
        return result                       # 保存してよい行が無ければ、ファイルも作らない
    stored = {**{k: v for k, v in bundle.items() if k != "rows"}, "rows": keep}
    view = public_view(stored, ledger, now)
    for k, v in view["withheld"].items():
        result["withheld"][k] = result["withheld"].get(k, 0) + (v if isinstance(v, int) else 0)
    dest.mkdir(parents=True, exist_ok=True)
    stamp = str(bundle.get("collected_at") or "unknown").replace(":", "")
    ledger_path = dest / f"ledger_{stamp}.json"
    ledger_path.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
    pub = {"schema": SCHEMA, "collected_at": bundle.get("collected_at"), "rows": view["rows"],
           "aggregates": view["aggregates"]}
    pub_path = dest / f"public_{stamp}.json"
    pub_path.write_text(json.dumps(pub, ensure_ascii=False, indent=2), encoding="utf-8")
    result.update(ledger=str(ledger_path), public=str(pub_path), public_rows=len(pub["rows"]),
                  public_aggregates=len(pub["aggregates"]))
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("bundle", help="検証するバンドル（JSON）")
    ap.add_argument("--ledger", help="公開許可台帳（JSON）。省略すると公開側は空")
    ap.add_argument("--dest", help="非公開の置き場（git の作業ツリーの外）。省略すると検証だけ")
    a = ap.parse_args(argv)
    bundle = json.loads(Path(a.bundle).read_text(encoding="utf-8"))
    errs = validate(bundle)
    if errs:
        print("拒否:", *errs, sep="\n  ")
        return 1
    ledger = json.loads(Path(a.ledger).read_text(encoding="utf-8")) if a.ledger else None
    keep, withheld = split_rows(bundle, ledger)
    view = public_view({**bundle, "rows": keep}, ledger)
    print(f"OK: {len(bundle['rows'])} 行（保存してよい行 {len(keep)}・公開してよい行 {len(view['rows'])}・"
          f"集計 {len(view['aggregates'])}・保存しない理由 {withheld}）")
    if a.dest:
        print(json.dumps(write_private(bundle, Path(a.dest), ledger), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
