"""抽選の公開の出口（src/tcg/lottery/public.py）と、公開 JSON・公開ページ・deploy-check #898 の漏れの検出。"""
import json
from datetime import datetime
from pathlib import Path

from src.tcg.lottery.public import PRIVATE_FREE_TEXT, leaked_fields, public_event, public_events
from src.tcg.models import JST

ROOT = Path(__file__).resolve().parents[1]
SECRET = "告知より: 「プレイヤーズクラブ：本人認証済み枠」の方は"
EV = {"lottery_id": "lot-x", "tcg": "POKEMON", "product_name": "拡張パック「テスト」", "retailer": "POKEMON_CENTER_ONLINE",
      "retailer_name": "ポケモンセンターオンライン", "status": "OPEN", "channel": "ONLINE",
      "application_start": "2026-11-25T10:00:00+09:00", "application_end": "2026-11-30T23:59:00+09:00",
      "source_url": "https://www.pokemon-card.com/info/1.html", "source_urls": ["https://www.pokemon-card.com/info/1.html"],
      "source_type": "MANUAL_VERIFIED", "verified": True, "membership_required": True,
      "eligibility_text": SECRET, "payment_method_requirement": "本人認証済み枠: クレジットカード決済",
      "price_text": "お一人様 1BOX：5,760円（税込）", "shipping_period": "12月10日（木）～12月25日（金）発送予定",
      "retail_price": 5760, "price_unit": "BOX",
      "conditions": {"membership_required": {"value": True, "type": "プレイヤーズクラブ", "quote": SECRET},
                     "other_conditions": [SECRET]}}


def test_public_event_drops_free_text_and_quotes_but_keeps_values():
    p = public_event(EV)
    assert all(p[k] is None for k in PRIVATE_FREE_TEXT)
    assert p["conditions"] == {"membership_required": {"value": True, "type": "プレイヤーズクラブ"}}
    assert p["membership_required"] is True and p["source_url"] == EV["source_url"]
    assert (p["retail_price"], p["price_unit"]) == (5760, "BOX")        # 金額は値として残す
    assert leaked_fields(p) == [] and set(leaked_fields(EV)) == {
        "eligibility_text", "payment_method_requirement", "price_text", "shipping_period",
        "conditions.other_conditions", "conditions.membership_required.quote"}
    assert EV["eligibility_text"] == SECRET                              # 元の記録は変えない
    assert public_events([EV, None, "x"]) == [p]


def test_collect_script_writes_lotteries_only_through_the_public_exit():
    src = (ROOT / "scripts" / "collect_tcg_events.py").read_text(encoding="utf-8")
    assert '"items": public_events(lottery["lotteries"])' in src
    assert '"lotteries": public_events(lottery["lotteries"])' in src
    assert 'lottery["lotteries"],' not in src.replace('public_events(lottery["lotteries"]),', "")


def test_rendered_pages_do_not_contain_free_text_even_from_an_old_export():
    from src.content.tcg_hub_page import render_pages_from_json
    lot = {"generated_at": "2026-11-26T20:00:00+09:00", "items": [EV], "coverage": {}, "announcements": []}
    pages = render_pages_from_json(lot, {"products": []}, {}, now=datetime(2026, 11, 26, 20, 0, tzinfo=JST))
    for html in pages.values():
        assert SECRET not in html and "クレジットカード決済" not in html and "発送予定" not in html


def test_deploy_check_898_detects_a_leak(tmp_path, monkeypatch):
    import scripts.deploy_check as dc
    (tmp_path / "exports" / "tcg").mkdir(parents=True)
    (tmp_path / "exports" / "tcg" / "lotteries.json").write_text(json.dumps({"items": [EV]}), encoding="utf-8")
    monkeypatch.setattr(dc, "PROJECT_ROOT", tmp_path)
    [r] = dc._check_tcg_lottery_public_text()
    assert r["level"] == "error" and "lot-x" in r["message"]
    (tmp_path / "exports" / "tcg" / "lotteries.json").write_text(json.dumps({"items": [public_event(EV)]}), encoding="utf-8")
    [r] = dc._check_tcg_lottery_public_text()
    assert r["level"] == "ok"


