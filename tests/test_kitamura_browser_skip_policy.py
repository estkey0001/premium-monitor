"""キタムラの実ブラウザテストの skip 方針の回帰テスト（ブラウザが無い環境でも動く）。

- Playwright 未導入・ブラウザの実行ファイルが無い・ブラウザ本体を起動できない → skip の理由を返す
- ブラウザを使えると分かったあとの異常（取得処理の例外・取得結果が空）→ 失敗（AssertionError）。skip しない
- ブラウザが使える環境では、意図的に取得処理へ例外を起こすと実際に失敗する
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from tests._kitamura_browser import assert_fetch_ran, browser_skip_reason

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("update_camera_buyback", ROOT / "scripts" / "update_camera_buyback.py")
ucb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ucb)


def test_missing_playwright_package_is_a_skip_reason():
    def no_playwright():
        raise ModuleNotFoundError("No module named 'playwright'")
    assert "Playwright のパッケージが無い" in browser_skip_reason(import_playwright=no_playwright)


def test_missing_browser_executable_is_a_skip_reason_checked_before_launching():
    launched = []
    r = browser_skip_reason(import_playwright=lambda: object(), exe="/nonexistent/chrome", launch=lambda: launched.append(1))
    assert "実行ファイルが存在しない" in r and launched == []                 # 起動を試す前に分かる


def test_browser_that_cannot_be_launched_is_a_skip_reason():
    def boom():
        raise RuntimeError("Executable doesn't exist at /x\nrun playwright install")
    r = browser_skip_reason(import_playwright=lambda: object(), launch=boom)
    assert r and "ブラウザ本体を起動できない" in r and "RuntimeError" in r


def test_usable_browser_has_no_skip_reason():
    assert browser_skip_reason(import_playwright=lambda: object(), launch=lambda: None) is None


@pytest.mark.parametrize("reason", ["playwright_error_Error", "playwright_error_TypeError", "playwright_not_installed"])
def test_exception_after_the_browser_is_known_to_work_is_a_failure_not_a_skip(reason):
    with pytest.raises(AssertionError) as e:                                  # skip（Skipped）ではなく失敗
        assert_fetch_ran({"html": None, "reason": reason})
    assert "例外で止まった" in str(e.value)


def test_empty_fetch_result_is_a_failure_not_a_skip():
    with pytest.raises(AssertionError) as e:
        assert_fetch_ran({"html": None, "reason": ""})
    assert "取得結果が空" in str(e.value)


def test_normal_and_page_not_found_results_pass_the_check():
    assert_fetch_ran({"html": "<html>x</html>", "reason": ""})
    assert_fetch_ran({"html": None, "reason": "page_not_found"})              # HTTP 404 は html 無し・理由あり。正常な結果


def test_with_a_real_browser_an_injected_exception_in_the_fetch_fails(monkeypatch, tmp_path):
    """ブラウザが使える環境で、起動後の処理に例外を起こすと、取得処理が playwright_error_<例外名> にして、検査が失敗する
    （以前の startswith("playwright_") の skip は、これを skip にして隠していた）。"""
    exe = os.environ.get("PM_CHROMIUM_EXECUTABLE")
    skip = browser_skip_reason(exe=exe)
    if skip:
        pytest.skip(skip)                                                       # 事前確認で使えないと分かったときだけ
    import playwright.sync_api as sync_api
    from src.collectors import polite
    monkeypatch.setattr(polite, "polite_wait", lambda *a, **k: 0.0)
    monkeypatch.setattr(polite, "robots_allowed", lambda u: True)
    if exe:
        real = sync_api.sync_playwright

        class _Wrap:
            def __init__(self):
                self._cm = real()

            def __enter__(self):
                p = self._cm.__enter__()
                orig = p.chromium.launch
                p.chromium.launch = lambda **kw: orig(executable_path=exe, **kw)
                return p

            def __exit__(self, *a):
                return self._cm.__exit__(*a)

        monkeypatch.setattr(sync_api, "sync_playwright", _Wrap)
    monkeypatch.setattr(polite, "HONEST_UA", object())                         # ブラウザ起動後の new_context が TypeError になる
    out = ucb._fetch_with_playwright("http://127.0.0.1:9/ec/sell/item-list?query=x", "src_kitamura", "x", tmp_path)
    assert out["reason"].startswith("playwright_error_")                        # 起動後の例外は、この名前に変わる
    with pytest.raises(AssertionError):
        assert_fetch_ran(out)
