"""robots.txt 判定の並行比較（Protego 導入検証）のテスト。ネットワークには一切アクセスしない（requests はモック）。

- Protego が入っていてもいなくても通る。入っていないときは skip ではなく「未実施」の結果を返すことを検査する。
- 本番の取得（robots_checker / polite）の方針（取得結果の扱い）は、ここで現状のまま固定する。
- 合成フィクスチャ: tests/fixtures/robots/（実サイトの robots.txt の転載ではない）。
"""

import json
from pathlib import Path

import pytest
import requests

from src.collectors import polite, robots_compare as rc
from src.collectors.robots_checker import RobotsChecker

FIX = Path(__file__).parent / "fixtures" / "robots"
CASES = rc.load_cases(FIX)
PINNED_PROTEGO_VERSION = "0.7.0"  # cases.json の protego の値を測った版


def test_fixture_cases_cover_required_categories():
    assert len(CASES) >= 100
    ids = {c["id"] for c in CASES}
    assert len(ids) == len(CASES)  # id の重複なし
    need = ["basic", "conflict", "wildcard", "endanchor", "encoding", "japanese", "query", "empty_disallow",
            "multigroup", "host_a", "host_b", "crawl_delay", "broken"]
    for n in need:
        assert any(i.startswith(n) for i in ids), n
    assert sum(1 for i in ids if i.startswith("basic_")) == 15  # 前回の 15 ケース
    # 実サイトの転載ではない（合成のドメインだけ）
    for f in FIX.glob("*.txt"):
        body = f.read_text(encoding="utf-8")
        assert "example" in body or "Sitemap" not in body
    for c in CASES:
        assert ".example" in c["url"]


def test_without_protego_comparison_is_reported_as_not_run(monkeypatch):
    """Protego が import できないときは「未実施」を返す（skip にしない・例外にしない）。"""
    monkeypatch.setattr(rc, "Protego", None)
    assert rc.protego_available() is False and rc.protego_version() == ""
    rep = rc.compare_cases(CASES)
    assert rep["status"] == "not_run" and rep["protego_available"] is False
    assert rep["total"] == len(CASES) and rep["counts"][rc.NOT_RUN] == rep["total"]
    assert rep["diffs"] == [] and rep["looser"] == [] and rep["safer"] == []
    assert all(r["protego"] is None and r["kind"] == rc.NOT_RUN for r in rep["results"])
    # 既存の判定は Protego の有無と無関係に返る
    assert all(isinstance(r["legacy"], bool) for r in rep["results"])
    d = rc.compare_crawl_delay("User-agent: *\nCrawl-delay: 5\n", "x")
    assert d["kind"] == rc.NOT_RUN and d["legacy"] == 5.0 and d["protego"] is None


def test_runs_in_both_environments():
    """この環境が Protego あり・なしのどちらでも、結果は未実施か完了のどちらかとして返る。"""
    rep = rc.compare_cases(CASES)
    if rc.protego_available():
        assert rep["status"] == "completed" and rep["counts"][rc.NOT_RUN] == 0
        assert rep["protego_version"]
    else:
        assert rep["status"] == "not_run" and rep["counts"][rc.NOT_RUN] == rep["total"]
    assert sum(rep["counts"].values()) == rep["total"]


def test_classification_rules_pure():
    assert rc.classify(True, True) == rc.SAME and rc.classify(False, False) == rc.SAME
    assert rc.classify(False, True) == rc.LOOSER  # 既存=禁止・Protego=許可（広げない）
    assert rc.classify(True, False) == rc.SAFER   # 既存=許可・Protego=禁止（安全側）
    assert rc.classify(True, None) == rc.NOT_RUN


def test_legacy_matches_robots_checker_on_all_cases(monkeypatch):
    """比較側の「既存の判定」が本番の RobotsChecker とずれていない（呼び方の同一性）。"""
    class Resp:
        status_code = 200

        def __init__(self, text):
            self.text = text

    for c in CASES:
        monkeypatch.setattr(requests, "get", lambda *a, _b=c["body"], **k: Resp(_b))
        chk = RobotsChecker(user_agent=c["user_agent"])
        assert chk.is_allowed(c["url"]) == rc.legacy_can_fetch(c["body"], c["user_agent"], c["url"]), c["id"]