def test_manual_ledger_eligibility_becomes_structured_values_only():
    from src.tcg.lottery.manual import _manual_conditions
    c = _manual_conditions("三洋堂サイト会員登録必須（8桁会員番号）。1人1回。購入期間内に来店しないと当選無効。")
    assert c["membership_required"]["value"] is True and all("quote" not in v for v in c.values())


def test_premium_alert_is_labelled_as_an_estimate_and_never_says_buy_now():
    from src.tcg.alerts import build_premium_message
    msg = build_premium_message({"product_name": "テストBOX", "status": "AVAILABLE_NOW",
                                 "premium": {"premium_percent": 25.0, "premium_yen": 1500, "retail_price": 6000,
                                             "market_median": 7500, "sealed_sample_count": 4, "window_days": 14}})
    assert "想定" in msg and "成約の中央値（4件・直近14日）" in msg
    assert "現在購入可能" not in msg and "YES" not in msg


def test_lp_lottery_view_also_goes_through_the_public_exit():
    from src.content.ui import lottery_view as lv
    from src.content.ui import runtime as rt
    vm = rt.tcg_vm(EV, 0)
    v = lv._from_tcg(vm, EV)
    blob = json.dumps(getattr(v, "__dict__", {}) or str(v), ensure_ascii=False, default=str)
    assert SECRET not in blob and "クレジットカード決済" not in blob


def test_deploy_check_898_detects_the_free_text_section_in_pages(tmp_path, monkeypatch):
    import scripts.deploy_check as dc
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.html").write_text("<dt>条件の詳細（公式の告知より）</dt><dd>x</dd>", encoding="utf-8")
    monkeypatch.setattr(dc, "PROJECT_ROOT", tmp_path)
    [r] = dc._check_tcg_lottery_public_text()
    assert r["level"] == "error" and "docs/index.html" in r["message"]


def test_deploy_check_898_detects_the_free_text_section_in_archived_lps(tmp_path, monkeypatch):
    """過去の LP（docs/archive・exports/lp/daily）に原文の欄が戻ったら #898 が失敗する。旧デザインの CSS の名前（.tcg-elig）だけなら失敗しない。"""
    import scripts.deploy_check as dc
    monkeypatch.setattr(dc, "PROJECT_ROOT", tmp_path)
    clean = "<style>.tcg-elig{font-size:.8rem}</style><dl><dt>応募期間</dt><dd>11/4 〜 11/15</dd></dl>"
    for d in ("docs/archive", "exports/lp/daily"):
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "2026-11-27_A.html").write_text(clean, encoding="utf-8")
    [r] = dc._check_tcg_lottery_public_text()
    assert r["level"] == "ok", r
    leaks = ("<dt>条件の詳細（公式の告知より）</dt><dd>x</dd>", '<details class="tcg-elig"><summary>応募条件の原文</summary>x</details>',
             '<div class="tcg-verify">支払方法: x</div>', "<dt>応募条件</dt><dd>支払い: x</dd>",
             '<div class="tcg-row"><span>お届け</span><b>発送予定 x</b></div>')
    for d in ("docs/archive", "exports/lp/daily"):
        for leak in leaks:
            f = tmp_path / d / "2026-10-01.html"
            f.write_text(clean + leak, encoding="utf-8")
            [r] = dc._check_tcg_lottery_public_text()
            assert r["level"] == "error" and f"{d}/2026-10-01.html" in r["message"], (d, leak)
            f.unlink()


