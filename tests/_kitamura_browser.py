"""キタムラの実ブラウザテストの skip 方針（test_kitamura_playwright_saved_html.py と、その方針を確かめる
test_kitamura_browser_skip_policy.py が使う）。

skip してよいのは、テストを始める前の事前確認で「ブラウザを使えない」と分かった場合だけ:
- Playwright のパッケージが無い
- 指定されたブラウザの実行ファイル（PM_CHROMIUM_EXECUTABLE）が存在しない
- ブラウザ本体を起動できない（Playwright はあるが、ブラウザ本体が入っていない）
ブラウザを起動できると分かったあとの失敗（取得処理の例外・DOM 解析の失敗・想定外の結果）は、skip せずテストの失敗にする。
"""
from __future__ import annotations

import importlib
import os
from typing import Callable, Optional


def browser_skip_reason(import_playwright: Optional[Callable] = None, exe: Optional[str] = None,
                        launch: Optional[Callable] = None) -> Optional[str]:
    """事前確認。ブラウザを使えない理由（skip の文言）を返す。使えるなら None。
    import_playwright / launch は差し替え用（既定は本物）。"""
    try:
        sync_api = (import_playwright or (lambda: importlib.import_module("playwright.sync_api")))()
    except ImportError as e:
        return f"Playwright のパッケージが無い: {e}"
    if exe and not os.path.isfile(exe):
        return f"指定されたブラウザの実行ファイルが存在しない: {exe}"
    try:
        if launch is not None:
            launch()
        else:
            with sync_api.sync_playwright() as p:
                kw = {"executable_path": exe} if exe else {}
                b = p.chromium.launch(headless=True, args=["--no-sandbox"], **kw)
                b.close()
    except Exception as e:  # noqa: BLE001  — 事前確認の中の失敗だけ。ブラウザ本体を起動できないことを示す
        return f"ブラウザ本体を起動できない（{type(e).__name__}）: {str(e).splitlines()[0][:120] if str(e) else ''}"
    return None


def assert_fetch_ran(out: dict) -> None:
    """取得処理が最後まで動いたことの確認。ブラウザを使えると分かったあとなので、ここでの異常は skip せず失敗にする。"""
    reason = str(out.get("reason", ""))
    assert not reason.startswith("playwright_"), f"取得処理が例外で止まった（実装の不具合の可能性）: {reason}"
    assert out.get("html") or reason, f"取得結果が空（html も理由も無い）: {out}"
