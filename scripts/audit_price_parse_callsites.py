#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Normalizer.parse_price の呼び出し箇所を洗い出し、入力の種類ごとに誤読リスクを付ける（読み取り専用）。

入力の種類:
  container_text  要素・コンテナ全体の get_text() / 変数の文。送料・ポイント・複数価格・商品名の数字が混ざりうる → 高
  regex_group     正規表現の括弧で切り出した値。数字だけのことが多い → 低（厳格版は通貨記号を要求するので置換すると取りこぼす）
  json_field      JSON-LD・meta の値 str(...)。数字だけ → 低（同上）
  other           上のどれでもない → 中
使い方: python scripts/audit_price_parse_callsites.py [--md OUT.md]
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RISK = {"container_text": "高", "other": "中", "regex_group": "低", "json_field": "低"}


def _kind(arg: ast.AST) -> str:
    src = ast.unparse(arg)
    if ".get_text(" in src:
        return "container_text"
    if ".group(" in src:
        return "regex_group"
    if src.startswith("str(") or "meta" in src or ".get(" in src:
        return "json_field"
    return "container_text" if src in ("text", "price_context", "price_text", "txt") else "other"


def scan() -> list:
    out = []
    for base in ("src", "scripts"):
        for p in sorted((ROOT / base).rglob("*.py")):
            if p.name == "audit_price_parse_callsites.py":
                continue
            try:
                tree = ast.parse(p.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "parse_price" \
                        and n.args and "Normalizer" in ast.unparse(n.func):
                    k = _kind(n.args[0])
                    out.append({"file": str(p.relative_to(ROOT)), "line": n.lineno, "input": ast.unparse(n.args[0])[:60],
                                "kind": k, "risk": RISK[k]})
    return sorted(out, key=lambda r: ("高中低".index(r["risk"]), r["file"], r["line"]))


def to_md(rows) -> str:
    lines = ["# parse_price の呼び出し箇所（誤読リスク順）", "", f"合計 {len(rows)} か所（deploy_check の検査用を除く）", "",
             "| リスク | 場所 | 入力 | 種類 |", "|---|---|---|---|"]
    lines += [f"| {r['risk']} | {r['file']}:{r['line']} | `{r['input']}` | {r['kind']} |" for r in rows]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--md")
    a = ap.parse_args(argv)
    rows = [r for r in scan() if r["file"] != "scripts/deploy_check.py"]
    if a.md:
        Path(a.md).write_text(to_md(rows), encoding="utf-8")
    else:
        sys.stdout.write(to_md(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
