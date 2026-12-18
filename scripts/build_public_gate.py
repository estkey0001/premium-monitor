#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公開用の出力を、現在の公開許可台帳で項目単位に判定して作る（内部の正本は書き換えない。本番ワークフローには接続していない）。

  python scripts/build_public_gate.py                              # 公開してよい形のコピーを public_out/latest に作る（元のファイルは変えない）
  python scripts/build_public_gate.py --check                      # 元のファイルに公開できないものがあれば終了コード 1（何も書かない）
  python scripts/build_public_gate.py --report-md 報告.md           # 影響の一覧（ファイルごとの kept/redacted/excluded）を書く（価格を含まない）

出力先は public_out/ の子だけ（それ以外は拒否。git 管理外）。置き換えてよいのは、このツールが作った印のあるディレクトリだけ。公開の直前に 1 回呼び、出力先の中身だけを公開する運用を想定している
（ワークフローへの接続は人の承認後。公式サイトでも台帳の承認が無ければ公開許可とみなさない）。
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv=None, root: Path = ROOT) -> int:
    from src.market import public_gate as g
    from src.market import public_output as po
    from src.market import publication_guard as pg
    from src.tcg.models import now_jst
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=f"{po.BASE_NAME}/latest", help=f"出力先。{po.BASE_NAME}/ の子ディレクトリだけ（それ以外は拒否）")
    ap.add_argument("--check", action="store_true", help="何も書かずに、公開できないものがあるかだけ確認する")
    ap.add_argument("--report-json")
    ap.add_argument("--report-md")
    ap.add_argument("--dirs", default=",".join(po.ALLOWED_INPUT_DIRS))
    a = ap.parse_args(argv)
    now = now_jst()
    try:
        dirs = po.validate_dirs(root, a.dirs.split(","))
        target = po.validate_output(root, a.out, dirs)
        rj = po.validate_report(root, a.report_json) if a.report_json else None
        rm = po.validate_report(root, a.report_md) if a.report_md else None
    except po.UnsafeOutput as e:
        print(f"[public_gate] 拒否: {e}", file=sys.stderr)
        return 2
    al, dom = g.load_aliases(root)
    pol = g.Policy(pg.load_ledger(), now, al, dom)
    if a.check:
        with tempfile.TemporaryDirectory(prefix="public_gate_check_") as tmp:      # 自分で作った一時ディレクトリ（出力先ではない）
            rep = g.build_public(root, Path(tmp), pol, dirs=dirs)
    else:
        st = po.new_staging(root)
        try:
            rep = g.build_public(root, st, pol, dirs=dirs)
            bad = g.verify_output(st, root, pol)
            if bad:
                for path, why in bad[:20]:
                    print(f"[public_gate] 検査で残った: {path} — {why}", file=sys.stderr)
                raise po.UnsafeOutput(f"出力の検査に失敗（禁止の値が {len(bad)} 件残る）: 反映しません")
            po.promote(root, st, target, dirs)
        except BaseException:
            po.discard_staging(st) if st.exists() else None
            raise
    t = rep["totals"]
    print(f"[public_gate] コピー {t['copied']} / 加工 {t['redacted']} / 出力に含めない {t['excluded']}（取得元の許可 {len(pol.publishable_labels())} 件）")
    if rj:
        rj.parent.mkdir(parents=True, exist_ok=True)
        rj.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    if rm:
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
        rm.parent.mkdir(parents=True, exist_ok=True)
        rm.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if a.check and (t["redacted"] or t["excluded"]) else 0


if __name__ == "__main__":
    sys.exit(main())