def test_legacy_results_are_pinned():
    """既存の判定の現状を固定する。標準ライブラリが将来直して RFC 9309 の答えになるのは許す（固定値 or RFC のどちらか）。"""
    for c in CASES:
        got = rc.legacy_can_fetch(c["body"], c["user_agent"], c["url"])
        ok = {c["legacy"]}
        if c.get("rfc") is not None:
            ok.add(c["rfc"])
        assert got in ok, (c["id"], got)


def test_protego_results_pinned_when_installed():
    if not rc.protego_available():
        rep = rc.compare_cases(CASES)
        assert rep["status"] == "not_run"  # 未実施として返ることは上のテストで検査済み。ここでは結果の型だけ
        return
    exact = rc.protego_version() == PINNED_PROTEGO_VERSION
    for c in CASES:
        got = rc.protego_can_fetch(c["body"], c["user_agent"], c["url"])
        ok = {c["protego"]} if exact else {c["protego"], c.get("rfc")}
        assert got in ok, (c["id"], got, rc.protego_version())


def test_loosening_differences_are_reported_not_applied():
    """既存=禁止・Protego=許可は報告に出るだけ。比較は本番の判定を変えない（RobotsChecker は既存のまま）。"""
    c = next(c for c in CASES if c["id"].startswith("basic_001"))  # 既存は誤って禁止、RFC は許可
    assert rc.legacy_can_fetch(c["body"], c["user_agent"], c["url"]) in (False, True)
    # 本番の判定は比較モジュールの有無・Protego の有無に影響されない
    import src.collectors.robots_checker as rcmod
    assert not hasattr(rcmod, "Protego") and "protego" not in open(rcmod.__file__, encoding="utf-8").read().lower()
    assert "protego" not in open(polite.__file__, encoding="utf-8").read().lower()
    rep = rc.compare_cases(CASES)
    if rep["protego_available"]:
        assert rep["counts"][rc.LOOSER] == len(rep["looser"]) and rep["counts"][rc.SAFER] == len(rep["safer"])
        assert {r["id"] for r in rep["looser"]} >= {c["id"]}  # 本番側は変えず、差分として出る


def test_known_differences_by_category():
    """Protego 0.7.0 の差分の内訳を固定する（Protego ありのときだけ）。"""
    rep = rc.compare_cases(CASES)
    if not rep["protego_available"] or rep["protego_version"] != PINNED_PROTEGO_VERSION:
        assert rep["status"] in ("not_run", "completed")
        return
    assert (rep["total"], rep["counts"][rc.SAME], rep["counts"][rc.LOOSER], rep["counts"][rc.SAFER]) == (118, 91, 10, 17)
    # 既存より緩い（Protego が許可）10 件はすべて RFC 9309 の答えと一致する（robots.txt 自体の許可 1 件を除き、全件 Allow の最長一致）
    for r in rep["looser"]:
        assert r.get("rfc") in (True, None), r["id"]
    # 既存が許可し Protego が禁止（安全側）のうち、* と $ を無視している既存の穴が大半
    safer_ids = {r["id"].split("_")[0] for r in rep["safer"]}
    assert {"wildcard", "endanchor", "query"} <= safer_ids


def test_both_libraries_miss_bom_and_substring_agent_documented():
    """両方に共通の既知の弱点を記録する: 先頭の BOM で最初の行が壊れる・User-agent の部分一致（安全側）。"""
    bom = next(c for c in CASES if c["id"] == "inline_bom")
    assert rc.legacy_can_fetch(bom["body"], bom["user_agent"], bom["url"]) is True   # RFC は禁止
    sub = next(c for c in CASES if c["id"] == "inline_agent_substr")
    assert rc.legacy_can_fetch(sub["body"], sub["user_agent"], sub["url"]) is False  # RFC は許可（安全側にずれる）
    # BOM を取り除けば既存でも禁止になる（対処の方向: 取り込みの前に BOM を除く。本番はまだ変えていない）
    assert rc.legacy_can_fetch(bom["body"].lstrip("﻿"), bom["user_agent"], bom["url"]) is False


