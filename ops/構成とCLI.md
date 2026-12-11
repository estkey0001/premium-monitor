# 構成と主要CLIコマンド

`CLAUDE.md` から移した参照資料。コマンドを実行する前に該当箇所を読む。

## ディレクトリ構成
```
config/           設定 (products.yaml, sources.yaml, lp_settings.yaml, fx_rates.yaml)
data/             SQLite DB, CSV (manual_buyback_prices.csv, manual_market_prices.csv)
src/
  cli.py          全CLIコマンド (~2300行)
  scheduler.py    APScheduler (10:00/12:00/18:00 JST買取ジョブ + 60分在庫)
  orchestrator.py 全体オーケストレーション
  collectors/     公式/価格/在庫/買取 Collector
  db/             Database, Repository, migrations/ (001-009)
  models/         Pydantic (product, observation, alert, market_snapshot, buyback_price, beginner_deal等)
  market/         MarketComparator, PremiumDetector, BeginnerDealScanner, ProfitSimulator, BuybackChangeDetector
  pipeline/       Scorer, Dedup, AlertDispatcher, QualityChecker, PrelaunchChecker
  publish/        TemplateGenerator, ReportGenerator
  content/        NoteGenerator, LPGenerator, DailyLPGenerator, LINEMessageGenerator, CommunityMessageGenerator
  notifiers/      Log/Discord/Telegram + routing.py
  jobs/           BuybackPremiumJob (統合ジョブ)
dashboard/        Streamlit (01-19ページ)
scripts/          build_public_lp.py, deploy_check.py
exports/          note_reports/, lp/daily/, line_messages/, community_messages/, simulations/
docs/             GitHub Pages公開用 (index.html, archive/, sitemap.xml, robots.txt)
.github/workflows/daily_lp.yml
```


## 主要CLIコマンド
```bash
# 初期設定
python3 -m src.cli init-db
python3 -m src.cli seed
python3 -m src.cli import-buyback-csv --file data/manual_buyback_prices.csv

# 毎日の運用
python3 -m src.cli run-buyback-premium-check    # 統合ジョブ(10工程一括)
python3 -m src.cli generate-daily-lp --variant A # LP生成
python3 -m src.cli build-public-lp               # public/へビルド
python3 -m src.cli deploy-check-lp               # 公開前チェック
python3 -m src.cli prelaunch-check               # 本番前チェック

# 個別操作
python3 -m src.cli scan-beginner-deals           # 初心者案件スキャン
python3 -m src.cli list-beginner-deals           # 初心者案件一覧
python3 -m src.cli compare-buyback --product iphone17pro256  # 買取比較
python3 -m src.cli simulate-profit --product iphone17pro256  # 利益シミュレーション
python3 -m src.cli validate-data                 # データ整合性チェック
python3 -m src.cli scan-category --category all  # カテゴリ横断スキャン

# Streamlit
streamlit run dashboard/app.py
```

## 新商品・新しいイベントの発見（Phase 27）

```bash
python3 -m src.cli discover                       # Apple 公式（iPhone）と TCG の生成物から候補を作る（CI の手順と同じ）
python3 -m src.cli discover --skip-apple          # Apple を読まない（TCG の生成物だけ）
python3 -m src.cli approve-product-candidate --candidate-id <ID> --checked official_url --checked part_numbers \
    --checked capacity --checked official_price                  # 承認（台帳に記録するだけ。正本には入れない）
python3 -m src.cli reject-product-candidate --candidate-id <ID> --reason not_target   # 却下（台帳の候補は理由が必須）
```

- 候補の台帳は `exports/discovery/product_candidates.json`（新商品）・`event_candidates.json`（告知・イベント）・`latest.json`（集計）。
  CI の生成物のコミットに入る。中身は既存の `product_candidates` の表にも写す
- 正本（`config/products.yaml`・products の表）には自動で入れない。承認しても台帳に記録するだけ。正本への登録は
  下の「候補の確認と正本への登録（Phase 28）」の手順で、人が1件ずつ行う
- Apple は購入の一覧から機種のページを見つけ、1回の実行で最大2機種のページを読む（間隔120秒。新しい機種が先）。正本の
  「機種 + 容量」と照合し、正本に無いものを確認待ち（PENDING_REVIEW）にする。色はまとめる
- TCG は新しい取得をしない。日程の無い告知・予約 / 先着 / 再販のタイトルは「告知・日程なし（要確認）」。日程は推測しない
  （画像の文字を読まない）。TCG は利益・今すぐ行動・通知に接続しない

## 候補の確認と正本への登録（Phase 28）

承認と登録は別のもの。承認（APPROVED）は「人が公式ページで、この候補は正しい商品だと確かめた」。登録（REGISTERED）は
「正本に入れた」。承認だけでは正本・DB の seed・買取の照合・公式の登録簿は変わらない。

```bash
# 1. 承認（確かめた証拠を --checked で記録。正本への登録には official_url が要る）
python3 -m src.cli approve-product-candidate --candidate-id <ID> --checked official_url --checked part_numbers \
    --checked capacity --checked official_price
# 2. 見込み（dry-run。既定。新しい product_id・正本の差分・監視への影響を表示。何も書かない）
python3 -m src.cli register-product-candidate --candidate-id <ID>
# 3. 登録（config/products.yaml に1件だけ書き、台帳を REGISTERED にする。commit / push はしない）
python3 -m src.cli register-product-candidate --candidate-id <ID> --confirm
# 4. 差分を見てから、表示された2つのファイルだけをコミットし、CI の実行中でないことを確かめて push
#    git push origin tcg-push:main
```

- 登録できるのは: 承認済み（公式ページで official_url・part_numbers・capacity・official_price を確かめた記録あり）・7日以内に公式で見た（STALE でない）・Apple 公式の候補（URL・
  日本向けの部品番号・機種と容量・色で変わらない1つの価格）・正本に重複なし（product_id・機種 + 容量・部品番号）。TCG の
  商品は既存の正本に入れない。JAN があれば JAN の重複も見る。1回のコマンドで1件だけ（一括の登録は無い）
- `--confirm` は手元の正本が main と同じで、手元の台帳が main の台帳と「この候補の記録（手元の承認）」だけ違うときに
  書く（承認を先に push しなくてよい。ほかの候補が違う・main でこの候補の価格や部品番号が変わった・main で却下 /
  登録済みになったときは止まる。`git checkout -- exports/discovery/product_candidates.json` と `git pull` の後に
  承認をやり直す）。承認と登録は1件ずつ続けて行う（2件を手元で承認してから1件目を登録しようとすると、もう1件の違いで
  止まる）。書き込みは確かめてから一時
  ファイル経由で置き換える（途中で失敗しても正本は元のまま）
- product_id は既存の規則（`prod_iphone17pm_256`・TB は `prod_iphoneduo_1tb`）。name は「機種 容量 SIMフリー」、
  model_number は空（色ごとに部品番号が違うので、部品番号の組を `part_numbers` に持つ）。keywords の先頭は容量つきの名前・
  部品番号は後ろ（検索用）。retail_price は発見した公式の価格を設定値の参考価格として入れる（`price_observed_on` が公式で
  見た日）。公式直販価格の確定（`official_registry` の証拠）・在庫・買取の取得の対象は登録しない（人が確かめて別に足す）
- 登録した商品は、買取・販売の観測が無いうちは利益・今すぐ行動・通知に出ない。新商品の登録を理由に通知しない
- 次回の発見は、その「機種 + 容量」を正本と一致として扱い、新しい候補を作らない（台帳は REGISTERED のまま）
- 取り消すとき: コミット前は `git checkout -- config/products.yaml exports/discovery/product_candidates.json`。
  コミット後は正本（`config/products.yaml`）のその1件の差分だけを戻してコミットする（台帳は CI の生成で変わるので
  `git revert` すると衝突しやすい。台帳は戻さない）。次の `discover` が、機種のページを読むかに依らず、正本に無い
  登録済みの候補を確認待ち（`registered_not_in_canonical`）に戻す。それまでの間は deploy-check #863 の対応の項目が
  warning になる（CI は止めない）
PCO の告知を発見エンジンが見つけられなかったとき（メーカーの一覧に載らない回）と、1つの告知に複数の商品が載るとき:

```bash
# 1. 公式の個別告知を台帳に追加（既定は dry-run。--confirm で exports/discovery/event_candidates.json に書く）
python3 -m src.cli add-event-candidate --url "https://www.pokemoncenter-online.com/news/?id=<ID>" --title "<告知のタイトル>"
# 2. 公式ページで日程・商品を確かめて承認（既存）
python3 -m src.cli approve-event-candidate --candidate-id <ID> --checked schedule --checked official_url
# 3. 登録案（JSON）を作り、全商品をまとめて確かめる（dry-run）→ 確定
python3 -m src.cli register-event-candidate --candidate-id <ID> --spec 登録案.json --official-page-checked
python3 -m src.cli register-event-candidate --candidate-id <ID> --spec 登録案.json --official-page-checked --confirm
```

- `add-event-candidate` の対象は `https://www.pokemoncenter-online.com/news/?id=<ID>`（日付 8 桁。同じ日の2件目は `_2`）だけ。
  入れるのは URL とタイトルだけで、状態は `ANNOUNCEMENT_REVIEW_REQUIRED`。日程の補完・自動承認・CSV への登録はしない。
  ID は発見エンジンと同じ式なので、同じ告知を後から発見しても別の候補にならない。台帳にある告知は何も変えない
  （承認・却下・登録の状態を上書きしない）
