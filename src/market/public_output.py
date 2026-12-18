# -*- coding: utf-8 -*-
"""公開用の出力先の安全な管理（誤削除の防止）。

方針:
- 出力先は「リポジトリ直下の public_out/ の子」だけ。それ以外（リポジトリのルート・親・ホーム・リポジトリ外・.git・.private・DB・ソース・入力元）は拒否する。
- シンボリックリンクは出力先・その親（public_out まで）・レポートの出力先のどこにあっても拒否する。
- 既存の出力先を置き換えてよいのは、このツールが作ったことを示す印（MARKER）の入ったディレクトリだけ。印の無い既存ディレクトリ・ファイルは拒否する（空でも拒否しない: 空のディレクトリは使える）。
- まず public_out/.tmp-* に作り、検査に通ってから名前を付け替える（失敗したら一時ディレクトリだけを片付け、既存の出力先は残す）。
- 削除は shutil.rmtree(ignore_errors=True) を使わない。失敗は例外として表に出す。削除は印を確認したこのツールの専用ディレクトリに限る。
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
from pathlib import Path

MARKER = ".public_gate_output"
BASE_NAME = "public_out"
ALLOWED_INPUT_DIRS = ("docs", "exports", "data")
PROTECTED_NAMES = (".git", ".private", ".github", "src", "scripts", "config", "tests", "internal", "ops")


class UnsafeOutput(Exception):
    """出力先・レポート先・入力元の指定が安全でない。"""


def _has_symlink(p: Path, stop: Path) -> bool:
    """p から stop（含まない）までの経路に、シンボリックリンクがあるか。"""
    cur = p
    while True:
        if cur.is_symlink():
            return True
        if cur == stop or cur.parent == cur:
            return False
        cur = cur.parent


def base_dir(root: Path) -> Path:
    root = root.resolve()
    b = root / BASE_NAME
    if b.is_symlink():
        raise UnsafeOutput(f"{BASE_NAME} がシンボリックリンクです")
    return b


def validate_dirs(root: Path, dirs) -> tuple:
    out = []
    for d in dirs:
        d = str(d).strip()
        if d not in ALLOWED_INPUT_DIRS:
            raise UnsafeOutput(f"入力元として許可されていないディレクトリ: {d}（許可: {', '.join(ALLOWED_INPUT_DIRS)}）")
        p = Path(root) / d
        if p.is_symlink():
            raise UnsafeOutput(f"入力元がシンボリックリンクです: {d}")
        out.append(d)
    if not out:
        raise UnsafeOutput("入力元が空です")
    return tuple(out)


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return child != parent
    except ValueError:
        return False


def validate_output(root: Path, out, dirs=ALLOWED_INPUT_DIRS) -> Path:
    """出力先を検証して、絶対パスで返す。安全でなければ UnsafeOutput。ディレクトリは作らない・消さない。"""
    root = Path(root).resolve()
    base = base_dir(root)
    raw = Path(out)
    cand = raw if raw.is_absolute() else Path(os.path.abspath(root / raw))
    if ".." in raw.parts:
        raise UnsafeOutput("出力先に .. を含められません")
    cand = Path(os.path.abspath(cand))                    # シンボリックリンクはここでは解決しない（下で検出する）
    if not _inside(cand, base):
        raise UnsafeOutput(f"出力先は {BASE_NAME}/ の子ディレクトリだけです（指定: {cand.name}）")
    rel = cand.relative_to(base)
    if rel.parts[0] in PROTECTED_NAMES or rel.parts[0].startswith(".tmp-") or rel.parts[0].startswith(".old-"):
        raise UnsafeOutput("予約された名前です")
    if _has_symlink(cand, base.parent):
        raise UnsafeOutput("出力先の経路にシンボリックリンクがあります")
    home = Path(os.path.expanduser("~")).resolve()
    real = cand.resolve()
    if real in (root, home) or real in root.parents or real in home.parents or not _inside(real, base.resolve()):
        raise UnsafeOutput("出力先がリポジトリのルート・親・ホームに重なります")
    for d in validate_dirs(root, dirs):
        src = (root / d).resolve()
        if real == src or _inside(real, src) or _inside(src, real):
            raise UnsafeOutput(f"出力先が入力元（{d}）と重なります")
    if cand.exists():
        if not cand.is_dir():
            raise UnsafeOutput("出力先が既存のファイルです")
        if any(cand.iterdir()) and not (cand / MARKER).is_file():
            raise UnsafeOutput("既存のディレクトリは、このツールが作ったもの（印）ではないため置き換えません")
    return cand


def validate_report(root: Path, path) -> Path:
    """レポートの出力先: public_out/ の中の新しい（または前回のレポートの）ファイルだけ。"""
    root = Path(root).resolve()
    base = base_dir(root)
    raw = Path(path)
    if ".." in raw.parts:
        raise UnsafeOutput("レポートの出力先に .. を含められません")
    cand = Path(os.path.abspath(raw if raw.is_absolute() else root / raw))
    if not _inside(cand, base) or _has_symlink(cand, base.parent):
        raise UnsafeOutput(f"レポートの出力先は {BASE_NAME}/ の中だけです（シンボリックリンク不可）")
    if cand.suffix not in (".json", ".md"):
        raise UnsafeOutput("レポートの拡張子は .json か .md だけです")
    if cand.exists() and not cand.is_file():
        raise UnsafeOutput("レポートの出力先が既存のディレクトリです")
    return cand


def _remove_verified(p: Path) -> None:
    """印のある専用ディレクトリだけを消す。失敗は例外のまま出す（黙殺しない）。"""
    if p.is_symlink() or not p.is_dir() or not (p / MARKER).is_file():
        raise UnsafeOutput(f"専用ディレクトリではないため消しません: {p.name}")
    shutil.rmtree(p)


def new_staging(root: Path) -> Path:
    base = base_dir(root)
    base.mkdir(exist_ok=True)
    st = base / f".tmp-{secrets.token_hex(6)}"
    st.mkdir()
    (st / MARKER).write_text(json.dumps({"tool": "build_public_gate", "kind": "staging"}), encoding="utf-8")
    return st


def discard_staging(st: Path) -> None:
    if st.exists():
        _remove_verified(st)


def promote(root: Path, staging: Path, target: Path, dirs=ALLOWED_INPUT_DIRS) -> None:
    """検査済みの staging を target へ反映する。target は validate_output を再度通す（検査から反映までに変わっていないか）。"""
    target = validate_output(root, target, dirs)
    if not (staging / MARKER).is_file():
        raise UnsafeOutput("staging が専用ディレクトリではありません")
    (staging / MARKER).write_text(json.dumps({"tool": "build_public_gate", "kind": "output"}), encoding="utf-8")
    old = None
    if target.exists():
        old = target.parent / f".old-{secrets.token_hex(6)}"
        if not any(target.iterdir()):                       # 空のディレクトリ（印なし）は印を付けずに捨てる
            target.rmdir()
            old = None
        else:
            os.rename(target, old)
    os.rename(staging, target)
    if old is not None:
        _remove_verified(old)