def test_archive_markers_match_the_redaction_script():
    """#898 の過去の LP の目印は、原文を外すスクリプトの残りの目印（RESIDUAL_MARKERS）と同じ（旧デザインの要素の目印を足しただけ）。"""
    import importlib.util
    import scripts.deploy_check as dc
    spec = importlib.util.spec_from_file_location("redact", ROOT / "scripts" / "redact_archive_free_text.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert set(dc.ARCHIVE_FREE_TEXT_MARKERS) == set(m.RESIDUAL_MARKERS) | {'class="tcg-elig"'}


def test_product_name_source_separates_master_names_from_announcement_headlines():
    assert public_event({**EV, "product_id": "pkm-a", "product_match": "exact"})["product_name_source"] == "master"
    assert public_event({**EV, "product_id": None, "product_match": "none"})["product_name_source"] == "announcement"
    assert public_event({**EV, "product_id": "pkm-a", "product_match": "exact", "provisional_product": True})[
        "product_name_source"] == "announcement"


def test_archive_redaction_removes_only_the_free_text_parts():
    from scripts.redact_archive_free_text import redact
    html = ('<dl><dt>応募条件</dt><dd>会員登録が必要・本人確認あり</dd><dt>条件の詳細（公式の告知より）</dt><dd>告知の文</dd>'
            '<dt>応募条件</dt><dd>支払い: クレジットカード決済のみ</dd></dl>'
            '<div class="tcg-row"><span>お届け</span><b>12月10日発送予定</b></div><a href="https://x">公式</a>')
    out, c = redact(html)
    assert c == {"condition_detail": 1, "payment": 1, "delivery": 1, "old_eligibility": 0}
    old, c2 = redact('<details class="tcg-elig"><summary>応募条件の原文</summary><div>告知の文</div></details><p>x</p>')
    assert c2["old_eligibility"] == 1 and old == "<p>x</p>"
    assert "告知の文" not in out and "クレジットカード" not in out and "発送予定" not in out
    assert "会員登録が必要・本人確認あり" in out and '<a href="https://x">公式</a>' in out        # 構造化した要約とリンクは残す


def test_redact_apply_is_limited_to_the_archive_or_a_copy(tmp_path):
    import subprocess
    import sys
    d = tmp_path / "other"
    d.mkdir()
    (d / "a.html").write_text("<dt>条件の詳細（公式の告知より）</dt><dd>x</dd>", encoding="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "redact_archive_free_text.py"), "--apply", "--dir", str(d)],
                       capture_output=True, text=True)
    assert r.returncode == 2 and "条件の詳細" in (d / "a.html").read_text(encoding="utf-8")       # 書き換えない
    c = tmp_path / "archive_copy"
    c.mkdir()
    (c / "a.html").write_text("<dt>条件の詳細（公式の告知より）</dt><dd>x</dd><p>y</p>", encoding="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "redact_archive_free_text.py"), "--apply", "--dir", str(c)],
                       capture_output=True, text=True)
    assert r.returncode == 0 and (c / "a.html").read_text(encoding="utf-8") == "<p>y</p>"


def test_cancelled_lottery_gets_no_deadline_notification(tmp_path):
    from src.tcg.lottery.history import notification_candidates
    ev = {"lottery_id": "lot-c", "source_type": "RETAILER_OFFICIAL", "tcg": "POKEMON", "product_name": "x", "retailer": "GEO",
          "application_end": "2026-11-27T12:00:00+09:00", "status": "OPEN", "verified": True}
    now = datetime(2026, 11, 26, 13, 0, tzinfo=JST)
    base, _ = notification_candidates([ev], now=now, ledger_path=tmp_path / "l.json")
    cancelled, _ = notification_candidates([{**ev, "cancelled": True}], now=now, ledger_path=tmp_path / "l2.json")
    assert base and cancelled == []                             # 中止でなければ締切前の候補ができ、中止なら作らない


def test_early_closed_lottery_keeps_post_deadline_notifications(tmp_path):
    from src.tcg.lottery.history import notification_candidates
    ev = {"lottery_id": "lot-e", "source_type": "RETAILER_OFFICIAL", "tcg": "POKEMON", "product_name": "x", "retailer": "GEO",
          "application_end": "2026-11-30T12:00:00+09:00", "winner_announcement_at": "2026-11-26T12:00:00+09:00",
          "application_closed": True, "status": "RESULT_PENDING", "verified": True}
    got, _ = notification_candidates([ev], now=datetime(2026, 11, 26, 13, 0, tzinfo=JST), ledger_path=tmp_path / "l.json")
    assert [c["milestone"] for c in got] == ["winner_announcement"]     # 締切前の通知は出さず、当選発表の通知は残す


def test_committed_public_lottery_json_has_no_private_free_text():
    """リポジトリに入っている公開の抽選 JSON（exports/tcg/lotteries.json の items・latest.json の lotteries）に、公開対象外の原文が無い。
    Daily LP の収集（continue-on-error）が JSON を書き出す前に落ちて、コミット済みの JSON がそのまま残った日でも、
    deploy-check #898 が原文の残りを理由に止めないための前提（収集が書き直すときは public_events を通る）。"""
    import json as _json
    from src.tcg.lottery.public import leaked_fields
    for name, key in (("lotteries.json", "items"), ("latest.json", "lotteries")):
        p = ROOT / "exports" / "tcg" / name
        if not p.exists():
            continue
        items = (_json.loads(p.read_text(encoding="utf-8")) or {}).get(key) or []
        leaks = [f"{e.get('lottery_id')}:{','.join(leaked_fields(e))}" for e in items if isinstance(e, dict) and leaked_fields(e)]
        assert leaks == [], (name, leaks[:5])


def test_deploy_check_898_passes_on_the_committed_json_without_running_the_collector():
    """収集を動かさずに（＝収集が書き出す前に落ちた日と同じ状態で）、#898 がコミット済みの JSON と公開ページで通る。"""
    import scripts.deploy_check as dc
    r = [x for x in dc._check_tcg_lottery_public_text() if x["check"] == "tcg_lottery_public_text"]
    assert r and r[0]["level"] == "ok", r


def test_public_exit_drops_lottery_notes_and_898_detects_them(tmp_path, monkeypatch):
    """抽選の notes（手動台帳のメモ・取り込みや統合が足す注意）は公開 JSON に出さない。戻ったら #898 が失敗する。"""
    ev = {**EV, "notes": ["運営のメモ（テスト）"]}
    assert public_event(ev)["notes"] == [] and "notes" in leaked_fields(ev) and "notes" not in leaked_fields(public_event(ev))
    import scripts.deploy_check as dc
    (tmp_path / "exports" / "tcg").mkdir(parents=True)
    monkeypatch.setattr(dc, "PROJECT_ROOT", tmp_path)
    (tmp_path / "exports" / "tcg" / "lotteries.json").write_text(json.dumps({"items": [ev]}), encoding="utf-8")
    [r] = dc._check_tcg_lottery_public_text()
    assert r["level"] == "error" and "notes" in r["message"]
    (tmp_path / "exports" / "tcg" / "lotteries.json").write_text(json.dumps({"items": [public_event(ev)]}), encoding="utf-8")
    [r] = dc._check_tcg_lottery_public_text()
    assert r["level"] == "ok"


def test_manual_ledger_eligibility_is_a_short_summary_that_keeps_the_condition_chips():
    """手動台帳（data/tcg_verified_lotteries.csv）の eligibility は、原文ではなく短い要約。要約から作る条件のチップは、
    原文から作っていたものと同じ（会員の種類・1人1回・X のフォローとリポスト）。ただしポケモンセンターオンラインの行は、公式の告知で
    確かめて会員の種類を直した。支払い方法・発送時期・notes の欄は空。"""
    import csv
    import re
    from src.content.tcg_hub_page import _cond_chips
    from src.tcg.lottery.conditions import strip_quotes
    from src.tcg.lottery.manual import MANUAL_CSV, _manual_conditions
    # ポケモンセンターオンラインは公式の告知（2026-09-29）で、プレイヤーズクラブの本人認証が任意（認証済みの枠と、電話番号の認証による
    # 未認証の枠がある）と確かめたので、チップを「プレイヤーズクラブ」から「ポケモンセンターオンラインの会員」に変えた（意図した変更）
    want = {"POKEMON_CENTER_ONLINE": ["ポケモンセンターオンラインの会員"], "SANYODO": ["サイト会員", "応募 1人1回"],
            "SURUGAYA": ["X フォロー・リポスト", "応募 1人1回"]}
    rows = list(csv.DictReader(open(MANUAL_CSV, encoding="utf-8")))
    seen = set()
    for r in rows:
        assert len(r["eligibility"]) <= 60 and not r["payment_method_requirement"] and not r["shipping_period"], r["retailer"]
        assert not r["notes"], r["retailer"]                                # 運用メモは公開の CSV に書かない（列は残す）
        chips = re.findall(r'<span class="req cd">([^<]*)</span>', _cond_chips(strip_quotes(_manual_conditions(r["eligibility"]))))
        if r["retailer"] in want:
            assert chips == want[r["retailer"]], (r["retailer"], chips)
            seen.add(r["retailer"])
    assert seen == set(want)


def test_weekly_import_writes_no_notes_to_the_public_csv(tmp_path, monkeypatch):
    """週次の取り込み（tcg_refresh・weekly_import）が台帳 CSV に追記する行は notes を空にする。メモは結果の行（new_rows）に残る。
    ほかの列（店・URL・日程・確認日）はそのまま書く（照合と更新の判定に使う）。"""
    import csv
    from datetime import datetime
    from src.research import tcg_refresh as rf
    from src.tcg.lottery import manual as M
    from src.tcg.models import JST
    csvp = tmp_path / "manual.csv"
    csvp.write_bytes(("," .join(M.CSV_COLUMNS) + "\r\n").encode("utf-8"))
    row = {c: "" for c in M.CSV_COLUMNS}
    row.update(tcg="POKEMON", product="テスト BOX", retailer="SANYODO", source_url="https://www.sanyodo.co.jp/news/x",
               application_start="2026-12-01T00:00:00+09:00", application_end="2026-12-05T23:59:00+09:00",
               verified_at="2026-11-30", verified_by="test", eligibility="サイト会員の登録が必要", notes="運用メモ 取り込みの実行: 2026-11-30。")
    state = {"new_rows": [dict(row)], "date": "2026-11-30", "candidates": [], "now": datetime(2026, 11, 30, tzinfo=JST),
             "public_snapshot": [], "events": [], "by_status": {}, "rechecks": []}
    priv = tmp_path / ".private" / "w"
    priv.mkdir(parents=True)
    monkeypatch.setattr(rf, "history_snapshot", lambda st: {})          # 週次の履歴の中身はこのテストの対象外
    monkeypatch.setattr(rf, "merge_history", lambda old, snap: {})
    written = rf.write_all(state, priv, export_dir=tmp_path / "exports", csv_path=csvp)
    assert written and (priv / rf.CANDIDATE_FILE).exists()               # 最後まで動いた（非公開の候補の記録も書いた）
    rows = list(csv.DictReader(open(csvp, encoding="utf-8", newline="")))
    assert len(rows) == 1 and rows[0]["notes"] == "" and rows[0]["source_url"] == row["source_url"] and rows[0]["verified_at"] == "2026-11-30"
    assert state["new_rows"][0]["notes"].startswith("運用メモ")
    assert csvp.read_bytes().count(b"\r\n") == 2                       # 改行は元の CSV に合わせる（CRLF）
    assert M.public_csv_row(row)["notes"] == "" and M.public_csv_row(row)["eligibility"] == row["eligibility"]