- `--spec` は `{"items": [{...}, ...]}` か配列。1商品ごとに `product` / `start` / `end` が必須。任意の列は
  `winner_announcement_at` `purchase_start` `purchase_end`（`+09:00` つきの ISO8601）／`shipping_period` `retail_price`
  `eligibility` `payment_method_requirement` `entry_url`（公式の URL だけ）`retailer_name`／`membership_required`
  `app_required` `identity_verification_required` `purchase_history_required`（`true` / `false`）。
  **公式ページで確かめられなかった値は書かない（空のまま）**。全件を検証してから1回で書き、1件でも誤りがあれば
  どの商品も書かない。同じ告知・同じ受付開始でも商品が違えば別の抽選（同じ商品は、同じ告知なら開始が違っても重複）。
  登録後も候補は `REGISTERED` のまま、同じ告知の別の商品を後から足せる（`registered_ids` に全件を残す。
  `registered_id` は最初の登録のまま）
- CSV から登録した商品の行を外したとき（`discover` の照らし合わせ。商品ごと）: 一部だけ外れたら、候補は `REGISTERED` のまま、
  外れた商品の登録 ID だけを `registered_ids` から取り除く（残りの商品は変えない。外した商品は同じ候補からもう一度登録できる）。
  すべて外れたら確認待ち（`ANNOUNCEMENT_REVIEW_REQUIRED`）に戻して登録の記録を消す（承認し直してから登録する）。
  開始日時を直しただけでは外れない。従来の形（店|URL|開始）の登録 ID は、店と URL の行が1つでも残る間は維持する。
  CSV が読めないときは何もしない
- 応募枠・支払い条件の記録先（現行 CLI の `--product` `--start` `--end` だけでは入れられない項目）:

| 公式ページの情報 | CSV の列 | 記録する段階 |
|---|---|---|
| 応募枠の違い（本人認証済み枠・本人未認証枠など）・応募資格・当選しやすさの違い | `eligibility`（枠ごとに書き分ける） | 登録案（JSON）を作るとき。承認の前に公式ページで確認する |
| 枠ごとの支払い方法（クレジットカード・コンビニ決済など） | `payment_method_requirement`（枠ごとに書く） | 同上 |
| 本人認証が必須か | `identity_verification_required`（枠で違うときは空のまま。`eligibility` に書く） | 同上 |
| 会員登録・アプリ・購入履歴の要否 | `membership_required` `app_required` `purchase_history_required` | 公式に明記があるときだけ |
| 結果発表・注文（購入）期間・お届け時期・価格 | `winner_announcement_at` `purchase_start` `purchase_end` `shipping_period` `retail_price` | 画像の表だけに書かれていれば、担当者が画像を見て転記する（AI が読んだ値を使わない） |
| 公式確認の時刻・確認者 | `verified_at`（登録した時刻）・`verified_by`・`human_confirmed`（`--official-page-checked` で true） | `--confirm` のとき自動 |

- 正式なイベント（MATCHED_EVENT。自動で集めた抽選）は承認・登録しない（手動の CSV に重ねない）
- STALE の候補は承認・登録できない（公式で見つけ直されて確認待ちに戻ってから）。却下（REJECTED）は理由とともに残り、
  見つけ直しても確認待ちに戻らない（取り消すときは承認し直す）

TCG の告知（日程の無い告知）:

```bash
python3 -m src.cli approve-event-candidate --candidate-id <ID> --checked schedule --checked official_url
python3 -m src.cli register-event-candidate --candidate-id <ID> --product "<公式ページの商品名>" \
    --start 2026-10-20T12:00:00+09:00 --end 2026-10-23T16:59:00+09:00 --official-page-checked   # dry-run
# 同じコマンドに --confirm で data/tcg_verified_lotteries.csv に1行（human_confirmed=true）
python3 -m src.cli reject-event-candidate --candidate-id <ID> --reason obsolete
```

- 日程は運営者が公式ページで確かめた値だけ（`+09:00` つきの ISO8601。推測しない・画像の文字を AI が読んだ値を
  使わない）。終わった日程・1年より先の日程は登録しない。
  抽選・予約だけ（先着・再販は CSV の種類に無いので登録しない）。受付中かどうかは日程と今の時刻から決まる（登録で受付中に
  しない）。同じ店・同じ開始で、同じ URL か正規化した商品名が同じ抽選（手で確認した CSV・自動で集めた抽選）は重ねない。
  登録した行は公式確認済み（human_confirmed=true）として LP の抽選の表示・抽選の通知の候補に入る（外部には送信しない）
- 登録した告知の照らし合わせは「店|URL」で行う（延期で開始日時を直しても確認待ちに戻らない）。同じ告知の URL で複数の
  商品を登録したときは、1行を外しても台帳は登録済みのまま（外すときは台帳の候補も確かめる）
- CI の生成コミットが取り込みで衝突したとき、発見の台帳（人の判断が入る）は CI の側で上書きせずに止める。CI の実行中に
  台帳・正本を push しない
- 運営者向けの画面「新商品・新しいイベントの発見」は見るだけ（登録のボタンは無い）。確認待ち・承認済み・登録済み・却下・
  STALE の件数と、上の手順を表示する

## 登録した商品の公式直販価格と買取（Phase 29）

登録（Phase 28）は正本に入れるだけで、公式直販価格・買取・利益は付かない（設定値の参考価格・未取得・未算出）。利益の判定に
つなぐには、商品ごとに次を人が確かめて足す（1件ずつ。詳細は `internal/audits/PHASE_29_ACTIVATION.md`）。

- 公式直販価格: 公式の購入ページで、正本の part_numbers の全色が同じ価格であることを確かめ（取得の共通の作法で1回取得するか
  ブラウザで確認）、`src/market/official_registry.py` の VERIFIED_URLS・IDENTITY_EVIDENCE（色違いの部品番号の組）・
  OFFICIAL_DIRECT_OFFERS（在庫は UNKNOWN）に確認日つきで入れる。`scripts/recheck_official.py` の RECHECK_TARGETS にも入れる
  （価格が変われば changed で確定に使わない・14日で古くなる）
- 買取: 既存の買取商店の一覧で、行ごとに機種・容量・SIMフリー・部品番号まで照合できるときだけ
  `src/collectors/buyback_kaitori_shouten.py` の PRODUCT_URLS・ROW_RULES（parts・color_policy=min）と
  `scripts/update_buyback_prices.py` の TARGET_PRODUCTS に入れる（KEEP_PREVIOUS_ON_FAILURE には入れない）
- 利益は既存の計算のまま。売値が安ければ no_profit、在庫が不明なら今すぐ行動できない。deploy-check #864 が検査する

## 候補の優先順位（Phase 30）

```bash
python3 -m src.cli rank-product-candidates                     # 取得なし（買取は UNKNOWN のまま点を付ける）
python3 -m src.cli rank-product-candidates --fetch-buyback     # 買取商店のまとめ1回 + 上位の機種の価格表1回
```

- 点は決まった計算式（`src/discovery/priority.py`。内訳は `internal/audits/PHASE_30_PRIORITY.md`）。売値は取得した実際の
  行だけ（他の容量・予想の価格で埋めない）。色で価格が違えば最も低い色。全色がそろわなければ差を出さない
- 結果は `exports/discovery/priority.json`（取得したときだけ書く）。運営者向けの「候補の確認の順番」に出す（顧客向けの利益では
  ない・作成から7日で表を隠す）ために、人が差分の各候補の buyback_rows（店の行・価格・商品ページ）を確かめてコミットする。
  CI では作らない。同じ取得元へは前回の取得から 90秒以内（ブロックの後は24時間）は取得しない
- 登録は上の承認 → 見込み → 登録の手順で1件ずつ（優先順位は登録しない）。登録した後の公式直販価格と買取は「登録した商品の
  公式直販価格と買取（Phase 29）」の手順

## 利益の式・買取の比較の基準・運営者向けの劣化アラート（Production Integrity 是正）

- **利益の式は1つ**: `src/market/profit_formula.py`（費用 = 買取店への発送 + 振込手数料 + 移動・持ち込み + 保険 + 購入送料。購入送料が
  分からなければ載せない）。案件のスキャナー・候補の優先順位・順位レポート・健康度が同じ式・同じ関門
  （`confirmed_official_to_buyback`: 確認済みの公式価格・確定の売値・送料が分かる）を使う。順位レポートに固定の費用を持たない。
  載せなかった商品は `exports/ranking_report/latest.json` の `ineligible_items` に理由つきで残る
- **買取の「前回との比較」の基準**: `exports/collector_report/price_baseline.json`（`src/collectors/price_baseline.py`。
  直近の正常な自動取得の値・14日以内。手入力 / 取得失敗 / 隔離した行は入れない。CI が commit する）。基準が無い組（初めての観測）は
  前回比を出さない。前回比 ±20% は警告だけで隔離の理由にしない。手入力の CSV（`data/manual_buyback_prices.csv`）は基準にしない
