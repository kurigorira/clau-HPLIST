# hplist — 長崎県医療機関 担当医師スクレイピングツール

長崎県が公開している病院・診療所一覧 (XLS/XLSX) を読み込み、各医療機関の公式ホームページから外来担当医師情報を自動収集して Excel に出力します。

## アーキテクチャ

```
[県の XLS/XLSX]
    ↓ loader.py        施設名・住所・診療科を正規化
[施設マスタ]
    ↓ url_finder.py    Google/Bing/DuckDuckGo で公式 HP を自動探索
[施設 + URL]
    ↓ fetcher.py       httpx + Playwright で HTML 取得 (robots.txt 遵守)
[HTML ページ群]
    ↓ extractor.py     Claude API (tool_use) で担当医を構造化抽出
[担当医 JSON]
    ↓ writer.py        openpyxl で Excel 出力
[doctors_nagasaki.xlsx]
```

途中結果は SQLite (`hplist.db`) にキャッシュされるため、中断・再開が可能です。

## セットアップ

```bash
pip install -e ".[dev]"
playwright install chromium   # JS レンダリングが必要なサイト用

cp .env.example .env
```

`.env` に **`ANTHROPIC_API_KEY`** と、**検索バックエンドを1つ**設定します。

| バックエンド | 必要なキー | 無料枠 | 備考 |
|---|---|---|---|
| **Serper.dev** | `SERPER_API_KEY` | 2,500 検索 | キー1個のみ。一番手軽 |
| **Brave Search** | `BRAVE_API_KEY` | 2,000/月 | キー1個のみ |
| Google Custom Search | `GOOGLE_API_KEY` + `GOOGLE_CSE_ID` | 100/日 | 検索エンジン(cx)の作成も必要 |
| Bing Web Search | `BING_SUBSCRIPTION_KEY` | - | |

設定した中で上のものから順に使われます。どれも未設定だと DuckDuckGo に
フォールバックしますが、ボット判定でブロックされるため実用にはなりません。

### 設定の確認

```bash
python -m hplist check --input data/
```

キーが有効か、入力ファイルを読めるかを1件ずつ検証します。`run` の前に実行してください。

## データファイルの配置

長崎県のサイトから XLS/XLSX をダウンロードして `data/` に置きます:

- `data/byouin.xls` — 病院一覧 (令和8年3月末現在)
- `data/shinryoujo.xlsx` — 医科診療所一覧 (令和8年3月末現在)

ファイル名に「病院」が含まれると病院、それ以外は診療所として扱います。

## 実行方法

### 一括実行 (推奨)

```bash
python -m hplist run --input data/ --output out/doctors_nagasaki.xlsx
```

テスト実行 (最初の 5 件のみ):

```bash
python -m hplist run --input data/ --limit 5
```

### ステップ別実行

```bash
# 1. URL 探索 (結果を DB に保存)
python -m hplist discover-urls --input data/

# 2. HP ページ取得
python -m hplist fetch --input data/

# 3. Claude API で医師情報を抽出
python -m hplist extract --input data/

# 4. Excel 出力
python -m hplist export --input data/ --output out/doctors_nagasaki.xlsx
```

## 出力 Excel の構成

| シート | 内容 |
|--------|------|
| 一覧   | 全件フラット: 施設名・診療科・医師名・役職・担当曜日・時間帯・出典URL |
| 要確認 | 抽出信頼度 low または医師情報なしの施設 (目視確認用) |

## コスト試算

| 項目 | 概算 |
|------|------|
| Claude Haiku 4.5 (抽出) | 約 $6 / 1,640 施設 |
| Google Custom Search API | 無料枠 100 件/日、超過は $5/1,000 件 |
| Bing Web Search API | $3/1,000 件 (Google の代替) |

## テスト

```bash
pytest tests/ -v
```

## 倫理・法的ガイドライン

- `robots.txt` および `<meta name="robots">` を遵守し、禁止されたパスには アクセスしません
- 同一ドメインへのリクエスト間隔は 3 秒以上を確保します
- 取得した医師名は公開情報のみが対象です (要ログインページは取得しません)
- 収集データの第三者への再配布は各サイトの利用規約に従ってください