def test_crawl_delay_comparison():
    body = (FIX / "crawl_delay.txt").read_text(encoding="utf-8")
    d = rc.compare_crawl_delay(body, "PremiumMonitor/1.0")
    assert d["legacy"] == 12.0 and d["kind"] in (rc.SAME, rc.NOT_RUN)
    f = rc.compare_crawl_delay(body, "fastbot")
    assert f["legacy"] is None  # 標準ライブラリは小数の Crawl-delay を読まない
    if rc.protego_available():
        assert f["protego"] == 0.5 and f["kind"] == "different"
    # 本番の get_crawl_delay は int に丸める（0.5 は 0 になる。いずれにせよ polite.MIN_INTERVAL_SEC の最大が使われる）
    assert polite.MIN_INTERVAL_SEC >= 1


def test_per_host_bodies_are_independent():
    """robots.txt は取得元（ホスト）ごと。同じパスでも本文が違えば答えが違い、ライブラリは URL のホストを見ない。"""
    a = (FIX / "host_a.txt").read_text(encoding="utf-8")
    b = (FIX / "host_b.txt").read_text(encoding="utf-8")
    u = "https://x.example/b-only/x"
    assert rc.legacy_can_fetch(a, rc.DEFAULT_USER_AGENT, u) is True
    assert rc.legacy_can_fetch(b, rc.DEFAULT_USER_AGENT, u) is False
    # 本番のキャッシュは robots.txt の URL（スキーム+ホスト）ごと
    assert RobotsChecker()._get_robots_url("https://a.example/x/y?z=1") == "https://a.example/robots.txt"


# ── robots.txt の取得結果の扱い（既存の方針を固定。Protego は本文の解釈だけを担う） ───────────────
class _Resp:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text


def _checker_with(monkeypatch, resp=None, exc=None):
    def fake_get(url, **kw):
        assert url.endswith("/robots.txt") and kw.get("timeout")  # 取得は robots.txt だけ・タイムアウトあり
        assert kw["headers"]["User-Agent"] == "PremiumMonitor/1.0"  # 正直な UA
        if exc:
            raise exc
        return resp

    monkeypatch.setattr(requests, "get", fake_get)
    chk = RobotsChecker(user_agent="PremiumMonitor/1.0")
    monkeypatch.setattr(polite, "robots_checker", lambda: chk)
    return chk


URL = "https://shop.example/items/1"


def test_fetch_policy_200_body_is_interpreted(monkeypatch):
    chk = _checker_with(monkeypatch, _Resp(200, "User-agent: *\nDisallow: /items/\n"))
    assert chk.robots_status(URL) == "disallowed" and polite.robots_block_reason(URL) == "robots_disallowed"
    chk = _checker_with(monkeypatch, _Resp(200, "User-agent: *\nDisallow: /other/\n"))
    assert chk.robots_status(URL) == "allowed" and polite.robots_block_reason(URL) == ""


@pytest.mark.parametrize("status", [404, 410])
def test_fetch_policy_404_410_is_not_found_no_robots_restriction(monkeypatch, status):
    """採用する運用: 404・410 は robots.txt が存在しない（制限なし）。ただし取得の許可ではない（データ利用の条件は別に満たす）。"""
    chk = _checker_with(monkeypatch, _Resp(status, "User-agent: *\nDisallow: /\n"))
    assert chk.robots_status(URL) == "not_found"
    assert chk.is_allowed(URL) is True and polite.robots_block_reason(URL) == ""
    assert chk.get_crawl_delay(URL) is None                                   # 本文は 4xx のとき解釈しない


@pytest.mark.parametrize("status,state,reason", [(401, "unauthorized", "robots_forbidden"), (403, "forbidden", "robots_forbidden"),
                                                 (429, "rate_limited", "robots_rate_limited"),
                                                 (500, "unavailable", "robots_unreachable"), (502, "unavailable", "robots_unreachable"),
                                                 (503, "unavailable", "robots_unreachable"), (504, "unavailable", "robots_unreachable"),
                                                 (400, "unknown", "robots_unreachable"), (451, "unknown", "robots_unreachable"),
                                                 (302, "unknown", "robots_unreachable"), (301, "unknown", "robots_unreachable")])
def test_fetch_policy_stops_unless_loaded_or_not_found(monkeypatch, status, state, reason):
    """401・403・429・5xx・判定不能は停止。RobotsChecker.is_allowed と polite.robots_block_reason の結果が一致する（失敗を一律に許可しない）。"""
    chk = _checker_with(monkeypatch, _Resp(status, "User-agent: *\nAllow: /\n"))
    assert chk.robots_status(URL) == state
    assert polite.robots_block_reason(URL) == reason and polite.robots_allowed(URL) is False
    assert chk.is_allowed(URL) is False
    assert reason in polite.CUTOFF_IMMEDIATE                                  # その取得元の残りは、この実行では取りに行かない