- **カテゴリ共通の価格の上限**（GENRE_PRICE_RANGES）は目安で、単独の店の値は採用しない: 上限を超える値は、その行が商品ページの URL
  （`/detail/<番号>` など、マーカーの直後が識別の番号）・照合済み・信頼度 high / medium と自動取得が明示・公式の 1.5 倍以内で、別の店の行（ホストも URL も別）が
  同水準（±10%）かつ同じ条件のときだけ採用（`above_genre_max_corroborated`。劣化アラートの price_adopted_over_ceiling に出る）。
  店のトップ・一覧ページの根・複製は裏付けにならない。1つでも欠ければ隔離（要確認）。3 倍以上・ゲーム機のスマホ価格帯・容量の逆転・
  下限未満は、裏付けがあっても隔離
- **公式の再確認**: `scripts/recheck_official.py` の `RECHECK_PAGE`（購入ページとは別に、価格を読むページ）。PS5 Pro は Sony Store の
  商品ページ（購入ページ `_purchase` は在庫が無い間 E_NOTFOUND へ移る）、Switch 2 は任天堂の商品ラインナップ（My Nintendo Store は
  待機室へ移るので取らない・回避しない）。結果の `url` は記録（`VERIFIED_URLS`）の URL のまま、読んだページは `fetched_url`・何を確認したかは `verified_by`
  （Switch 2 は `msrp_lineup` = 希望小売価格だけ。購入ページ・在庫は未確認なので、価格の変化の検知には使うが確認日は進めない。
  人がブラウザで確認したときだけ延びる）
- **運営者向けの劣化アラート**（商品の通知とは完全に別。外部へ送らない）:

```bash
python3 scripts/operator_health_alert.py            # exports/ops/health_alert.json・health_alert_state.json を書く
python3 scripts/operator_health_alert.py --dry-run  # 書かずに注記だけ見る
```

  必須の店の連続失敗（既知のブロックは WARNING・予想外の理由は HIGH）・今日から取れなくなった必須の店・必須の店の失敗率・品質ゲート・
  公式の確認の期限（3日以内）・公式の再確認の連続失敗（3日 = WARNING・7日 = HIGH）。新しい・重くなった・復旧のときだけ CI の注記と
  Step Summary に出す（同じ異常は出し直さない）。管理画面の取得状況の先頭にも出る。CI では Collector quality gate の直後
- **失敗の数え方**（`collector_report/latest.json` の `counters`・`counter_definitions`）: `rows_failed`・`quality_rejected`・
  `rows_skipped`・`sources_failed`・`requests_failed` は別の指標。品質ゲートの「取得失敗率」は (rows_failed + quality_rejected) ÷ rows_total
- **定時の実行**: cron は 12:17 JST（UTC 03:17）。毎時 0 分は GitHub Actions が混み、毎日 4〜7 時間遅れて始まっていた。頻度は上げない

## 調査候補・TCG の取得元の分類（Market Research Foundation）

- 調査候補（`src/research/candidates.py`）は**確定の利益ではない**。確定の判定（`opportunity.eligibility`）で外れた商品のうち、
  生の価格差（売値 − 買値）がある商品を、足りないもの（公式の価格が未確認・売値が古い・店のトップの URL・照合が未了・
  費用不明…）つきで残す。**個別の候補は公開しない**: `.private/research/`（`.gitignore` 済み・commit しない。latest.json・台帳 state.json・
  買取の一覧 buyback_catalog.json）。公開してよい集計（件数・理由別・ジャンル別・網羅性）だけ `exports/research/summary.json`。
  台帳は、Secrets の `RESEARCH_LEDGER_KEY` があるときだけ暗号化して Actions のキャッシュで引き継ぐ（無ければ毎回新しく作る）。管理画面は公開サイトに埋め込まれる（誰でも開ける）ので集計だけを出す。元になる観測は既存の公開の成果物に含まれる。顧客の画面・LP・商品の通知には出さない（deploy-check #871）
- 買取商店の一覧から、正本に無い商品を逆引きする（JAN・部品番号だけで照合。名前だけでは正本にしない）。登録は既存の
  「候補の確認と正本への登録（Phase 28）」の手順で人が行う
- TCG の取得元は `source_class` で分類する（WORKING / IMPLEMENTED_BUT_BLOCKED / ACCESSIBLE_UNIMPLEMENTED / UNREACHABLE /
  UNSUPPORTED）。遮断された取得元は回避しない。監視していない売り場の候補は `config/tcg_source_candidates.yaml`（未確認。
  実装の前に robots・規約・公開ページを確認する）。定価の台帳は `exports/tcg/msrp.json`（パック価格から BOX の価格は作らない）
- 設計の全体と残りは `internal/audits/MARKET_RESEARCH_FOUNDATION.md`

## Coverage Wave 1（調査候補の網羅性・TCG の取得元）

- 台帳の状態（`ledger_state`）: NOT_AVAILABLE（鍵なし・保持の手段なし）/ NEW_THIS_RUN / REUSED_WITHIN_RUN（同じ実行の再生成）/ RESTORED_FROM_PREVIOUS_RUN / CORRUPT。
  初めて見た日（first_seen）が実行をまたいで意味を持つのは RESTORED_FROM_PREVIOUS_RUN のときだけ（`first_seen_scope`）
- 隔離された買取価格（上限超え。急変は収集側が rejected にしないため対象外）は、調査候補（HIGH_PRIORITY_RESEARCH）として残す。確定にはしない・ジャンルの上限は自動で引き上げない
- TCG の取得元: カードラボ（`src/collectors/tcg/lottery/clabo.py`。店舗ブログの抽選。応募は店舗の X で `entry_url` は空）。
  受付中が 0 件でも市場に無いとは断定しない（`announcement_funnel`・`zero_active_interpretation`）
- 公開成果物の商品単位データの一覧: `python scripts/inventory_public_raw_data.py --write`（削除・変更はしない）

## Coverage Wave 2（買取起点の選別・小売の価格の照会・TCG の取得元）

- 買取起点の候補: `src/research/triage.py` が HIGH / MEDIUM / LOW / REJECTED に分け、上位 50 件の待ち行列を作る（決まった規則だけ。
  AI の予測価格は使わない）。公開してよいのは件数だけ（`buyback_triage`・`buyback_first.top_queue` など）
- 小売の価格の照会: 定時の CI の「Research retail lookup」step が `python scripts/research_retail_lookup.py` を実行
  （取得は `scripts/recheck_official._fetch` の polite 経由だけ。結果は `.private/research/retail_lookups.json`。標準出力は件数だけ）。
  取得器は `src/research/retail_lookup.py`（`ADAPTERS`）。**JAN・型番・部品番号の完全一致だけ**で結び付け、販売終了の価格は仕入れ値にしない。
  記録の生成時刻・各結果の取得時刻が 36 時間以内のときだけ `build()` が使う
- 取得器を足すとき: `RetailAdapter` を継承し、`parse_index`（一覧を取る型）か `item_url` / `parse_item`（商品ごとの型。`MAX_ITEMS` で上限）を実装する。
  robots・規約・ページ構造を取得日つきで確認してから。403・遮断は回避しない
- TCG の取得元: ホビーステーション（`src/collectors/tcg/lottery/hbst.py`。公式お知らせの抽選告知。応募は外部で `entry_url` は空）。
  一覧のカードを 1 件も読めない取得元は `structure_changed_pages` で PARSER_DEGRADED（DEGRADED）になる
- 設計の全体と残りは `internal/audits/COVERAGE_WAVE2.md`

## Coverage Wave 3（仕入れ価格の発見・TCG の質）

- 仕入れ値の証拠: `retail_lookup.price_evidence`。**ポイント・キャッシュバックは現金から引かない**（別の項目）。クーポン・キャンペーン・会員限定・数量限定の値引きは
  現金の仕入れ値に使わない（通常の価格が分かればそれを使う。分からなければ高優先にしない）。誰でも即時の値引きだけ反映する
- 取得器を足すとき: `source_type`（OFFICIAL_DIRECT / AUTHORIZED_RETAILER / LARGE_RETAILER / EC_RETAILER / OUTLET / SECONDARY_NEW）を決め、一覧の行に
  `price`・`regular_price`・`immediate_discount`・`required_coupon`・`points`・`campaign_conditions` を分けて入れる。JAN・部品番号の完全一致だけで結び付ける
- Canon: `config/canon_codes.yaml`（JAN ↔ 商品コード。公式の製品ページで確かめた行だけ・許可リスト方式）。行を足すときは公式の製品ページの「JANコード」「商品コード」を根拠にする
- TCG の取得元: キッズリパブリック（`kidsrepublic.py`）・福福トレカ（`fukufuku.py`）。取りこぼしは `detail_candidates` / `detail_fetched` / `skipped_due_to_limit` / `skipped_ended`
- 受付中イベントの質・優先順位・検知の許容: `src/tcg/event_quality.py`（初めて見た時刻を保持していないので `first_seen_available = false`）
- 設計の全体と残りは `internal/audits/COVERAGE_WAVE3.md`

## Coverage Wave 4（公平な取得枠・Apple の同一性）

- 小売の照会の取得枠: `retail_lookup.allocate_budget`（`HTTP_BUDGET = 24`・`ITEM_MIN = 3`）。商品ごとにページを取る取得器は**全候補から**点の高い順に選ぶ。取得器を足すときは
  `MAX_ITEMS`（上限）と `item_key`（型番・JAN → キー）を決める。最低枠は全ブランドに 1 件ずつ → 最低枠まで → 余りを点の高い順
