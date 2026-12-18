"""テスト全体の共通設定。"""

import os

import pytest


@pytest.fixture(autouse=True, scope="session")
def _diagnostics_to_tmp(tmp_path_factory):
    """LP の生成を伴うテストで、利益商品の内部診断を一時フォルダに書く（exports/ の実データを上書きしない）。

    module / class 単位の fixture で LP を生成するテストもあるので、セッションの最初に設定する。
    """
    # Phase 19: 今すぐ行動の通知の台帳・候補（exports/notifications/actionable）も一時フォルダに書く
    names = {"OPPORTUNITY_DIAGNOSTICS_DIR": "opportunity_diagnostics",
             "ACTIONABLE_NOTIFICATIONS_DIR": "actionable_notifications",
             # Market Research Foundation: 調査候補・台帳（exports/research）も一時フォルダに書く
             "RESEARCH_DIR": "research", "RESEARCH_PRIVATE_DIR": "research_private"}
    old = {k: os.environ.get(k) for k in names}
    for k, d in names.items():
        os.environ[k] = str(tmp_path_factory.mktemp(d))
    yield
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


class _AllowAllRobots:
    """テスト用の robots.txt 判定（ネットワークに出ない。すべて許可・Crawl-delay なし）。"""

    def is_allowed(self, url):
        return True

    def get_crawl_delay(self, url):
        return None


@pytest.fixture(autouse=True)
def _no_network_polite_fetch(request, monkeypatch):
    """取得の共通の作法（src/collectors/polite.py）が、テスト中に robots.txt を取りに行ったり60秒待ったりしないようにする。

    robots.txt・間隔の判定そのものを確かめるテストは `@pytest.mark.real_polite` を付けて、この差し替えを外す
    （そのテストの中で偽の robots.txt・時計を渡す）。
    """
    if request.node.get_closest_marker("real_polite"):
        yield
        return
    from src.collectors import polite
    # RateLimiter そのものは差し替えない（RateLimiter の60秒を確かめる既存のテストがある）
    monkeypatch.setattr(polite, "robots_checker", lambda: _AllowAllRobots())
    monkeypatch.setattr(polite, "polite_wait", lambda url, source_id="": 0.0)
    yield


def pytest_configure(config):
    config.addinivalue_line("markers", "real_polite: 買取の取得の robots.txt・間隔の判定を差し替えずに確かめるテスト")


import pytest as _pytest  # noqa: E402


@_pytest.fixture(autouse=True)
def _isolated_run_cache(tmp_path, monkeypatch):
    """同一実行の取得キャッシュ（.private/run_cache）を、テストごとの一時フォルダに分ける（実際に取得した本文をテストが拾わない）。"""
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path / "run_cache"))


@_pytest.fixture(autouse=True)
def _isolated_robots_retry_state(tmp_path_factory, monkeypatch):
    """429 の Retry-After の記録（.private/robots_retry_after.json）を、テストごとの一時ファイルに分ける（実際の記録にテストが書かない・読まない）。"""
    from src.collectors import robots_checker as rc
    monkeypatch.setattr(rc, "RETRY_STATE_PATH", tmp_path_factory.mktemp("robots_retry") / "robots_retry_after.json")
