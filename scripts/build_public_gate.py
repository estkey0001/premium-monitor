#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公開用の出力を、現在の公開許可台帳で項目単位に判定して作る（内部の正本は書き換えない。本番ワークフローには接続していない）。

  python scripts/build_public_gate.py --out public_out            # 公開してよい形のコピーを public_out/ に作る（元のファイルは変えない）
  python scripts/build_public_gate.py --check                      # 元のファイルに公開できないものがあれば終了コード 1（何も書かない）
  python scripts/build_public_gate.py --report-md 報告.md           # 影響の一覧（ファイルごとの kept/redacted/excluded）を書く（価格を含まない）

出力先は git 管理外（public_out/）にする。公開の直前に 1 回呼び、出力先の中身だけを公開する運用を想定している
（ワークフローへの接続は人の承認後。公式サイトでも台帳の承認が無ければ公開許可とみなさない）。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    from src.market import public_gate as g
    from src.market import publication_guard as pg
    from src.tcg.models import now_jst
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="public_out")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--report-json")
    ap.add_argument("--report-md")
    ap.add_argument("--dirs", default="docs,exports,data")
    a = ap.parse_args(argv)
    now = now_jst()
    al, dom = g.load_aliases(ROOT)
    pol = g.Policy(pg.load_ledger(), now, al, dom)
    out = Path(tempfile.mkdtemp()) if a.check else (ROOT / a.out)
    if not a.check:
        if ROOT in out.resolve().parents and out.resolve().relative_to(ROOT).parts[0] in ("docs", "exports", "data", "src", "scripts", "config", "tests"):
            print("出力先が公開対象・ソースの中です。別のディレクトリを指定してください", file=sys.stderr)
            return 2
        shutil.rmtree(out, ignore_errors=True)
    rep = g.build_public(ROOT, out, pol, dirs=tuple(a.dirs.split(",")))
    if a.check:
        shutil.rmtree(out, ignore_errors=True)
    t = rep["totals"]
    print(f"[public_gate] コピー {t['copied']} / 加工 {t['redacted']} / 出力に含めない {t['excluded']}（取得元の許可 {len(pol.publishable_labels())} 件）")
    if a.report_json:
        Path(a.report_json).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.report_md:
        by = Counter()
        for f in rep["files"]:
            parts = Path(f["path"]).parts
            by[(parts[0] + "/" + (parts[1] if len(parts) > 2 else ""), f["action"])] += 1
        lines = ["# 公開の関門: ファイルごとの影響", "", f"- 生成: {now.strftime('%Y-%m-%d %H:%M')}（台帳で価格・在庫の公開が承認された取得元: {len(pol.publishable_labels())} 件）", "",
                 "| 場所 | 変更なし | 加工（行・要素を外す） | 出力に含めない |", "|---|---:|---:|---:|"]
        for loc in sorted({k[0] for k in by}):
            lines.append(f"| {loc} | {by[(loc, 'copied')]} | {by[(loc, 'redacted')]} | {by[(loc, 'excluded')]} |")
        lines += ["", "## 出力に含めないファイル（先頭 40 件。理由つき）", ""]
        lines += [f"- `{f['path']}` — {f['detail']}" for f in [f for f in rep["files"] if f["action"] == "excluded"][:40]]
        Path(a.report_md).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if a.check and (t["redacted"] or t["excluded"]) else 0


if __name__ == "__main__":
    sys.exit(main())