- Apple: 部品番号の完全一致 + 容量・世代の一致で `IDENTITY_CONFIRMED`。食い違えば `IDENTITY_MISMATCH`。JAN は一次根拠が無いので追加しない
- ソフマップ: `config/sofmap_products.yaml`（人が詳細ページで確かめた JAN ↔ sku だけ）。検索・一覧は使わない
- 仕入れ元 API（Yahoo!ショッピング `YAHOO_SHOPPING_APP_ID`・楽天 `RAKUTEN_APP_ID`）: 鍵が無ければ PENDING_USER_CONFIGURATION。鍵を設定しても実装は未（`READY_NOT_IMPLEMENTED`）
- TCG の取得枠: `src/tcg/lottery/budget.py`（総数 40・最低 4・枠の小さい取得元から先）。取得元の状態は `health_flags`（LIST_OK / DETAIL_OK / BLOCKED / PARSER_DEGRADED / TRUNCATED）
- 麦わらストア: `src/collectors/tcg/lottery/mugiwara.py`。クラウド IP から遮断されたら WORKING に数えない
- 変異テスト: `python3 scripts/mutation_wave4.py`（Wave 2・3 も同様）
- 設計の全体と残りは `internal/audits/COVERAGE_WAVE4.md`

## Coverage Wave 7c-1（証拠不足の原因の分類と価格の種類）

- 公式の価格が確認できない原因: `src/research/evidence_gap.py` の `official_gap_cause`（決まった順: 販売終了 SALE_ENDED → 取得元が未登録（URL なし）SOURCE_NOT_IMPLEMENTED → 同一性が確認できない IDENTITY_NOT_MATCHED → 確認済み（不足ではない）→ 遮断 SOURCE_BLOCKED（回避しない）→ ページの変更 PAGE_CHANGED → 確認が古い VERIFICATION_STALE → 設定値だけ CONFIGURED_PRICE_ONLY → 価格を読めていない PRICE_NOT_FOUND → 不明 UNKNOWN_CAUSE）。調査候補の非公開の行に `official_gap`。公開は原因ごとの件数（`official_gap_counts`）だけ
- 原因の入力は実際の記録から作る（`official_signals`。通信しない・推測しない）: 公式の再確認の記録（`exports/official_recheck/latest.json`。36 時間以内のものだけ。blocked と、遮断・到達不能の理由の failed（`polite.CUTOFF_IMMEDIATE`・timeout・connection_error・5xx など）→ SOURCE_BLOCKED、ページ側の理由（404・移動・空のページ・価格を読めない）や未知・理由なしの failed → PAGE_CHANGED（遮断と断定しない）、sale_ended → SALE_ENDED（**原因の分類だけ**。候補の買い側の経路は取得元の設定の販売終了 `official_not_sold` だけが変える）、changed → PRICE_CHANGED、unchanged（型番・価格が一致）→ RECHECK_MATCHED（昨夜の再確認で一致 = 公式の確認のやり直しではなく、人が確かめて記録を更新する。自動では確認日を更新しない方針は変えない。同一性・失敗・価格の変化・遮断が先）。公式の登録簿の販売終了（DISCONTINUED）も分類専用の旗（`registry_sale_ended`）で SALE_ENDED にする（販売終了の商品に公式ページの登録を促さない）。どの版かが決まっていない商品（曖昧・判断待ち）は、公式ページの登録より先に同一性の確認。記録の URL は、根拠のページがあることを示す分類専用の `gap_url`（再確認の記録の URL と、公式の登録簿の確認済み URL `VERIFIED_URLS`。取得元の設定の `url` には触らない。候補の買い側の URL・送料の判定に影響させない。https・ASCII・ホストあり・認証情報なし・IP リテラル風でないものだけ）と、公式の登録簿の同一性の判断（`official_registry.identity_state`。一部だけ・曖昧・判断待ち → 同一性が確認できない）。生成側（`daily_lp_generator`）が `official_meta` に流し込む
- 作業キューの次の行動は原因に合わせる: **公式が売っていない（SALE_ENDED / OFFICIAL_NOT_SOLD）商品は、公式の価格が存在しないので VERIFY_OFFICIAL_PRICE でなく VERIFY_RETAIL_PRICE**（小売の価格で仕入れ値を確かめる）。取得元が遮断されている場合は回避せず、人が公式ページで確認する（VERIFY_OFFICIAL_PRICE）。取得元が未登録（URL なし）は REGISTER_OFFICIAL_SOURCE（まず公式の商品ページを登録）、同一性が確認できないものは VERIFY_IDENTITY
- 価格の種類: `retail_lookup.price_evidence` が `price_type`（REGULAR / SALE / COUPON / MEMBERSHIP / CONDITIONAL / UNKNOWN）・`confirmable`・`reference_types`（POINTS / CASHBACK）を返す。**確定の仕入れ値に使えるのは、条件なしで全員が再現できる現金の価格（REGULAR と、条件なしの即時値引き SALE）だけ**。ポイント・キャッシュバックは現金から引かず参考として別に残す。クーポン・会員限定・キャンペーン・数量限定は条件つき（確定に使わない・高優先にしない）。公開は件数だけ（`price_type_counts`）
- 変異テスト: `python3 scripts/mutation_wave7c.py`（追跡ファイルを書き換える。他のセッションが編集していないときだけ）。deploy-check #880

## Coverage Wave 7b（運営者向けの作業キュー）

- 作業キュー: `src/research/operator_queue.py`。**今日、人が何を確認すべきか**を最大 10 件に絞る（正本の商品の調査候補・買取起点の未登録商品・TCG の受付中イベント）。**運営者向けだけ**で、確定の利益・actionable・顧客向けの画面・商品の通知には影響しない（確定・通知の部品を import しない。順位が高くても確定ではない）
- 区分（決まった規則・AI の価格予測は使わない）: URGENT = 価格差が 500 円以上・同一性が確か・売値が新しい・足りない証拠が 1〜2 個（配送料・在庫・裏付けだけ）／HIGH = 利益の可能性はあるが公式の確認・正本の登録・同一性の一部が残る／MEDIUM = 価格差は弱いが信号（新型・急騰・TCG の受付中）がある／LOW = 古い・店のトップ・同一性が弱い・誤価格の疑い。TCG は受付中で締切が**時刻つき 24 時間以内かつ商品の同一性が確か**なときだけ URGENT（日付だけ・不明は大きく加点しない）。キューの中の TCG は、URGENT / HIGH のものを最低 2 件確保し（商品の HIGH に全部押し出されない）、最大 4 件（他の候補が足りないときだけ残りの枠を埋める。LOW の「待つだけ」の商品の行には負けない）。収集が失敗して前回のデータが残った日・健全でない取得元の TCG は LOW + 「新しい情報を待つ」。URGENT は締切が近い順に並ぶ。同じ小売・商品のイベントは 1 件にまとめ、応募の URL・同一性・定価との結び付きは全店舗で見る
- 古い候補（売値・買値が古い・観測が 72 時間より古い・**観測時刻が空・読めない・時計より先**）は LOW + 「新しい価格を待つ」。今回見えなかった候補（STALE）はキューに入れず件数だけ。隔離された価格（上限超え・裏付け不足・急変）は順位を上げてよいが確定には使わない。買取の急騰の加点は `momentum_usable`（新しい・同一性が確か・隔離されていない・3% 以上かつ 500 円以上）だけ
- 次の行動: 足りない証拠から決まった優先順で 1 つ（全部も残す）。商品 = VERIFY_OFFICIAL_PRICE / VERIFY_RETAIL_PRICE / VERIFY_BUYBACK / VERIFY_SHIPPING / VERIFY_STOCK / VERIFY_IDENTITY / FIND_CORROBORATING_SOURCE / REGISTER_CANONICAL_PRODUCT / WAIT_FOR_FRESH_PRICE。TCG = VERIFY_PRODUCT_IDENTITY / VERIFY_APPLICATION_URL / VERIFY_MSRP / VERIFY_DEADLINE / VERIFY_ELIGIBILITY（SNS・アプリ・店頭・会員の経路は、公式ドメインに応募ページが無いので URL の確認でなく条件の確認）
- 順位の鍵: 区分 → 点 → 価格差 → 観測の新しさ → 候補の ID（同じ入力なら同じ順位）。運営者が証拠を確認すると、次回の run で足りない証拠が減り、順位と次の行動が再計算される（状態は持たない）
- 出力: 個別のキューは `.private/research/operator_queue.json`（非公開・git 追跡しない）。公開は件数だけ（`exports/research/summary.json` の `operator_queue_counts`・`operator_queue_next_actions`）。管理画面は「今日確認すべき候補 N件」の件数だけ。変異テスト: `python3 scripts/mutation_wave7b.py`（追跡ファイルを書き換える。他のセッションが編集していないときだけ）。deploy-check #879

## Coverage Wave 7a（TCG の応募先と完成度）

