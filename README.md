# flask-todo-sheets

公開 URL：https://flask-todo-sheets.vercel.app （合言葉が必要です）

Flask と Google スプレッドシートで作った、スマホで使える To Do リストの Web アプリです。Vercel で公開しています。

## できること

- やること（タイトル・内容・期日）を登録・編集する
- 一覧で確かめる（期日の近い順。期限切れは赤、今日はオレンジ）
- ☐ を押して完了にする・戻す、確認してから削除する
- 合言葉でログイン（一度入れると、その端末では30日間覚えておく）

データはスプレッドシートの「todos」シートに1件1行で保存されます。

## 使う技術

| 種類 | 名前 |
|---|---|
| 言語 | Python 3.12 以上 |
| Web の道具 | Flask |
| スプレッドシート | gspread（Google Sheets API）＋サービスアカウント |
| 公開先 | Vercel（Python のサーバーレス関数） |

## 事前準備

1. Google Cloud でサービスアカウントを作り、Google Sheets API を有効にして、鍵（JSON）をダウンロードする
2. Google スプレッドシートを作り、サービスアカウントのメールを「編集者」で共有する

## 秘密ファイルの用意の仕方

- 鍵の JSON を `service_account.json` という名前でこのフォルダに置く
- `.env.example` を `.env` にコピーし、`SPREADSHEET_ID`（URL の `/d/` と `/edit` の間）・`APP_PASSWORD`（合言葉）・`SECRET_KEY` を入れる
- どちらも GitHub に載せない（`.gitignore` に書いてある）

## 使い方

手元で動かす：

```
pip install -r requirements.txt
python app.py
```

ブラウザで http://127.0.0.1:5000 を開き、合言葉を入れます。

自動テスト（スプレッドシートにつながない）：

```
python -m unittest discover tests
```

## Vercel で公開する

環境変数に `SPREADSHEET_ID`・`APP_PASSWORD`・`SECRET_KEY`・`GOOGLE_SERVICE_ACCOUNT_JSON`（鍵の JSON の中身をまるごと）を入れて、`vercel deploy --prod`。
どのファイルを動かすかは `pyproject.toml` の `[tool.vercel] entrypoint = "app:app"` で指定しています。

GitHub の main に push すると、Vercel が自動で公開し直します（10〜20秒ほど）。
