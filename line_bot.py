"""
LINE 連携の部品（スプレッドシートには触らない。読み書きは app.py が行う）

  verify_signature  知らせが本当に LINE から来たかを、署名で確かめる
  parse_text        送られた文が「登録」「一覧」「やったこと」「使い方」のどれかを見分ける
  list_text など     返事の文を作る
  reply             LINE に返事を送る（reply は月200通の数に入らない）
"""

import base64
import hashlib
import hmac

import requests

# ============================================================
# 設定（ここをまとめて変える）
# ============================================================
REPLY_URL = "https://api.line.me/v2/bot/message/reply"
WORD_LIST = "一覧"                 # 未完了をまとめて返す
WORD_DONE = "やったこと"           # 今週完了したものを返す
WORD_HELP = "使い方"               # 使い方を返す
IMPORTANT_MARKS = ("！", "!")      # 先頭にあると重要度「高」で登録
LIST_MAX = 20                      # 「一覧」で返す最大の件数
TITLE_MAX = 100                    # タイトルの文字数の上限（app.py と同じ）
CONTENT_MAX = 1000                 # 内容の文字数の上限（app.py と同じ）
TIMEOUT = 10                       # LINE への通信を待つ秒数

HELP = ("📝 使い方\n"
        "・やることを送る → 登録します（例：牛乳を買う）\n"
        "・先頭に「！」→ 重要度「高」で登録（例：！保育園の書類）\n"
        "・2行以上 → 1行目がタイトル、2行目からが内容\n"
        f"・「{WORD_LIST}」→ 未完了のやることを期日順に\n"
        f"・「{WORD_DONE}」→ 今週完了したもの\n"
        "期日・カテゴリはアプリの編集で入れてください。")
NOT_OWNER = "このボットは持ち主専用です。"
TEXT_ONLY = "文字で送ってください（スタンプや写真は登録できません）。"


def verify_signature(secret, body, signature):
    """チャネルシークレットで本文の署名を計算し、LINE が付けた署名と同じか確かめる

    文字列どうしで比べると、日本語の入ったにせの署名で TypeError になるため、
    バイト列どうしで比べる（pitfalls/line-api.md）。
    """
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(digest), signature.encode("utf-8"))


def parse_text(text):
    """送られた文を見分ける。(種類, 中身) を返す

    種類：list（一覧）・done（やったこと）・help（使い方）・add（登録）・error（登録できない）
    """
    text = text.strip()
    if text == WORD_LIST:
        return "list", None
    if text == WORD_DONE:
        return "done", None
    if text == WORD_HELP or not text:
        return "help", None
    important = text.startswith(IMPORTANT_MARKS)
    if important:
        text = text[1:].strip()
    first, _, rest = text.partition("\n")
    title, content = first.strip(), rest.strip()
    if not title:
        return "error", "タイトルが空です。「！」の後ろにやることを書いてください。"
    if len(title) > TITLE_MAX:
        return "error", (f"タイトルは{TITLE_MAX}文字までです（いま{len(title)}文字）。\n"
                         "1行目を短くして、くわしくは2行目から書いてください。")
    if len(content) > CONTENT_MAX:
        return "error", f"内容（2行目から）は{CONTENT_MAX}文字までです（いま{len(content)}文字）。"
    return "add", {"title": title, "content": content, "important": important}


def short_date(iso):
    """「2026-12-07」を「12/07」にする"""
    return iso[5:].replace("-", "/")


def added_text(title, priority, pending_count):
    """登録したときの返事"""
    extra = "重要度「高」で" if priority == "高" else ""
    return f"✅「{title}」を{extra}登録しました（未完了 {pending_count}件）"


def list_text(todos, app_url):
    """「一覧」の返事：未完了を最大 LIST_MAX 件、印つきで並べる（todos は並べ替え済み）"""
    if not todos:
        return "🎉 未完了のやることはありません。"
    lines = [f"📋 未完了 {len(todos)}件"]
    for number, todo in enumerate(todos[:LIST_MAX], start=1):
        marks = {"over": "【期限切れ】", "today": "【今日】"}.get(todo.get("state"), "")
        if todo["priority"] == "高":
            marks += "【重要】"
        due = f"（{short_date(todo['due'])}）" if todo["due"] else ""
        lines.append(f"{number}. {marks}{todo['title']}{due}")
    if len(todos) > LIST_MAX:
        lines.append(f"…ほか {len(todos) - LIST_MAX}件")
    lines.append(f"開く → {app_url}")
    return "\n".join(lines)


def done_text(todos, app_url):
    """「やったこと」の返事：今週完了したもの（todos は新しい順）"""
    if not todos:
        return "今週完了したものはまだありません。アプリで ☐ を押すと記録されます。"
    lines = [f"🎉 今週やったこと {len(todos)}件"]
    for todo in todos[:LIST_MAX]:
        lines.append(f"・{short_date(todo['done_at'][:10])} {todo['title']}")
    if len(todos) > LIST_MAX:
        lines.append(f"…ほか {len(todos) - LIST_MAX}件")
    lines.append(f"くわしく → {app_url}done")
    return "\n".join(lines)


def reply(access_token, reply_token, text):
    """LINE に返事を送る。失敗しても理由をログに出すだけにする（鍵は出さない）"""
    try:
        response = requests.post(
            REPLY_URL, timeout=TIMEOUT,
            headers={"Authorization": f"Bearer {access_token}"},
            json={"replyToken": reply_token, "messages": [{"type": "text", "text": text}]})
    except requests.RequestException as error:
        print(f"LINE への返事に失敗：つながりません（{type(error).__name__}）")
        return False
    if response.status_code != 200:
        print(f"LINE への返事に失敗：{response.status_code} {response.text[:200]}")
        return False
    return True
