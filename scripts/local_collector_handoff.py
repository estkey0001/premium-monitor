#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mac mini 収集環境の試作: 収集結果の「受け渡しバンドル」の検証と、非公開の置き場への書き出し。

launchd への登録・常駐化・runner の登録・外部サービスへの接続は行わない（ローカルで検証するだけ）。
設計の根拠は internal/audits/2026-12-15_価格取得基盤/ と ops/mac_mini_collector/README.md。

守ること（公開リポジトリに入れてはいけないものを、書き出す前に止める）:
  - 生HTML・Cookie・認証情報・トークン・絶対パスを含むバンドルは受け付けない
  - 書き出し先が git の作業ツリー（公開リポジトリ）の中なら拒否する
  - 公開許可（public_ok）が無い店の行は、公開用の集計に入れない（非公開の台帳にだけ残す）
  - 観測時刻（observed_at）は収集の成功した時刻だけ。失敗の時刻を観測時刻にしない・書き換えない

バンドル形式: {"schema": "collector_handoff/1", "collected_at": ISO, "collector": 名前, "rows": [行...]}
行: {"product_id","shop","price_type","price","observed_at","source_url","status","public_ok"}
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

SCHEMA = "collector_handoff/1"
REQUIRED = ("product_id", "shop", "price_type", "price", "observed_at", "source_url", "status")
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
        miss = [k for k in REQUIRED if k not in r]
        if miss:
            errs.append(f"{w}: 必須項目なし {miss}")
            continue
        if r["price_type"] not in PRICE_TYPES:
            errs.append(f"{w}: price_type が不正 {r['price_type']}")
        if r["status"] not in STATUSES:
            errs.append(f"{w}: status が不正 {r['status']}")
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


def public_rows(bundle: dict) -> list[dict]:
    """公開用の集計に入れてよい行（成功・公開許可あり）。許可が無い店は非公開のまま。"""
    return [r for r in bundle["rows"] if r.get("status") == "ok" and r.get("public_ok") is True]


def _inside_git_worktree(path: Path) -> bool:
    p = path if path.exists() else path.parent
    r = subprocess.run(["git", "-C", str(p), "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() == "true"


def write_private(bundle: dict, dest: Path) -> dict:
    """検証して dest（git の作業ツリーの外）に書く。台帳（全行）と公開用（許可のある行だけ）を分ける。"""
    errs = validate(bundle)
    if errs:
        raise ValueError("受け渡しバンドルを拒否: " + "; ".join(errs[:5]))
    dest = Path(dest).expanduser().resolve()
    if _inside_git_worktree(dest):
        raise ValueError("書き出し先が git の作業ツリーの中（公開リポジトリに入りうる）。作業ツリーの外を指定する")
    dest.mkdir(parents=True, exist_ok=True)
    stamp = str(bundle.get("collected_at") or "unknown").replace(":", "")
    ledger = dest / f"ledger_{stamp}.json"
    ledger.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    pub = {"schema": SCHEMA, "collected_at": bundle.get("collected_at"), "rows": public_rows(bundle)}
    pub_path = dest / f"public_{stamp}.json"
    pub_path.write_text(json.dumps(pub, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ledger": str(ledger), "public": str(pub_path), "rows": len(bundle["rows"]), "public_rows": len(pub["rows"])}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("bundle", help="検証するバンドル（JSON）")
    ap.add_argument("--dest", help="非公開の置き場（git の作業ツリーの外）。省略すると検証だけ")
    a = ap.parse_args(argv)
    bundle = json.loads(Path(a.bundle).read_text(encoding="utf-8"))
    errs = validate(bundle)
    if errs:
        print("拒否:", *errs, sep="\n  ")
        return 1
    print(f"OK: {len(bundle['rows'])} 行（公開してよい行 {len(public_rows(bundle))}）")
    if a.dest:
        print(json.dumps(write_private(bundle, Path(a.dest)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