def test_fetch_policy_429_retry_after_is_respected_and_not_retried_immediately(monkeypatch):
    calls = []

    class R(_Resp):
        headers = {"Retry-After": "120"}

    def fake_get(url, **kw):
        calls.append(url)
        return R(429, "")

    monkeypatch.setattr(requests, "get", fake_get)
    chk = RobotsChecker()
    assert chk.is_allowed(URL) is False and chk.is_allowed(URL) is False and len(calls) == 1      # 即時の再試行をしない
    assert 100 <= chk.retry_after_seconds(URL) <= 120
    assert 100 <= RobotsChecker().retry_after_seconds(URL) <= 120                 # 別プロセス（同じ記録ファイル）は期限を引き継ぐ
    assert RobotsChecker(retry_state_path=chk.retry_state_path.with_name("other.json")).retry_after_seconds(URL) is None   # 記録が別なら引き継がない


@pytest.mark.parametrize("value,ok", [("30", 30), ("abc", None), ("", None), (None, None)])
def test_retry_after_parsing(value, ok):
    from src.collectors.robots_checker import _retry_after_seconds
    assert _retry_after_seconds(value) == ok


@pytest.mark.parametrize("exc", [requests.Timeout("t"), requests.ConnectionError("c"), requests.exceptions.SSLError("s"),
                                 requests.TooManyRedirects("r")])
def test_fetch_policy_timeout_and_network_errors_are_unreachable(monkeypatch, exc):
    chk = _checker_with(monkeypatch, exc=exc)
    assert chk.robots_status(URL) == "unavailable"
    assert polite.robots_block_reason(URL) == "robots_unreachable" and polite.robots_allowed(URL) is False
    assert chk.is_allowed(URL) is False


def test_fetch_policy_followed_redirect_uses_final_body(monkeypatch):
    """リダイレクトは requests が追従し、最終の 200 の本文を解釈する（モック: 最終応答だけが返る）。"""
    chk = _checker_with(monkeypatch, _Resp(200, "User-agent: *\nDisallow: /items/\n"))
    assert polite.robots_block_reason(URL) == "robots_disallowed"


def test_fetch_policy_result_is_cached_per_host(monkeypatch):
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        return _Resp(200, "User-agent: *\nDisallow: /x/\n")

    monkeypatch.setattr(requests, "get", fake_get)
    chk = RobotsChecker()
    chk.is_allowed("https://a.example/1"); chk.is_allowed("https://a.example/2"); chk.is_allowed("https://b.example/1")
    assert calls == ["https://a.example/robots.txt", "https://b.example/robots.txt"]


def test_shop_cutoff_is_independent_of_robots_library():
    """取得元ごとの停止条件（ShopCutoff・理由の語彙）は robots の判定ライブラリと無関係。"""
    import inspect
    src = inspect.getsource(polite.ShopCutoff)
    assert "Protego" not in src and "RobotFileParser" not in src and "robot" not in src.lower()
    cut = polite.ShopCutoff()
    cut.record("s1", False, "robots_disallowed")
    assert cut.is_cut("s1")
    cut.record("s2", False, "robots_unreachable")
    assert cut.is_cut("s2")
    # 判定ライブラリが何であれ、ブロックの理由は同じ語彙で止まる
    for reason in ("http_403", "http_401", "rate_limited_429"):
        c2 = polite.ShopCutoff()
        c2.record("s3", False, reason)
        assert c2.is_cut("s3"), reason


def test_compare_module_never_touches_network():
    import inspect
    src = inspect.getsource(rc)
    assert "requests" not in src and "urlopen" not in src and "socket" not in src
    assert "robots.txt" in src  # 説明のみ
    json.dumps(rc.compare_cases(CASES[:3]), ensure_ascii=False)  # JSON 化できる


# ---- Retry-After: 期限内は再取得せず（別プロセスでも）、期限後は 1 回だけ再確認する ----
def _r429(retry_after, calls):
    class R(_Resp):
        headers = {"Retry-After": retry_after} if retry_after is not None else {}

    def fake_get(url, **kw):
        calls.append(url)
        return R(429, "")
    return fake_get


