# データ品質エンジン（Data Quality Engine）

> 生成: 2026-12-06 22:44 JST / 対象: データ取得・正規化・品質管理のみ（利益/AI/UI/SaaSロジックは不変）

## 総合 Data Quality Score: **67 / 100** — 判定: **CONDITIONAL_GO**

| 次元 | スコア |
|------|-------|
| Freshness 鮮度 | 44 |
| Completeness 完全性 | 50 |
| Accuracy 正確性 | 100 |
| Coverage 網羅 | 100 |
| Reliability 信頼性 | 39 |
| Consistency 一貫性 | 100 |

### 判定理由
- 総合スコア 67。国内は良好だが海外(EBAY_APP_ID)ギャップが残る
- EBAY_APP_ID 未設定 → 海外売却ルートは stale（改善計画①で+25pt見込み）

## ダッシュボード（現況ビュー）
- 生観測: 224 件 / 現況ユニーク: 211 キー
- 重複履歴: 13 件（5.8%）

### カテゴリ別
| カテゴリ | 総数 | 正常 | ¥0(非対応) | ¥0(実失敗) | stale | 更新成功率 |
|---|--:|--:|--:|--:|--:|--:|
| prod | 211 | 71 | 28 | 10 | 102 | 39% |

## 自動化カバレッジ（透明性）
- 手段内訳: {'official_concept': 32, 'other': 17, 'auto_scraped': 23, 'manual_curated': 95, 'fetch_failed': 38, 'overseas_history': 6}
- 自動スクレイプ率: 11% / 手動キュレーション率: 45%
- fresh のうち手動由来: 0% / 自動+定価由来: 50%
> 鮮度の相当部分が手動キュレーション由来（ToS遵守の意図的設計）。自動化カバレッジ拡大（特に eBay API=EBAY_APP_ID）が主要な改善レバー。

## ソース品質ランキング（100点）
| # | ソース | スコア | 成功率 | 鮮度 | 更新頻度 | 安定性 |
|--:|---|--:|--:|--:|--:|--:|
| 1 | フジヤカメラ | 49 | 57% | 57% | 1.71 | 0.00 |
| 2 | マップカメラ | 8 | 0% | 0% | 1.5 | 0.00 |
| 3 | eBay | 5 | 0% | 0% | 1.0 | 0.00 |
| 4 | Mercari | 5 | 0% | 0% | 1.0 | 0.00 |
| 5 | 価格.com | – | 未統合/データなし | | | |
| 6 | ヨドバシ | – | 未統合/データなし | | | |
| 7 | ビックカメラ | – | 未統合/データなし | | | |
| 8 | Yahoo | – | 未統合/データなし | | | |
| 9 | ラクマ | – | 未統合/データなし | | | |

## Stale 分析
- scraper_or_site_change: 83
- api_limit_or_unconfigured: 15
- manual_not_refreshed: 4

> stale の主因は海外/二次流通ソースの API 依存（EBAY_APP_ID 未設定）。国内買取・公式・カメラ専門店のキュレーションデータは鮮度良好。

## ¥0 分析
- unsupported_online_quote: 28
- fetch_failed_or_not_listed: 10
- 実取得失敗: 10 件

## EBAY Readiness
- APP_ID 設定: ❌ 未設定
- overseas sell stale: 0 / main昇格可能(設定後): 0
- 期待 Data Quality 向上: +25pt

## 改善計画（ROI順）
| # | 施策 | 期待+pt | 理由 | 工数 | ROI |
|--:|---|--:|---|---|---|
| 1 | EBAY_APP_ID 設定 | +25 | overseas sold が fresh 化し海外売却ルートが main 昇格。stale主因を解消 | 低（Secret登録のみ） | 最高 |
| 2 | 二次流通コレクタの更新頻度短縮(1時間) | +8 | Freshness 向上 | 中 | 中 |
| 3 | 自動リトライ/バックオフ実装 | +5 | Reliability 向上・取得失敗の自己回復 | 中 | 中 |

## 正規化監査
- 重大な正規化の不統一は検出されず