- 応募先の分類: `src/tcg/action_url.py`。**告知の URL（`source_url`）だけでは応募できると扱わない**。応募の URL（`application_url`）は、**公式の情報元（`source_type`）で、取得元の公式ドメイン（登録簿の `official_url` / `lottery_url` のホスト。サブドメインは可。告知の一覧 `news_url` のホストは含めない）にある、出来事固有の https の `entry_url`** だけ。曖昧なら `application_url = null`・actionable = false
  - 検証は許可リスト方式の `safe_https`（https 以外・空白・制御文字・Unicode の不可視文字・バックスラッシュ・`@`・443 以外のポート・ASCII 以外や不正な形式のホスト・IP リテラル・punycode・`%2e` `%2f` などの符号化・ルートより上の `..` を拒否。文字を削って通さない）。正規化: ホストの小文字・既定ポート・dot segment・符号化（RFC 3986）・fragment（パスの大文字小文字は変えない。連続スラッシュは畳まず拒否する）
  - 告知ページ・一覧・トップは、query・大文字小文字・`..`・`index.html` を足しても応募の URL にしない（`_ident` の比較）。お知らせ・キャンペーン系のパスと、出来事固有でない URL（`detection_delay.specific_url`）も不可
  - 応募の URL として認めるパスは、取得元ごとの明示の許可表 `APPLICATION_PATH_RULES`（今は GEO の `draw.geo-online.co.jp/lottery/<ASCII の数字>` だけ。**形は暫定で、人が実際の応募ページで確認していない**）。ホストは完全一致・query は捨てる。公式ドメインというだけでは通らない（商品ページ・記事・店舗ページ）。会員ログインが必要な福福トレカ・形を確認していないポケモンセンターなどは表に入れない。新しい取得元は、人が公式ページを確認し、取得日つきで表に足す。取得元は大文字・空白をそろえて引く。告知の URL が、あるのに安全に読めない（http・大文字のスキーム・ポート・全角など）ときは、同じページかを判定できないので応募の URL を確定しない
  - 外部フォーム（LivePocket など）は `EXTERNAL_FORM_RULES`（取得元 → (許可ホスト, パスの形)。今は `livepocket.jp/e/<id>`）に明示した組み合わせだけ `external_entry_url`（非公開）にする。`application_url` にはしない。別の取得元のホストの横流用・一般のフォーム・`/login` や主催者ページは認めない。LivePocket は誰でも主催者になれるので、同じホストの別主催者のフォームは URL だけでは区別できない（運営者向けの件数にとどめ、行動の通知には使わない）
  - 検証の追加: `;`（パスのパラメータ）・連続スラッシュ・query / path に埋め込んだ別の URL・`%25`（二重符号化）・非 ASCII を拒否。符号化は RFC 3986 の正規化（`%61` と `a` は同じ）。告知との同一性はホストの `www.` の有無も無視する
  - 「行動の URL N件」（`tcg_event_quality.with_action_url`）は、検証した応募の URL だけを数える（購入の URL・告知の URL は含めない）。旧来の CSV 経路（`scripts/update_alerts.py`。取得元の公式ドメインの表を持たない）は、URL を `safe_https` で検証し（読めなければ空。query は商品・検索語を特定するので残す。fragment は捨てる）、告知と別の応募フォームを「応募先の候補を確認（公式ドメイン未照合）」と断定せずに示す（query は商品・検索語を特定するので残す。`//` を含む query は使わない）。フォームが読めない・告知と同じ URL なら告知ページとして「告知ページを確認」、どちらも読めなければ URL もラベルも空。`tcg_external_entry_form` は「検証済みフォームの数」ではなく「応募の経路が外部フォームの件数」
  - 告知の URL と同じ URL は、告知が応募も兼ねると確認できた取得元（`SELF_APPLICATION_SOURCES`。今は空）だけ応募の URL にできる。プレミアムバンダイの商品ページ（`entry_url` = 告知）は未確認なので入れていない（人が応募ページか確認してから）
- 応募の経路: WEB_OFFICIAL_FORM / EXTERNAL_FORM / APP / SNS / MEMBER_LOGIN / STORE_COUNTER / UNKNOWN。取得元ごとの経路は登録簿の取得日つきの調査（`SOURCE_CHANNEL`）。調べていない取得元は UNKNOWN（推測しない）。要件（会員・アプリ・購入履歴・本人確認・店頭受取・SNS）は明記があるものだけ
- 完成度（内部向け）: complete（7 項目と応募の URL がそろい、日程の矛盾・商品の曖昧さが無い）/ partial / review_required（日程の矛盾・商品の同一性が曖昧）。actionable は complete だけ。顧客向けの確定表現には使わない
- 定価との結び付き: 商品 ID の完全一致 + TCG の種類の一致 + 仮の商品でない。名前の近さでは結ばない（`tcg_msrp_link_rejected` に食い違いの件数）
- 公開の集計は件数だけ（`tcg_profit_dense`）。個別の URL・店舗・要件は `.private`。変異テスト: `python3 scripts/mutation_wave7a.py`（追跡ファイルを書き換える。他のセッションが編集していないときだけ）。deploy-check #878
- **実データの制約**: 受付中の主な取得元（カードラボ）の応募は SNS のフォロー＆リポストで、公式ドメインの応募ページが無い。応募の URL が確認できるイベントは、手動で公式ページを確認して `entry_url` を登録したものだけ

## Coverage Wave 6（台帳をまたぐ信号と TCG 収集の高速化）

- 台帳: `RESEARCH_LEDGER_KEY`（32 文字以上）を設定すると、暗号化した台帳を次の run に引き継ぐ。**設定はユーザーが行う**: `gh secret set RESEARCH_LEDGER_KEY`（値はチャット・ファイルに残さない）。設定後の 2 回目の run から、買取の勢い・first_seen・検知の遅れが実測できる
- 買取の勢い: `signals.momentum()`（NEW_OBSERVATION / NOT_COMPARABLE / STALE_BASELINE / SAME_OBSERVATION。3% かつ 500 円以上で RISING・隔離された価格は参考のみ）。次回の基準は正常な価格だけ
- 検知の遅れ: `src/tcg/detection_delay.py`（台帳を使い始めた後に初めて現れたイベントだけ。公開日時が無い・日付だけ（00:00:00 を含む）なら UNKNOWN）。
  **測れるのは、その取得元を前回観測した後に公開され、今回初めて見えたイベントだけ**（実行間隔以内に見つけた新規）。前回の観測より前の公開・URL が無いイベント・手動のイベントは測らない（`previously_observable_excluded`・`identity_ambiguous`）。そのため遅れの中央値・最大は実際の検知力より良く出る。
  入力（`exports/tcg/lotteries.json` と `latest.json`）の `generated_at` が 6 時間より古い日（収集が失敗して前回の生成物が残った日）は台帳を進めない（`stale_input`）。台帳の `event_key_version` が違えば引き継がない
- TCG の収集: `src/collectors/tcg/runcache.py`（異なるドメインは並列・同じドメインは同時に 1 つ・60 秒以上の間隔・同時に通信する数の上限・同一 run の URL キャッシュ（メモリだけ））。指標は `exports/tcg/latest.json` の `collection_metrics`
- 変異テスト: `python3 scripts/mutation_wave6.py`（追跡ファイルを書き換える。他のセッションが編集していないときだけ）。deploy-check #877
- 設計の全体と残りは `internal/audits/COVERAGE_WAVE6.md`

## Coverage Wave 5（利益が出やすい市場の優先度）

- シグナル: `src/research/signals.py`（発売からの経過・公式の根拠のある限定・供給の逼迫・買取の勢い・価格差が正）。**根拠が無ければ付けない**。点は並べ替えにだけ使い、確定・actionable にしない。
  発売日が無ければ UNKNOWN・在庫が不明は逼迫にしない・前回の観測が無ければ「上がった」と言わない・誤価格の疑いは 0 点
- 前回の買取の価格: `state.json` の `buyback_prices`（非公開）。`RESEARCH_LEDGER_KEY` を設定して台帳を引き継げた日（`RESTORED_FROM_PREVIOUS_RUN`）だけ比べる
- TCG: `src/tcg/profit_dense.py`（優先度・イベントの質 7 項目・定価の台帳との商品 ID の完全一致の結び付き・検知の間隔のシミュレーション。実装はしない・利益は計算しない）
- 取得: 小売の照会は取得器（ドメイン）ごとに並列（`retail_lookup._fetch_all`）・同一実行内の同じ URL は `RunFetchCache`（メモリだけ）。ドメインあたりの間隔は polite が守る
- 変異テスト: `python3 scripts/mutation_wave5.py`。deploy-check #876
- 設計の全体と残りは `internal/audits/COVERAGE_WAVE5.md`

## Wave 7e-1: 観測性（公式の状態・確認日時・実行の記録・台帳の公開集計）

- 公式の状態: `src/research/official_state.py`。全商品を 12 状態に分類し、公開は `exports/research/summary.json` の `official_state_counts`（状態別の件数・合計は `canonical_products`）だけ。個別は `.private/research/official_state.json`。
- 期限の正本は `normalized_prices.official_stale_days`（公式直販 14 日・それ以外 180 日）。`verification_status` の行に `original_verified_at`・`last_verified_at`・`last_recheck_at`・`last_recheck_result`・`stale_days`。
- 再確認の最終状態: 別のファイルは持たない。`exports/official_recheck/history.json` から毎回導出する（`official_registry.derive_last_state`）。保持は `official_registry.trim_recheck_history`: 通常の行は 35 日・最大 900 件、無効化の行（changed・sale_ended）は商品ごとに最新の 1 件を 195 日（期限 180 日 + 15 日。件数の上限に巻き込まない）。型番を確かめた一致の再確認だけが確認日を進める。無効化が確認日より新しいときは、その確認日を使わない（人が確かめ直す・同一性を確かめた一致で復帰）。履歴の項目・ファイルは増やさない（deploy-check #892）。
- 実行の記録: `python scripts/run_observability.py start|finish --lane daily` → `exports/ops/run_timing_daily.json`（`last_run_at`・`runtime_seconds`・`schedule_delay_seconds`・`trigger`・`lane` だけ。手動・再実行の遅れは null）。
- 台帳の公開集計: `ledger_restore_status`・`cross_run_restored`・`ledger_version`・`momentum_comparable`・`detection_delay_measured`・`detection_delay_unknown`。
- 検証: `python3 scripts/mutation_wave7e1.py`・deploy-check #881〜#889。