def test_retry_after_期限内は別プロセス_新しいインスタンスでも再取得しない(monkeypatch, tmp_path):
    calls = []
    st = tmp_path / "state.json"
    monkeypatch.setattr(requests, "get", _r429("120", calls))
    assert RobotsChecker(retry_state_path=st).is_allowed(URL) is False and len(calls) == 1
    for _ in range(3):                                       # 別プロセスの起動と同じ（メモリを引き継がない）。期限内なので取りに行かない
        c2 = RobotsChecker(retry_state_path=st)
        assert c2.is_allowed(URL) is False and c2.robots_status(URL) == "rate_limited" and 100 <= c2.retry_after_seconds(URL) <= 120
    assert len(calls) == 1


def test_retry_after_期限後は1回だけ正常に再確認できる(monkeypatch, tmp_path):
    import time as _t
    calls = []
    st = tmp_path / "state.json"
    monkeypatch.setattr(requests, "get", _r429("120", calls))
    chk = RobotsChecker(retry_state_path=st)
    assert chk.is_allowed(URL) is False
    real = _t.time
    monkeypatch.setattr("time.time", lambda: real() + 121)       # 期限が過ぎた
    monkeypatch.setattr(requests, "get", lambda url, **kw: calls.append(url) or _Resp(200, "User-agent: *\nAllow: /\n"))
    assert chk.is_allowed(URL) is True and len(calls) == 2           # 同じプロセスでも、期限後は取り直して許可に変わる
    assert RobotsChecker(retry_state_path=st).is_allowed(URL) is True and len(calls) == 3      # 別プロセスも期限後は確認できる（期限切れの記録に縛られない）


def test_retry_after_が無い429_にも待ち時間をつけて_別プロセスで即時に再取得しない(monkeypatch, tmp_path):
    from src.collectors.robots_checker import DEFAULT_429_COOLDOWN_S
    calls = []
    st = tmp_path / "state.json"
    monkeypatch.setattr(requests, "get", _r429(None, calls))
    assert RobotsChecker(retry_state_path=st).is_allowed(URL) is False
    assert RobotsChecker(retry_state_path=st).is_allowed(URL) is False and len(calls) == 1
    assert DEFAULT_429_COOLDOWN_S - 5 <= RobotsChecker(retry_state_path=st).retry_after_seconds(URL) <= DEFAULT_429_COOLDOWN_S


def test_retry_after_の記録が壊れていても落ちない_状態不明として取得を保留する(monkeypatch, tmp_path):
    calls = []
    st = tmp_path / "state.json"
    st.write_text("{壊れた", encoding="utf-8")
    monkeypatch.setattr(requests, "get", lambda url, **kw: calls.append(url) or _Resp(200, "User-agent: *\nAllow: /\n"))
    assert RobotsChecker(retry_state_path=st).is_allowed(URL) is False and calls == []          # 他プロセスの待機を確認できないので保留（旧: 引き継ぎなしとして取得していた）


def test_401_403_5xx_は_Retry_Afterの記録を作らず_404_410は制限なし(monkeypatch, tmp_path):
    st = tmp_path / "state.json"
    for status, allowed in ((401, False), (403, False), (503, False), (404, True), (410, True)):
        monkeypatch.setattr(requests, "get", lambda url, s=status, **kw: _Resp(s, ""))
        assert RobotsChecker(retry_state_path=st).is_allowed(URL) is allowed
    assert not st.exists()


# ---- Retry-After の記録の排他制御（複数プロセス・途中終了・破損・書き込み失敗） ----
def _proc_record(path, url, until, q):
    from src.collectors.robots_checker import _record_retry_after
    import time
    q.put(_record_retry_after(path, url, until, time.time() - 1))


def test_複数プロセスが別ドメインの429を同時に記録しても_互いの期限を失わない(tmp_path):
    import multiprocessing as mp
    import time
    st = tmp_path / "s.json"
    q = mp.Queue()
    now = time.time()
    ps = [mp.Process(target=_proc_record, args=(st, f"https://d{i}.example/robots.txt", now + 600 + i, q)) for i in range(8)]
    [p.start() for p in ps]
    [p.join(30) for p in ps]
    assert [q.get() for _ in ps] == [True] * 8
    d = json.loads(st.read_text())
    assert set(d) == {f"https://d{i}.example/robots.txt" for i in range(8)}                # 8 ドメインとも残る


