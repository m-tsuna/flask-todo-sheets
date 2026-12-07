# flask-todo-sheets

公開 URL：https://flask-todo-sheets.vercel.app （合言葉が必要です）

Flask と Google スプレッドシートで作った、スマホで使える To Do リストの Web アプリです。Vercel で公開しています。
LINE に送るだけで登録でき、終わったことの記録も見られます。

## できること

- やること（タイトル・内容・期日）を登録・編集する
- 一覧で確かめる（期日の近い順。期限切れは赤、今日はオレンジ）
- ☐ を押して完了にする・戻す、確認してから削除する
- 合言葉でログイン（一度入れると、その端末では30日間覚えておく）

課題2で足した機能：

- **LINE に送るだけで登録**：公式アカウントに「牛乳を買う」と送ると登録。先頭に「！」で重要度「高」、2行以上なら2行目からが内容。「一覧」で未完了、「やったこと」で今週の完了、「使い方」で説明が返ってくる（登録できるのは持ち主だけ）
- **やったことの記録**：完了にした日時を残し、「やったこと」画面で今週・先週・今月を日ごとに表示（前の期間との差も出る）。☐ を押した直後は「元に戻す」が出る
- **重要度・カテゴリ**：重要度（高・中・低）とカテゴリを選べる。一覧で「期日順／重要度順」の切り替えとカテゴリの絞り込み（選んだものは覚えておく）。一覧には未完了だけを出す

データはスプレッドシートの「todos」シートに1件1行で保存されます（ID・タイトル・内容・期日・完了・作成日時・更新日時・重要度・カテゴリ・完了日時）。課題1の7列のシートなら、アプリが右に3列を足します。

## 使う技術

| 種類 | 名前 |
|---|---|
| 言語 | Python 3.12 以上 |
| Web の道具 | Flask |
| スプレッドシート | gspread（Google Sheets API）＋サービスアカウント |
| LINE | LINE Messaging API（Webhook で受け、reply で返事。月200通の数に入らない） |
| 公開先 | Vercel（Python のサーバーレス関数） |

## 事前準備

1. Google Cloud でサービスアカウントを作り、Google Sheets API を有効にして、鍵（JSON）をダウンロードする
2. Google スプレッドシートを作り、サービスアカウントのメールを「編集者」で共有する
3. LINE Developers で Messaging API のチャネル（公式アカウント）を作る。Webhook URL に `https://公開URL/callback` を入れて「Webhook の利用」をオン、「応答メッセージ」をオフにする

## 秘密ファイルの用意の仕方

- 鍵の JSON を `service_account.json` という名前でこのフォルダに置く
- `.env.example` を `.env` にコピーし、`SPREADSHEET_ID`（URL の `/d/` と `/edit` の間）・`APP_PASSWORD`（合言葉）・`SECRET_KEY` を入れる
- LINE を使うときは、`LINE_CHANNEL_SECRET`（チャネル基本設定のチャネルシークレット）・`LINE_CHANNEL_ACCESS_TOKEN`（Messaging API 設定の長期トークン）・`LINE_USER_ID`（自分のユーザー ID。チャネル基本設定の一番下）も入れる。無くても Web の画面は使える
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

環境変数に `SPREADSHEET_ID`・`APP_PASSWORD`・`SECRET_KEY`・`GOOGLE_SERVICE_ACCOUNT_JSON`（鍵の JSON の中身をまるごと）と LINE の3つを入れて、`vercel deploy --prod`。
どのファイルを動かすかは `pyproject.toml` の `[tool.vercel] entrypoint = "app:app"` で指定しています。

GitHub の main に push すると、Vercel が自動で公開し直します（10〜20秒ほど）。