## Wave 7e-3（CI canary）

- 本番の定時（`daily_lp.yml`）とは別の `.github/workflows/ci_canary.yml`。**手動（`workflow_dispatch`）だけ**。`contents: read`・Secrets なし・commit も push もしない。push の trigger を有効にするのは、canary が成功した後に別途判断する。
- 実行: GitHub の Actions タブ、または `gh workflow run ci_canary.yml`。1 回の所要時間は pytest 全体（ローカルで約 4.5 分）＋依存のインストール。timeout 45 分。
- 中身: pip install の後に、Python（`scripts/ci_canary/netguard.py`）・Node（`node_netguard.js`）・Chrome（`chrome_wrapper.sh`）で外部通信を遮断・記録して pytest を通し、`scripts/ci_canary/verify.py` が合否を判定する（結果は Actions のジョブサマリーにも出る）。
- 失敗したときの読み方: ジョブサマリーの ❌ の行が原因。`python_external_requests_zero` は宛先のホストだけが出る（記録 JSON の `test` にテスト ID が入る）。`repository_mutation_zero` は想定外に変更されたファイル名が出る。
- 限界: tripwire であって sandbox ではない（ctypes・別のインタープリタ・Node の `child_process` などは見ない）。詳細は `internal/audits/COVERAGE_WAVE7E3.md`。
- 検証: `tests/test_wave7e3_ci_canary.py`（59 件＋Linux だけ 1 件）。

## 公式の再確認の診断ログ（Wave 7f）

- `python scripts/recheck_official.py` が出す `[公式の再確認] <商品>: failed …` の行のうち、**取得はできて parser が読めなかった行（reason が空）**だけ、末尾に固定形式の診断が付く: `diag=model_found:true price_candidates:1 stock_phrase_found:false matched_stock:none`。成功・遮断・取得の失敗（`（timeout）` など理由が付く行）には付かない。許可リスト: 真偽・非負の整数・固定の在庫語（入荷待ち・在庫切れ・在庫あり・販売終了・翌日出荷・当日出荷）・`none`。ページの文字列・URL は出さない。
- 読み方: `model_found:false` = ページに型番が無い／`price_candidates:0` = 型番の直後に価格が続かない／`price_candidates:2` 以上 = 価格が複数（決められない）／`price_candidates:1 stock_phrase_found:false` = 型番と価格はあるが既知の在庫・出荷の語が無い。`price_candidates` は型番の直後 30 文字以内の価格の数（解釈の注意: 価格が離れていると 0、別商品の価格が近いと過大）。Sony の parser だけ（他の取得元の `failed` には付かない）。
- **診断は判定に使わない・`history.json` / `latest.json` に入らない**。ページ上部の「現在、選択した商品が購入いただけません。」は Sony の共通表示で、販売状態の根拠にしない。
- 人が保存した（または fixture の）ページで診断を見るには: `python3 - <保存したページ> <<'PY'` で `scripts/recheck_official.py` を `importlib` で読み込み、`parse_sony_store(html, "<型番>")` の戻り値（`price_candidate_count` など）を表示する（ネットワークに出ない）。
- 検証: `tests/test_recheck_parser_diagnostics.py`（32 件）。

## 週次の市場リサーチ（暫定運用・2026-11-13〜）

API の契約・24 時間監視の前の、週 1 回の運用。AI（Web 調査）の結果は DISCOVERED まで。公開してよいのは、決定論的な検証を通ったものだけ。

```
# 1. Claude Code で Skill premium-market-research を実行（tcg / new-product / iphone / camera）。結果の JSON を
#    .private/research/weekly/<YYYY-MM-DD>/ に置く（git 管理外）: research_tcg.json・iphone_exp_*.json・research_iphone.json・research_camera.json など
# 2. 検証と取り込み（既定は書かない）
python3 -m src.research.weekly_import --dir .private/research/weekly/<日付>
python3 -m src.research.weekly_import --dir .private/research/weekly/<日付> --apply
# 3. 関連のテスト → commit（取り込みの実装・データ・文書は分ける）→ push
python3 -m pytest tests/test_weekly_import.py
```

- TCG の区分: VERIFIED（一次情報で商品・店・種別・日程を確認。運営者の証拠つきのドメインだけ）/ DUPLICATE_EXISTING（既存の収集が同じものを載せている）/ UNVERIFIED / FAILED_VERIFICATION / STALE。VERIFIED だけが `data/tcg_verified_lotteries.csv` へ入る。
- ソース別の結果: FOUND / CONFIRMED_NO_CURRENT_EVENT / NO_EVENT_FOUND（トップページだけなどの「見つからなかった」。「存在しない」ではない）/ BLOCKED / FAILED。必須ソースの調べられた割合が 80% 未満は RESEARCH_INCOMPLETE。
- iPhone: 出力は `exports/iphone_buyback/`（比較・履歴）。しきい値は `config/iphone_buyback.yaml`。公開ページは `docs/iphone-buyback.html`、カメラは `exports/camera_research/` と `docs/camera-research.html`（どちらも `build-public-lp` が作る。抽選の「受付中・終了」とページの古さの警告は、ページを作るたびに現在日時で決める）。
- 公開してはいけないもの: 集約サイト由来の個別の候補・原本を確認していない価格（`exports/research/` は集計の summary.json だけの規則。新しい出力ディレクトリにも同じ考え方を適用する）。
- 鮮度と実行可能価格（2026-11-14〜）: 「最高の実行可能買取」は **FRESH だけ**。STALE・UNKNOWN_FRESHNESS は「掲載の最高値」として表示するが利益計算に使わない（設定では許せない）。iPhone の identity（REGISTERED）は `config/products.yaml` の登録から決まる（未登録は参考。登録は上の「候補の確認と正本への登録」の手順）。
- 店舗ドメインの運営者の証拠（`STORE_PRIMARY_DOMAINS`）は、会社概要または特定商取引法表記に法人名と所在地があることが条件（`company_profile` / `tokusho`）。フッターの著作権表示・社名だけは根拠にしない。
- 網羅度の見方: `coverage_pct`（読めた割合。80% が目標）と `accounted_pct`（読めなかった理由・代替の経路・代替で分かったことを記録した割合）は別。後者を前者の代わりに報告しない。
- **iPhone の購入可否・状態・イベント（2026-11-17〜）**
  - Apple の購入可否は `python3 -m src.collectors.official.apple_buyability --dir <調査フォルダ> [--apply]`（Apple 機種ページの部品番号・価格と、機種ページ自身が使う公開の購入可否 API `buyability-message` を polite 取得。ログイン・カートの操作は無い）。`--apply` は `research_iphone.json` の `apple_official.prices_jpy` と `availability` を更新する。同一ドメインの間隔で約 2 分かかる。
  - 購入可否は**調査日と同じ日に確認したものだけ**使う（違う日・不明・取得失敗は UNKNOWN）。全色の部品番号が購入可能のときだけ BUYABLE、1 色でも購入できなければ UNAVAILABLE。
  - 状態は 2 つに分ける。`profit_status`: PROFITABLE（計算上の黒字）/ LOSS / NO_DATA / REFERENCE_PROFIT（未登録の参考）。`opportunity_status`: BUY / WATCH / WAIT / PASS。**BUY は、登録済み・黒字・Apple で購入可能（当日確認）・実行可能な買取が 2 店以上・外れ値でない・ROI 8% 以上（本体の BUY の ROI 条件と同じ値）の全部**。購入可否が不明は WATCH、購入不可・ROI 不足は WAIT。週次の判定であって、本体の BUY・通知・今すぐ行動には接続しない。
  - イベント（`comparison.events`）: BEST_SHOP_CHANGE / LOSS_TO_PROFIT / PROFIT_TO_LOSS / BUYBACK_SURGE（同じ店の上昇 5,000 円以上）/ PRICE_DROP（同じ店の下落 5,000 円以上）/ WAIT_TO_BUY・BUY_TO_WAIT（判定の BUY への昇格・降格。from / to に実際の判定）。登録済みの SKU だけ。通知は dry-run の記録のみ（`notification_dry_run.sent` は常に 0）。
  - 履歴（`iphone_buyback_history.json`）の行: SKU・店・価格・checked_at・condition・freshness。同じ日の再実行は上書き（二重にしない）。スナップショットごとに Apple 価格・購入可否・判定（decision）も残す。履歴の粒度は日（同じ日に価格が動いても 1 件）。
  - **週次の更新（1 コマンド・2026-11-17〜）**: `python -m src.research.iphone_refresh`（既定は dry-run＝何も書かない）／`--apply`（検証に通ったときだけ書く）／`--skip-apple`（Apple の取得を省く）。流れは Apple → PASTEC・ルデヤ → 同一性 → 鮮度 → 利益 → 履歴 → 公開データ・ページ → 判定。24 時間の監視ではなく、週 1 回の手動実行。
    - 取得は `src/collectors/buyback_iphone_weekly.py`（polite 取得のみ。新品未開封の行だけ。範囲表示・読めない色減額は実行可能価格にしない。ページに更新日が無ければ取得日を更新日にしない＝UNKNOWN）。
    - **取得できた店・行だけ**を `iphone_exp_live.json` に入れ替える。失敗した店の古い行は日付も進めず残る（鮮度で STALE）。直前の価格から 25% 以上動いた行は誤取得の疑いで、その店の更新を採らない（Apple も同じ）。
    - `--apply` は、最高の実行可能買取が FRESH の行に対応すること・購入可能が確認できないのに BUY が無いこと・更新できた取得元が 1 つ以上あること、を検証してから書く。書くのは調査フォルダ・`exports/iphone_buyback/*.json`・`docs/iphone-buyback.html`。通知は送らない。
    - 終了コード: 0＝全部成功／2＝一部の取得元が失敗（成功した分だけ更新）／1＝検証失敗または元の調査フォルダが無い。
    - 最高の実行可能買取の正本の項目は、SKU 直下の `highest_executable`（`{shop, price}`）。行は `executable_price`。

