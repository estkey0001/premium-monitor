"""キタムラの待機条件と DOM 読み取りの JavaScript を、実際のブラウザ（Playwright/Chromium）で実行して確かめる。

ほかのテスト（test_kitamura_reference_entrypoint.py）は Playwright の応答を差し替えるので、ここで初めて
`_fetch_with_playwright` の本物の処理（待機条件 `result_wait`・`_KITAMURA_PROBE_JS`・HTTP 404 の扱い）を通す。

- 開くのは、ローカルの HTTP サーバー（127.0.0.1）が返す保存済みの HTML（tests/fixtures/kitamura_html/）だけ。実サイトには接続しない
- 保存済みの HTML は、描画前は空のシェルで、スクリプトが少し遅れて DOM を作る（SPA の描画を模す）。待機条件が効かないと
  読み取りの時点で何も無く、「unknown」になって失敗する
- DOM の構造（.product-info / .product-name / .product-category / .product-price）と文言は、2026-12-14 に実際に読んだ表示のもの
- skip は事前確認（tests/_kitamura_browser.py）で、Playwright のパッケージ・ブラウザの実行ファイル・ブラウザ本体の起動が
  使えないと分かったときだけ。使えると分かったあとの例外・取得結果が空・DOM 解析の失敗は skip せず失敗にする
  （PM_CHROMIUM_EXECUTABLE でブラウザの実行ファイルを指定できる）
"""
from __future__ import annotations

import http.server
import importlib.util
import os
import threading
import urllib.parse
from pathlib import Path

import pytest

from tests._kitamura_browser import assert_fetch_ran, browser_skip_reason

_SKIP = browser_skip_reason(exe=os.environ.get("PM_CHROMIUM_EXECUTABLE"))     # 事前確認（ここで使えないと分かったときだけ skip）
if _SKIP:
    pytest.skip(_SKIP, allow_module_level=True)
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "tests" / "fixtures" / "kitamura_html"
_spec = importlib.util.spec_from_file_location("update_camera_buyback", ROOT / "scripts" / "update_camera_buyback.py")
ucb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ucb)

PAGES = {"gr3x": "results_gr3x.html", "x100vi": "results_x100vi.html", "none": "no_results.html",
         "missing": "page_not_found.html", "unreadable": "results_gr3x_price_unreadable.html", "blank": "blank.html"}


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):  # 標準エラーに出さない
        pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/robots.txt":
            self.send_response(404); self.end_headers(); return
        q = urllib.parse.parse_qs(u.query).get("query", [""])[0]
        if q == "http404":                                   # HTTP 404 を返すページ
            body, code = "<html><body>Not Found</body></html>".encode(), 404
        else:
            body, code = (HTML / PAGES[q]).read_bytes(), 200
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture()
def fetch(monkeypatch, tmp_path, server):
    """本物の _fetch_with_playwright。間隔の待機だけ省く（ローカルのサーバーなので）。ブラウザは Chromium 系を使う。"""
    from src.collectors import polite
    monkeypatch.setattr(polite, "polite_wait", lambda *a, **k: 0.0)
    exe = os.environ.get("PM_CHROMIUM_EXECUTABLE")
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

    def _go(query):
        url = _go.base + "/ec/sell/item-list?query=" + query
        out = ucb._fetch_with_playwright(url, "src_kitamura", query, tmp_path, shot_dir=tmp_path)
        assert_fetch_ran(out)      # ブラウザは使えると確認済み。例外・空の結果を skip で隠さない
        return out

    _go.base = server
    return _go


def test_results_list_is_waited_for_and_read_from_the_rendered_dom(fetch):
    """結果一覧: 描画が遅れても待機条件（.product-info）で待ち、DOM から行を読む。GR IIIx は通常版の 108,990円だけが参考値になる。"""
    out = fetch("gr3x")
    assert out["reason"] == "" and out["selector_waited"] is True
    kit = out["kitamura"]
    assert kit["state"] == "results" and len(kit["items"]) >= 2
    assert all(set(i) == {"name", "category", "price_text"} for i in kit["items"])
    cls = ucb._kitamura_classify(kit["items"], "gr3x")
    assert cls["kind"] == "reference" and cls["amount"] == 108990
    names = [i["name"] for i in kit["items"]]
    assert any("Urban" in n for n in names) and any("HDF" in n for n in names)        # 別の版は一覧にあるが、採用されない
    assert all("Urban" not in m["name"] and "HDF" not in m["name"] for m in cls["matched"])


def test_x100vi_results_have_conflicting_amounts_and_are_not_adopted(fetch):
    out = fetch("x100vi")
    cls = ucb._kitamura_classify(out["kitamura"]["items"], "x100vi")
    assert out["kitamura"]["state"] == "results" and cls["kind"] == "ambiguous"
    assert cls["amounts"] == [197000, 203790, 215000]                                  # 最高値の 215,000円を機械的に採らない


def test_zero_results_is_detected_by_the_explicit_message(fetch):
    """検索結果0件: 「条件に該当する商品は見つかりませんでした」で待機が終わり、no_results になる（価格の解析失敗にならない）。"""
    out = fetch("none")
    assert out["reason"] == "" and out["selector_waited"] is True
    assert out["kitamura"]["state"] == "no_results" and out["kitamura"]["items"] == []
    assert ucb._kitamura_state_reason(out["kitamura"]) == "product_not_listed"


def test_page_not_found_message_is_one_page_not_found_not_a_price_failure(fetch):
    """ページ不存在の表示（HTTP は 200 の SPA）: 待機が終わり、この検索1件の page_not_found（ルート全体の不存在とはしない）。"""
    out = fetch("missing")
    assert out["selector_waited"] is True and out["kitamura"]["state"] == "page_not_found"
    assert out["reason"] == "page_not_found"
    assert ucb._kitamura_state_reason(out["kitamura"]) == "page_not_found"


def test_http_404_is_one_page_not_found(fetch):
    out = fetch("http404")
    assert out["http_status"] == 404 and out["reason"] == "page_not_found"


def test_target_row_with_unreadable_price_is_read_as_a_row_and_classified_price_unreadable(fetch):
    out = fetch("unreadable")
    cls = ucb._kitamura_classify(out["kitamura"]["items"], "gr3x")
    assert out["kitamura"]["state"] == "results" and cls["kind"] == "target_unreadable"


def test_blank_page_without_results_or_message_stays_unknown(fetch):
    """結果も明示的な表示も出ない画面は unknown（価格の読み取りの失敗）。待機は時間切れになる。"""
    out = fetch("blank")
    assert out["selector_waited"] is False and out["kitamura"]["state"] == "unknown"
    assert ucb._kitamura_state_reason(out["kitamura"]) == "price_not_found"