def test_同一ドメインの期限が競合したら_長い方を維持する_短い方で上書きしない(tmp_path):
    import multiprocessing as mp
    import time
    st = tmp_path / "s.json"
    q = mp.Queue()
    now = time.time()
    u = "https://same.example/robots.txt"
    ps = [mp.Process(target=_proc_record, args=(st, u, now + 100 + i * 50, q)) for i in range(6)]
    [p.start() for p in ps]
    [p.join(30) for p in ps]
    assert json.loads(st.read_text())[u] == pytest.approx(now + 100 + 5 * 50, abs=1)
    from src.collectors.robots_checker import _record_retry_after
    assert _record_retry_after(st, u, now + 10, now) is True and json.loads(st.read_text())[u] == pytest.approx(now + 350, abs=1)      # 短い期限では縮めない


def test_期限が過ぎた記録は次の書き込みで落ちる_別ドメインの有効な記録は残る(tmp_path):
    import time
    from src.collectors.robots_checker import _record_retry_after
    st = tmp_path / "s.json"
    now = time.time()
    _record_retry_after(st, "https://old.example/robots.txt", now + 5, now)
    _record_retry_after(st, "https://new.example/robots.txt", now + 500, now + 10)        # 10 秒後の書き込み: old は期限切れ
    d = json.loads(st.read_text())
    assert "https://old.example/robots.txt" not in d and "https://new.example/robots.txt" in d


def _hold_lock_and_die(path):
    import fcntl
    import os
    f = open(str(path) + ".lock", "a+")
    fcntl.flock(f, fcntl.LOCK_EX)
    os._exit(1)                                                                              # ロックを持ったまま異常終了


def test_途中終了したプロセスのロックは残らず_状態ファイルは壊れない(tmp_path):
    import multiprocessing as mp
    import time
    from src.collectors.robots_checker import _record_retry_after
    st = tmp_path / "s.json"
    now = time.time()
    _record_retry_after(st, "https://a.example/robots.txt", now + 500, now)
    p = mp.Process(target=_hold_lock_and_die, args=(st,))
    p.start(); p.join(10)
    assert _record_retry_after(st, "https://b.example/robots.txt", now + 500, now, lock_timeout_s=3) is True
    assert set(json.loads(st.read_text())) == {"https://a.example/robots.txt", "https://b.example/robots.txt"}


def test_状態ファイルの破損_再起動_書き込み失敗(tmp_path, monkeypatch):
    import os
    import time
    from src.collectors import robots_checker as rcmod
    st = tmp_path / "s.json"
    st.write_text('{"https://a.example/robots.txt": 9', encoding="utf-8")                  # 書き込み途中で切れた JSON
    now = time.time()
    assert rcmod._read_retry_state(st) == ({}, "corrupt")                                    # 既存ファイルの破損（不存在の初回起動とは区別する）
    assert rcmod._record_retry_after(st, "https://a.example/robots.txt", now + 300, now) is False      # 破損したファイルは上書きしない（他ドメインの期限を失うため。人が復旧する）
    assert st.read_text(encoding="utf-8").startswith('{"https://a.example')
    st.unlink()                                                                              # 復旧: 退避・削除してから
    assert rcmod._record_retry_after(st, "https://a.example/robots.txt", now + 300, now) is True
    chk = RobotsChecker(retry_state_path=st)                                                  # 再起動（新しいインスタンス）でも読める
    assert 250 <= chk.retry_after_seconds("https://a.example/x") <= 300
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert rcmod._record_retry_after(st, "https://c.example/robots.txt", now + 300, now) is False        # 書けなかった: 例外にせず False
    monkeypatch.undo()
    assert "https://c.example/robots.txt" not in json.loads(st.read_text()) and [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_書き込みに失敗しても_そのプロセスは期限内に再取得しない(monkeypatch, tmp_path):
    calls = []
    import os
    monkeypatch.setattr(requests, "get", _r429("120", calls))
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    chk = RobotsChecker(retry_state_path=tmp_path / "s.json")
    assert chk.is_allowed(URL) is False and chk.is_allowed(URL) is False and len(calls) == 1      # 記録に失敗しても、アクセス制限は緩めない