### TCG の週次の更新（1 コマンド・2026-11-18〜）

`python -m src.research.tcg_refresh`（既定は dry-run＝何も書かない）／`--apply`（検証に通ったときだけ書く）／`--dir <調査フォルダ>`／`--skip-recheck`（既存の公開イベントの再確認を省く）。ポケモンカード・ONE PIECE の抽選・予約・当選発表・購入期間を、週 1 回の手動実行で確かめる（24 時間の監視ではない・有料 API は使わない）。

- 入力: A 既存の自動収集（`exports/tcg/lottery_sources.json`。定時の CI が更新。読んでいない取得元・確認日が 8 日より古い取得元は使わない）／B・C・D 調査フォルダの `research_tcg*.json`（Skill `premium-market-research` の tcg を分担して実行した結果。AI の調査は DISCOVERED まで。D の集約サイトは候補発見だけ）。
- 取得元の結果: FOUND / NO_EVENT_FOUND / CONFIRMED_NO_CURRENT_EVENT / BLOCKED / FAILED。トップページだけ見たものは NO_EVENT_FOUND まで。**遮断（SOURCE_BLOCKED）は health が OK_NO_EVENTS でも BLOCKED**。RAW（本文を読めた割合）と ACCOUNTED（理由・代替の経路・代替で分かったことを記録した割合）は別。
- 候補: `.private/research/weekly/<日付>/tcg_candidates.json`（非公開）。項目は tcg / product_name_raw / normalized_product_name / retailer / store / region / event_type / 日程 / retail_price / eligibility / requirements / source_url / source_type / discovered_at / checked_at / verification_status（VERIFIED / DISCOVERED / DUPLICATE / EXPIRED）/ confidence。未登録の商品でも DISCOVERED にできる。
- 公開（`data/tcg_verified_lotteries.csv` への追記）は VERIFIED だけ: 運営者自身の公式ページで商品・運営者・種別・応募期間を確認（既存の `weekly_import.finalize_tcg`）・確認日が調査日から 8 日以内・日程から導いた状態が ENDED / UNKNOWN でない・LOTTERY / PREORDER の種別・同じイベントが公開済みでない。`human_confirmed` は常に false（AI は人の確認を名乗らない）。FIRST_COME・RESTOCK・当選発表などは候補のまま。
- 状態は保存せず、今の日時から `compute_lottery_status` で作り直す（日付だけの扱いは既存のまま。AI の申告の状態は使わない）。
- 重複: 商品（弾の名前・型番が重なり、拡張パック / カードセット / デッキ・BOX / パックの別が食い違わない）・小売（と店舗）・種別・応募の終わりの日、または同じ URL と同じ締切日。公開済み・同じ調査の中・CSV の既存行と照合する。
- 既存の公開イベントの再確認（polite 取得）: 根拠ページに商品の固有の語と応募の終わりの日があるか（RECONFIRMED / PAGE_CHANGED / FETCH_FAILED）。**CSV の `verified_at` は書き換えない**（日付だけ新しくしない）。結果は履歴にだけ残す。
- 履歴 `exports/tcg/weekly_history.json`（直近 26 件・同じ日の再実行は上書き）: 取得元の結果・件数（discovered / verified_new / unverified / duplicate / expired / status_changed）・公開イベントの状態・変化（NEW_EVENT / UPCOMING_TO_OPEN / OPEN_TO_ENDING / OPEN_TO_CLOSED / WINNER_ANNOUNCED / PURCHASE_PERIOD_STARTED。前回の記録が無い週は出さない）・品質の数。未確認の候補は入れない。
- 通知は dry-run の検出だけ（`sent` は常に 0。本体の通知・outbox には接続しない）。
- 品質の数（`quality`。すべて 0 でなければ `--apply` は書かない）: expired_shown_open / unverified_shown_verified / duplicate_event / wrong_product_identity / fake_checked_at / source_failure_treated_no_event。
- 終了コード: 0＝全取得元が結果あり／2＝BLOCKED・FAILED の取得元あり（分かった分だけ更新）／1＝検証失敗。
- 公開ページ: 抽選・予約のページに、状態（抽選受付中・締切間近・近日開始…）とカード（ポケモンカード / ONE PIECE）の絞り込みを追加（`data-nu-brand`・`?st=ending|upcoming&brand=pokemon|onepiece`）。
- バックログ 7 取得元の合法的な代替経路（2026-11-18 に確認。直接の取得を回避する手段は使わない）: GEO＝一覧 403・`draw.geo-online.co.jp` は取得不可（打ち切り記録）。公式 X・ゲオアプリの告知は検索に出ず、今は人手の確認が必要。Joshin＝トップが別ページへ移動・403。公式お知らせ・SNS は検索に出ず。メール案内の抽選が中心とされる。Amazon＝商品・検索の直接取得はしない方針。メーカー告知（pokemon-card.com・onepiece-cardgame.com）に Amazon の抽選の記載は無し。プレミアムバンダイ＝自動収集（`p-bandai.jp/chara/onepiece/`）は読めて受付中なし。一覧は JS 描画で、ONE PIECE 公式の商品・イベントページが代替（OP-18 の抽選は 11/12 終了）。ビックカメラ・ヨドバシ＝公式ページはタイムアウト。個別告知の URL を検索で見つけられず、集約サイトの記述だけ（公開しない）。楽天＝楽天ブックスの公式ページ・キャンペーン告知で今回は該当なし（公式 API は契約しない）。



### カメラの週次の更新（1 コマンド・2026-11-18〜）

`python -m src.research.camera_refresh`（既定は dry-run＝何も書かない）／`--apply`（検証に通ったときだけ書く）／`--dir <調査フォルダ>`。カメラの「どこで買い・どこへ売れば・いくら利益か」を週 1 回の手動実行で判断できるようにする（24 時間の監視ではない・有料 API は使わない）。

- 入力: 調査フォルダ `.private/research/weekly/<日付>/research_camera_<ブランド>.json`（依頼書の形式は `CAMERA_BRIEF.md`。Skill `premium-market-research` の camera をブランドごとに分担。AI の調査は DISCOVERED まで・各行に商品ページの `item_title` 必須）と、自動収集（`exports/normalized_price_observations`）の買取の**商品ページ**（`link_type=item`・当日・型番の厳密な照合を通ったものだけ）。古い手入力の価格・店のトップ・検索結果の行は使わない。
- 価格の種別: OFFICIAL_RETAIL / RETAIL_PRICE / BUYBACK_PRICE / LISTING_LOW / LISTING_HIGH / SOLD_LOW / SOLD_HIGH / SOLD_MEDIAN。**売値に使えるのは BUYBACK_PRICE と、条件を満たした SOLD_MEDIAN だけ**（LISTING_HIGH・出品の最安・単発の成約は売値にしない）。成約中央値は `price_types.sold_median`（件数 3 以上・期間 90 日・個別の商品ページ URL と成約日）。足りなければ期待売値 UNAVAILABLE・利益 NOT_CALCULATED。
- ルート: A 正規店・メーカー→買取店／B 正規店・メーカー→二次流通（SOLD_MEDIAN）／C 二次流通の最安→買取店／D 二次流通の最安→二次流通（SOLD_MEDIAN）。純利益＝売値−仕入−購入送料−（買取店への発送など or 二次流通の発送）−販売手数料（二次流通のみ）−その他。購入送料が不明・売り先の手数料が未確認のときは **NOT_CALCULATED（0 円にしない）**。費用・手数料・鮮度・ROI の基準は `config/camera_routes.yaml`（手数料は市場ごと。確認日と根拠つき。ラクマ・eBay は未確認で売り先に使わない）。
- 同一性と状態: 商品名（`item_title`）が機種と一致し、版の旗（HDF・Monochrome・限定・キット・2025 版・日英）が食い違わないこと。新品（NEW・UNOPENED）・新品同様・中古・不明は混ぜない（買う状態と売る状態が同じ区分のときだけ計算）。
- 判定: BUY は、登録済み・黒字・購入できる（抽選・予約・在庫なし・不明は BUY にしない）・ROI 8% 以上・買取が 2 店以上で外れ値でない・買取の更新日が分かる・全部 FRESH（7 日以内）。二次流通の売値のルートは自動の BUY にしない。黒字でも BUY とは限らない。
- 失敗した取得元: 読めた行だけを今日の確認にする。取れなかった (機種・種類・店) は前回の行を**日付もそのまま**引き継ぎ（30 日まで）、鮮度で STALE になる。
- 出力: `exports/camera_research/camera_market.json`（公開。機種ごとの観測・二次流通の集計・ルート・イベント・品質）・`camera_market_history.json`（直近 26 件・同じ日は上書き）・ページ `docs/camera-research.html`（せどり判断ページ）。未確認の新商品は `.private/.../camera_candidates.json` に残し、公開は件数だけ。
- イベント（前回が無ければ出さない）: PRICE_DROP / PRICE_RISE / BUYBACK_SURGE（5,000 円以上）/ LOSS_TO_PROFIT / PROFIT_TO_LOSS / WAIT_TO_BUY / BUY_TO_WAIT / BEST_ROUTE_CHANGE。通知は dry-run の記録だけ（`sent` は常に 0）。
- 品質の数（すべて 0 でなければ `--apply` は書かない）: wrong_identity / wrong_condition / listing_high_used_as_sell / insufficient_sold_used_as_expected_sell / stale_price_used_as_fresh / fake_checked_at / double_count_fee / missing_fee。
- 終了コード: 0＝全取得元が読めた／2＝読めなかった取得元あり（読めた分だけ更新）／1＝検証失敗。
- 調査員（AI）が読めなかった店（ヨドバシ・ビック・マップカメラ・ソフマップ・フジヤ・キタムラ）は、タイムアウト・403・503・本文が空だった。回避しない（フリマ・オークション・Amazon・楽天・eBay の検索結果も取らない）ので、二次流通の出品・成約は今は空になりやすい。

### カメラの買取ルデヤ（`scripts/collect_camera_rudeya.py`・2026-11-25〜）

```bash
python scripts/collect_camera_rudeya.py --dir .private/research/weekly/<YYYY-MM-DD>   # 取得して research_camera_<ブランド>_rudeya.json を書く
python -m src.research.camera_refresh --dir .private/research/weekly/<YYYY-MM-DD> --apply
```

- 対象は `config/camera_rudeya.yaml`（一覧 2 ページ + 機種ごとの商品ページ。最大約 15 回の取得（一覧 2 回 + 機種ごとの商品ページ。一覧で買取不可・注意事項と分かる機種は商品ページを取らない）・同一ドメイン 60 秒間隔で数分〜十数分かかる）。取得は polite 経由。週 1 回の手動実行（CI には入っていない）。
- 採用の条件: 一覧と商品ページで JAN・名前（含む語・除く語）・価格・「ただいま買取受付中」が一致し、状態が新品。一覧の受付状態は TCG と同じ fail-closed の `accept_state`。備考に減額が入る機種の多くは申込欄が「条件を選ぶ」になる（直接のボタンのものもある）。「条件を選ぶ」の形は、完全一致し、停止の信号が無く、商品ページに明示の受付中があるときだけ採用する。一覧から設定の機種が 1 件も見つからない・商品カードを 1 件も解析できないときは、構造が変わった可能性として通信の失敗扱いにする（前回の行を引き継ぐ。取得元の結果が FAILED になるのは、一覧の全滅・構造の変更・採用も撤回も 0 件のとき。機種の一部だけ商品ページを読めなかったときは、前回の行が `carried` で見えるだけで、取得元の結果には出ない）。
- **売値は「店舗印ありの価格」（完品 − 減額）。** 店で買った新品は保証書に店舗印が付く可能性が高く、ルデヤは店舗印ありを減額（または買取不可）にする。購入元の店舗印の有無を確認できないので安全側に倒す。備考が「店舗印あり買取不可」の機種（Sony α7R V・α7CR、Canon R5 II、Nikon Z8・Zf）は行を作らない。完品の価格は店舗印なしの個体の価格で、公式ストアから買う Route A の売値には使わない。
- **条件付き利益（参考）**: 採用行には条件別の確認済み価格 `conditions`（`COMPLETE_NO_STAMP` = 完品・一覧と商品ページが一致 / `STAMPED_WARRANTY`）を別に持たせる。`camera_routes` が同じ費用で店舗印なしの利益を `route["conditional"]`（`executable=False`・購入推奨ではない）に計算するが、decision・best_route・BUY・イベントの入力には使わない（購入送料が不明なら NOT_CALCULATED）。`quality_checks` の `conditional_used_as_executable` が 0 でなければ --apply しない。買取不可の機種は行を作らず、notes に完品価格と理由だけ残す。
- 出力ファイルの名前は、同じブランドの既存の調査ファイルの後に読まれる並びにする（機種を統合するとき、ブランドは先に読んだファイルのものが残る）。採用できた機種も、意図して不採用にした機種（`withdrawn`）も無いブランドのファイルは作らない。スクリプトが、取得を終えた後・書き込む直前に前回の `*_rudeya.json` を消す。意図して不採用にした機種は `withdrawn` に書かれ、`camera_refresh` の `carry_over` が前回の公開データからその行を復活させない（通信の失敗は `withdrawn` にせず、これまでどおり前回の行を日付ごと引き継ぐ。一覧の一部が取れなかったときも通信の失敗として扱う）。
- 注意: `camera_refresh` は、今回の調査に無い（機種・種類・店）の前回の行を、日付ごと 30 日まで引き継ぐ。**不採用に変えた行が前回の公開データから復活しないよう、規則を変えたときは `exports/camera_research/` を前の状態に戻してから `--apply` する。**

### eBay アダプター（`src/research/ebay_adapter.py`・2026-11-18〜）

`secondary_refresh` に標準で登録済み（`secondary_markets.register_default_adapters()`）。資格情報が無くても呼ばれるが、**通信 0**（状態だけ返す）。

| 条件 | 状態 | 通信 |
|---|---|---|
| `EBAY_CLIENT_ID`（または `EBAY_APP_ID`）・`EBAY_CLIENT_SECRET` なし | NOT_CONFIGURED | 0 |
| `ENABLE_EBAY_API=true` でない | BLOCKED（official_api_not_enabled） | 0 |
| `API_DRY_RUN=true` | BLOCKED（api_dry_run） | 0 |
| 上がそろい、成約が未承認 | PARTIAL（出品だけ・sold_access = PENDING_APPROVAL） | 出品の検索のみ |
| `EBAY_INSIGHTS_APPROVED=true` と `EBAY_SOLD_LICENSE_CONFIRMED=true` もそろう | AVAILABLE | 出品＋成約 |

- 出品 = Browse API（固定価格のみ）。出品は希望価格で、成約価格ではない。成約 = Marketplace Insights（審査制）。出品だけで SOLD_MEDIAN は作らない。
- 価格は原通貨のまま保存（`price_original`・`currency`・`fx_status`・`fx_rate`・`fx_checked_at`）。円換算は `config/fx_rates.yaml` の `USD_JPY` と `updated_at`（3 日以内）が確認できたときだけ。古ければ UNKNOWN で、円の利益は NOT_CALCULATED。
- 海外の出品は送料・関税が不明なので、ルート C/D の仕入れ候補にしない（Camera ページに原通貨で表示）。eBay を売り先にするルートは手数料 UNKNOWN で NOT_CALCULATED。
- 状態は NEW / UNOPENED / LIKE_NEW / USED / UNKNOWN に正規化（整備品・傷あり・ジャンクは除外。UNKNOWN は実行に使わない）。同一性は `camera_routes.identity_ok`。
- 実通信は `ebay_insights.http_get` / `fetch_token` だけ。Browse の応答の形は公式仕様に沿うが、資格情報が無く実通信は未確認（モックの契約テストだけ）。
- 登録後の最初の確認: Secrets に `EBAY_CLIENT_ID`・`EBAY_CLIENT_SECRET`、Variables に `ENABLE_EBAY_API=true`（`API_DRY_RUN` は未設定または false）にして `python -m src.research.secondary_refresh`（dry-run）。`ebay` の `items_found` / `items_matched` / `items_rejected_*` と `network_requests` を見る。

### 二次流通の週次の更新（`secondary_refresh`・2026-11-18〜）

```bash
python -m src.research.secondary_refresh            # dry-run（取得可否・件数・ルート C/D を表示するだけ）
python -m src.research.secondary_refresh --apply    # 検証に通ったときだけ書く（camera_refresh と同じ公開データ）
```

- 市場の取得状態は `config/secondary_markets.yaml`。取得できない市場は「未取得」で、出品なし・成約なしとは書かない。検索結果は取得しない（公式 API と、根拠 URL つきで読んだ行だけ）。
- 公式 API のキー（`EBAY_CLIENT_ID`・`EBAY_CLIENT_SECRET`・有効化 `ENABLE_EBAY_API=true`、成約は `EBAY_INSIGHTS_APPROVED=true`。楽天 `RAKUTEN_APP_ID`・Yahoo!ショッピング `YAHOO_SHOPPING_APP_ID`）は、後から GitHub Secrets / 環境変数に登録する。値は出力・保存しない。アダプターは `secondary_markets.register_adapter(market, fn)` で差し込む。
- 手数料は `config/camera_routes.yaml` の `fees.<市場>.status`。CONFIRMED は公式ヘルプの本文を読んだもの（`evidence_read_body: true`・`confirmed_on` 必須）。UNVERIFIED / UNKNOWN の市場を売り先にするルート B/D は計算しない。
