"""
To Do リスト Web アプリ（Flask ＋ Google スプレッドシート）

画面
  /login        合言葉を入れる
  /             一覧（最初に開く画面）
  /new          新しく登録
  /edit/<ID>    編集・削除
  /toggle/<ID>  完了 ⇔ 未完了（一覧のチェック）
  /done         やったこと（今週・先週・今月に完了したもの）
  /callback     LINE からの知らせの受け口（LINE に送った文を登録する。line_bot.py）

データはスプレッドシートの「todos」シートに1件1行で保存する。
手元では `python app.py` で http://127.0.0.1:5000 に開く。
公開先（Vercel）では、同じ app.py の `app` が呼ばれたときだけ動く。
"""

import hmac
import json
import os
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

import gspread
import line_bot
from flask import (Flask, abort, flash, redirect, render_template, request,
                   session, url_for)
from google.auth.exceptions import GoogleAuthError, TransportError
from requests.exceptions import RequestException
from werkzeug.middleware.proxy_fix import ProxyFix

# ============================================================
# 設定（ここをまとめて変える）
# ============================================================
BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"                       # 手元の設定ファイル
DEFAULT_KEY_FILE = "service_account.json"          # 手元の Google の鍵
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]  # スプレッドシートだけ
SHEET_NAME = "todos"                               # データを入れるシート名
HEADERS = ["ID", "タイトル", "内容", "期日", "完了", "作成日時", "更新日時",
           "重要度", "カテゴリ", "完了日時"]      # 課題2で右に3列（H・I・J）を足した
OLD_HEADERS = HEADERS[:7]                          # 課題1のシートの見出し（右に足して使う）
PRIORITIES = ["高", "中", "低"]                    # 重要度（並び替えもこの順）
DEFAULT_PRIORITY = "中"
CATEGORIES = ["講座", "家事育児", "お金", "買い物", "その他", "未分類"]
DEFAULT_CATEGORY = "未分類"                        # LINE から入れたものもこれになる
SORTS = {"due": "期日順", "priority": "重要度順"}  # 一覧の並び替え
PERIODS = {"this_week": "今週", "last_week": "先週", "this_month": "今月"}  # やったこと画面
WEEKDAYS = "月火水木金土日"
DONE_MARK = "済"                                   # 完了の印（未完了は空欄）
TITLE_MAX = 100                                    # タイトルの文字数の上限
CONTENT_MAX = 1000                                 # 内容の文字数の上限
LOGIN_DAYS = 30                                    # ログインを覚えておく日数
JST = timezone(timedelta(hours=9))                 # 日本時間（サーバーは世界標準時のため）
REQUIRED_ENV = ["SPREADSHEET_ID", "APP_PASSWORD", "SECRET_KEY"]
LINE_ENV = ["LINE_CHANNEL_SECRET", "LINE_CHANNEL_ACCESS_TOKEN", "LINE_USER_ID"]  # LINE 連携に要るもの

# 手元で動かすときだけ .env を読む（Vercel では管理画面の環境変数を使う）
if ENV_FILE.exists():
    from dotenv import load_dotenv
    load_dotenv(ENV_FILE)


# ============================================================
# 利用者に見せるエラー（「何が起きたか → どうすればよいか」）
# ============================================================
class AppError(Exception):
    """画面にそのまま出せる日本語のエラー"""

    def __init__(self, what, how):
        super().__init__(what)
        self.what = what   # 何が起きたか
        self.how = how     # どうすればよいか


def missing_settings():
    """足りない環境変数の名前を返す（Google の鍵は JSON かファイルのどちらか）"""
    missing = [name for name in REQUIRED_ENV if not os.environ.get(name)]
    key_file = BASE_DIR / os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", DEFAULT_KEY_FILE)
    if not os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON") and not key_file.exists():
        missing.append("GOOGLE_SERVICE_ACCOUNT_JSON")
    return missing


# ============================================================
# Flask の準備
# ============================================================
app = Flask(__name__)
# Vercel は前に中継役（プロキシ）がいるので、その知らせ（https か・どの URL か）を信じる。
# これが無いと LINE の返事に付ける URL が http:// になることがある
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.permanent_session_lifetime = timedelta(days=LOGIN_DAYS)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,     # JavaScript からログインの印を読めなくする
    SESSION_COOKIE_SAMESITE="Lax",    # よそのサイトからの送信に印を付けない
    SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")),  # 公開先では https のときだけ送る
)


# ============================================================
# スプレッドシートの読み書き
# ============================================================
_sheet_cache = {}   # 開いたシートを覚えておく（読み込みの回数を減らすため）


def open_sheet():
    """スプレッドシートの「todos」シートを開く。無ければ作り、見出しを入れる

    Google Sheets API の読み込みは「1分に60回まで」。ファイルを開く・シートを探す・
    見出しを確かめるだけで3回読むので、一度開いたシートは覚えておき、2回目からは使い回す。
    """
    if "sheet" in _sheet_cache:
        return _sheet_cache["sheet"]
    missing = missing_settings()
    if missing:
        raise AppError(f"設定が足りません（{', '.join(missing)}）",
                       "Vercel の環境変数（手元では .env）に、足りない項目を入れてください。")
    try:
        if os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"):
            info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
            client = gspread.service_account_from_dict(info, scopes=SCOPES)
        else:
            key_file = BASE_DIR / os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", DEFAULT_KEY_FILE)
            client = gspread.service_account(filename=str(key_file), scopes=SCOPES)
        book = client.open_by_key(os.environ["SPREADSHEET_ID"])
        try:
            sheet = book.worksheet(SHEET_NAME)
        except gspread.WorksheetNotFound:
            # 最初からある空のシート（「シート1」）があれば、名前を変えてそれを使う。
            # 別のタブを足すと、開いたときに空の「シート1」が見えて、入っていないように見えるため
            first = book.sheet1
            if not first.get_all_values():
                first.update_title(SHEET_NAME)
                sheet = first
            else:
                sheet = book.add_worksheet(SHEET_NAME, rows=100, cols=len(HEADERS), index=0)
        if sheet.row_values(1) != HEADERS:
            # 課題1のシート（7列）なら、右に列を足してから見出しを書く。
            # 表の幅より右に書こうとすると「範囲が表の外」のエラーになるため
            if sheet.col_count < len(HEADERS):
                sheet.add_cols(len(HEADERS) - sheet.col_count)
            sheet.update([HEADERS], "A1")
        _sheet_cache["sheet"] = sheet
        return sheet
    except json.JSONDecodeError:
        raise AppError("Google の鍵（GOOGLE_SERVICE_ACCOUNT_JSON）の形が正しくありません",
                       "service_account.json の中身をそのまま、まるごと環境変数に入れ直してください。")
    except (TransportError, RequestException):
        # TransportError は GoogleAuthError の仲間なので、先に分ける（pitfalls/google-api.md）
        raise AppError("Google につながりません",
                       "少し待ってから、再読み込み（Windows は F5、Mac は ⌘R、スマホは画面を下に引く）してください。")
    except gspread.SpreadsheetNotFound:
        # gspread は「見つからない（404）」を APIError ではなく、この名前のエラーに変えて出す
        raise AppError("スプレッドシートを開けません（見つかりません）",
                       "SPREADSHEET_ID が合っているか、サービスアカウントのメールを「編集者」で共有しているか確かめてください。")
    except GoogleAuthError:
        raise AppError("Google にログインできません（鍵が無効です）",
                       "サービスアカウントの鍵が消されていないか、Google Cloud Console で確かめてください。")
    except gspread.exceptions.APIError as error:
        code = error.response.status_code
        if code == 429:
            raise busy_error()
        if code in (403, 404):
            raise AppError(f"スプレッドシートを開けません（{code}）",
                           "SPREADSHEET_ID が合っているか、サービスアカウントのメールを「編集者」で共有しているか確かめてください。")
        raise AppError(f"スプレッドシートでエラーが起きました（{code}）",
                       "少し待ってから、もう一度ためしてください。")


def busy_error():
    """読み込みの上限（1分に60回）を超えたときのエラー"""
    return AppError("スプレッドシートが混み合っています（1分あたりの回数の上限）",
                    "1分ほど待ってから、再読み込み（Windows は F5、Mac は ⌘R、スマホは画面を下に引く）してください。")


def sheet_call(func, *args, **kwargs):
    """シートの操作（読む・書く）を行い、失敗したら日本語のエラーに変える"""
    try:
        return func(*args, **kwargs)
    except (TransportError, RequestException):
        raise AppError("Google につながりません",
                       "少し待ってから、再読み込み（Windows は F5、Mac は ⌘R、スマホは画面を下に引く）してください。")
    except gspread.exceptions.APIError as error:
        if error.response.status_code == 429:
            raise busy_error()
        raise AppError(f"スプレッドシートでエラーが起きました（{error.response.status_code}）",
                       "少し待ってから、もう一度ためしてください。")


def load_todos(sheet):
    """シートの全行を読み、1件ずつ辞書（ID・タイトル…）にして返す"""
    rows = sheet_call(sheet.get_all_values)[1:]   # 1行目は見出しなので飛ばす
    todos = []
    for number, row in enumerate(rows, start=2):  # シートの行番号は2から
        row = (row + [""] * len(HEADERS))[:len(HEADERS)]  # 足りない列は空欄で埋める
        if not row[0]:
            continue
        done = row[4] == DONE_MARK
        todos.append({
            "row": number, "id": row[0], "title": row[1], "content": row[2],
            "due": row[3], "done": done,
            "created": row[5], "updated": row[6],
            # 課題1で入れた行は H〜J 列が空なので、初期値として読む
            "priority": row[7] if row[7] in PRIORITIES else DEFAULT_PRIORITY,
            "category": row[8] if row[8] in CATEGORIES else DEFAULT_CATEGORY,
            # 完了日時が空（課題1で完了にしたもの）は、更新日時を代わりに使う
            "done_at": (row[9] or row[6]) if done else "",
        })
    return todos


def due_state(todo, this_day):
    """期日の状態：期限切れ（over）・今日（today）・それ以外（空）"""
    if todo["done"] or not todo["due"]:
        return ""
    if todo["due"] < this_day:
        return "over"
    if todo["due"] == this_day:
        return "today"
    return ""


def sort_todos(todos, sort="due"):
    """並び替え：期日順（期日なしは後ろ）か、重要度順（高→中→低、同じなら期日順）"""
    def by_due(t):
        return (t["due"] == "", t["due"], t["created"])
    if sort == "priority":
        return sorted(todos, key=lambda t: (PRIORITIES.index(t["priority"]), *by_due(t)))
    return sorted(todos, key=by_due)


def add_todo(sheet, title, content="", due="", priority=DEFAULT_PRIORITY,
             category=DEFAULT_CATEGORY):
    """やることを1件、シートの一番下に足す（画面からも LINE からも使う）"""
    stamp = now_text()
    row = [uuid.uuid4().hex[:8], title, content, due, "", stamp, stamp,
           priority, category, ""]
    # RAW：入れた文字をそのまま保存（日付が「2026/12/10」などに変わらない）
    sheet_call(sheet.append_row, row, value_input_option="RAW", table_range="A1")


def period_range(period, base):
    """期間の最初と最後の日、ひとつ前の同じ長さの期間の最初と最後の日を返す（週は月曜はじまり）"""
    if period == "this_month":
        start = base.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        prev_end = start - timedelta(days=1)
        return start, end, prev_end.replace(day=1), prev_end
    start = base - timedelta(days=base.weekday())          # 今週の月曜
    if period == "last_week":
        start -= timedelta(days=7)
    end = start + timedelta(days=6)
    return start, end, start - timedelta(days=7), start - timedelta(days=1)


def done_between(todos, start, end):
    """start〜end の日に完了したものを、新しい順に返す"""
    picked = [t for t in todos
              if t["done"] and start.isoformat() <= t["done_at"][:10] <= end.isoformat()]
    return sorted(picked, key=lambda t: t["done_at"], reverse=True)


def find_todo(sheet, todo_id):
    """ID でやることを1件探す。無ければ「見つからない」エラー"""
    for todo in load_todos(sheet):
        if todo["id"] == todo_id:
            return todo
    raise AppError("そのやることは見つかりません（削除された可能性があります）",
                   "一覧に戻って、もう一度選んでください。")


def now_text():
    """いまの日本時間を「2026-12-07 10:00」の形で返す"""
    return datetime.now(JST).strftime("%Y-%m-%d %H:%M")


def today():
    """日本時間の今日の日付"""
    return datetime.now(JST).date()


# ============================================================
# 入力のチェック
# ============================================================
def read_form():
    """フォームの入力を取り出し、前後の空白を取る。間違いがあれば理由の一覧も返す"""
    values = {
        "title": request.form.get("title", "").strip(),
        "content": request.form.get("content", "").strip(),
        "due": request.form.get("due", "").strip(),
        "priority": request.form.get("priority", DEFAULT_PRIORITY),
        "category": request.form.get("category", DEFAULT_CATEGORY),
    }
    errors = []
    if values["priority"] not in PRIORITIES:
        errors.append("重要度は「高・中・低」から選んでください。")
    if values["category"] not in CATEGORIES:
        errors.append("カテゴリは一覧から選んでください。")
    if not values["title"]:
        errors.append("タイトルを入れてください。")
    elif len(values["title"]) > TITLE_MAX:
        errors.append(f"タイトルは{TITLE_MAX}文字までです（いま{len(values['title'])}文字）。")
    if len(values["content"]) > CONTENT_MAX:
        errors.append(f"内容は{CONTENT_MAX}文字までです（いま{len(values['content'])}文字）。")
    if values["due"]:
        try:
            date.fromisoformat(values["due"])
        except ValueError:
            errors.append("期日は日付の欄から選んでください。")
    return values, errors


# ============================================================
# ログインと CSRF 対策
# ============================================================
def password_mark():
    """合言葉から作る印。合言葉を変えると、前のログインが自動で無効になる"""
    return hmac.new(app.secret_key.encode(), os.environ.get("APP_PASSWORD", "").encode(),
                    "sha256").hexdigest()


def login_required(view):
    """ログインしていなければ、ログイン画面に移す（画面の関数に付ける印）"""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not os.environ.get("APP_PASSWORD") or session.get("login") != password_mark():
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapper


def csrf_token():
    """フォームに入れる毎回の合言葉（トークン）を作る。ブラウザごとに1つ"""
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def check_csrf():
    """送信（POST）のときは、フォームのトークンが合っているか確かめる"""
    if request.method == "POST" and request.endpoint != "callback":
        # LINE からの知らせ（/callback）はフォームではないので、代わりに署名で確かめる
        sent = request.form.get("csrf", "")
        if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
            abort(400, "画面が古くなっています。再読み込みしてから、もう一度送ってください。")


# ============================================================
# 画面（ルート）
# ============================================================
@app.route("/login", methods=["GET", "POST"])
def login():
    """合言葉を入れる画面"""
    missing = missing_settings()
    if missing:
        raise AppError(f"設定が足りません（{', '.join(missing)}）",
                       "Vercel の環境変数（手元では .env）に、足りない項目を入れてください。")
    error = None
    if request.method == "POST":
        sent = request.form.get("password", "")
        if hmac.compare_digest(sent.encode(), os.environ["APP_PASSWORD"].encode()):
            session.clear()
            session.permanent = True         # LOGIN_DAYS 日覚えておく
            session["login"] = password_mark()
            return redirect(url_for("index"))
        error = "合言葉が違います。"
    return render_template("login.html", error=error)


@app.route("/logout", methods=["POST"])
def logout():
    """ログアウトして、ログイン画面に戻る"""
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def index():
    """一覧：未完了だけを、選んだ順（期日順・重要度順）とカテゴリで出す

    選んだ並び順とカテゴリはセッションに覚えておき、次に開いたときも同じにする。
    完了したものは「やったこと」画面で見る（使わないものは最初に出さない）。
    """
    for name, choices in [("sort", SORTS), ("cat", ["all", *CATEGORIES])]:
        if request.args.get(name) in choices:
            session[name] = request.args[name]
    undo_id = session.pop("undo", None)   # 完了にした直後だけ「元に戻す」を出す
    sort = session.get("sort", "due")
    cat = session.get("cat", "all")
    todos = [t for t in load_todos(open_sheet()) if not t["done"]]
    total = len(todos)
    if cat != "all":
        todos = [t for t in todos if t["category"] == cat]
    this_day = today().isoformat()
    for todo in todos:
        todo["state"] = due_state(todo, this_day)   # over＝期限切れ（赤）、today＝今日（オレンジ）
    return render_template("index.html", todos=sort_todos(todos, sort), total=total,
                           sort=sort, cat=cat, sorts=SORTS, categories=CATEGORIES,
                           undo_id=undo_id)


@app.route("/done")
@login_required
def done():
    """やったこと：今週・先週・今月に完了したものを、日ごとに並べて件数を出す"""
    period = request.args.get("period", "this_week")
    if period not in PERIODS:
        period = "this_week"
    todos = load_todos(open_sheet())
    start, end, prev_start, prev_end = period_range(period, today())
    items = done_between(todos, start, end)
    diff = len(items) - len(done_between(todos, prev_start, prev_end))
    days = []   # [(「12/07（日）」, [やること…]), …]
    for todo in items:
        day = date.fromisoformat(todo["done_at"][:10])
        label = f"{day.month:02d}/{day.day:02d}（{WEEKDAYS[day.weekday()]}）"
        if not days or days[-1][0] != label:
            days.append((label, []))
        days[-1][1].append(todo)
    prev_name = "先月" if period == "this_month" else ("先々週" if period == "last_week" else "先週")
    return render_template("done.html", period=period, periods=PERIODS, count=len(items),
                           diff=diff, prev_name=prev_name, days=days)


@app.route("/new", methods=["GET", "POST"])
@login_required
def new():
    """新しく登録する"""
    values = {"title": "", "content": "", "due": "",
              "priority": DEFAULT_PRIORITY, "category": DEFAULT_CATEGORY}
    errors = []
    if request.method == "POST":
        values, errors = read_form()
        if not errors:
            add_todo(open_sheet(), values["title"], values["content"], values["due"],
                     values["priority"], values["category"])
            flash(f"「{values['title']}」を登録しました。")
            return redirect(url_for("index"))
    return render_template("form.html", mode="new", values=values, errors=errors,
                           today=today().isoformat(), priorities=PRIORITIES,
                           categories=CATEGORIES)


@app.route("/edit/<todo_id>", methods=["GET", "POST"])
@login_required
def edit(todo_id):
    """登録したやることを直す"""
    sheet = open_sheet()
    todo = find_todo(sheet, todo_id)
    values = {key: todo[key] for key in ["title", "content", "due", "priority", "category"]}
    errors = []
    if request.method == "POST":
        values, errors = read_form()
        if not errors:
            row = todo["row"]
            # タイトル・内容・期日（B〜D列）、更新日時（G列）、重要度・カテゴリ（H〜I列）だけ書き換える
            sheet_call(sheet.batch_update, [
                {"range": f"B{row}:D{row}",
                 "values": [[values["title"], values["content"], values["due"]]]},
                {"range": f"G{row}", "values": [[now_text()]]},
                {"range": f"H{row}:I{row}", "values": [[values["priority"], values["category"]]]},
            ], value_input_option="RAW")
            flash(f"「{values['title']}」を保存しました。")
            return redirect(url_for("index"))
    return render_template("form.html", mode="edit", todo=todo, values=values,
                           errors=errors, today=today().isoformat(), priorities=PRIORITIES,
                           categories=CATEGORIES)


@app.route("/toggle/<todo_id>", methods=["POST"])
@login_required
def toggle(todo_id):
    """完了 ⇔ 未完了 を切り替える。完了にした日時は J 列に残し、戻すと消す

    フォームは「どちらにしたいか」（to=done／open）も送る。もうその状態なら何もしない。
    2回続けて押したときに、完了 → 未完了 → 完了 と2回切り替わるのを防ぐため。
    """
    sheet = open_sheet()
    todo = find_todo(sheet, todo_id)
    want = request.form.get("to")
    if (want == "done" and todo["done"]) or (want == "open" and not todo["done"]):
        if request.form.get("back") in PERIODS:
            return redirect(url_for("done", period=request.form["back"]))
        return redirect(url_for("index"))
    row = todo["row"]
    stamp = now_text()
    sheet_call(sheet.batch_update, [
        {"range": f"E{row}", "values": [["" if todo["done"] else DONE_MARK]]},
        {"range": f"G{row}", "values": [[stamp]]},
        {"range": f"J{row}", "values": [["" if todo["done"] else stamp]]},
    ], value_input_option="RAW")
    if todo["done"]:
        flash(f"「{todo['title']}」を未完了に戻しました。")
    else:
        flash(f"「{todo['title']}」を完了にしました。「やったこと」に記録しました。")
        session["undo"] = todo_id   # お知らせに「元に戻す」ボタンを出すため
    # 「やったこと」画面から戻したときは、その画面（同じ期間）に帰る
    if request.form.get("back") in PERIODS:
        return redirect(url_for("done", period=request.form["back"]))
    return redirect(url_for("index"))


@app.route("/delete/<todo_id>", methods=["POST"])
@login_required
def delete(todo_id):
    """削除する（画面で確認してから送られてくる）"""
    sheet = open_sheet()
    todo = find_todo(sheet, todo_id)
    sheet_call(sheet.delete_rows, todo["row"])
    flash(f"「{todo['title']}」を削除しました。")
    return redirect(url_for("index"))


# ============================================================
# LINE からの知らせ（Webhook）の受け口
# ============================================================
@app.route("/callback", methods=["POST"])
def callback():
    """LINE に送られたメッセージの知らせを受け取り、登録・一覧などをして返事をする

    ログインの代わりに「署名」で、本当に LINE から来た知らせかを確かめる。
    返事は reply（届いたメッセージへの返事）なので、無料プランの月200通に数えない。
    """
    missing = [name for name in LINE_ENV if not os.environ.get(name)]
    if missing:
        print(f"LINE: 設定が足りません（{', '.join(missing)}）→ Vercel の環境変数に入れてください")
        return "設定が足りません", 500
    body = request.get_data()
    if not line_bot.verify_signature(os.environ["LINE_CHANNEL_SECRET"], body,
                                     request.headers.get("X-Line-Signature", "")):
        return "署名が合いません", 400
    try:
        events = json.loads(body).get("events", [])
    except (ValueError, AttributeError):   # ValueError は壊れた JSON と壊れた文字（UTF-8）の両方
        return "形が正しくありません", 400
    for event in events:   # LINE の「検証」ボタンでは events が空で届く
        if not isinstance(event, dict) or event.get("type") != "message" or "replyToken" not in event:
            continue
        if event.get("source", {}).get("type") != "user":
            continue   # グループ・複数人トークでは何もしない（話したことが登録され、一覧が皆に見えるため）
        if event.get("deliveryContext", {}).get("isRedelivery"):
            continue   # LINE が同じ知らせを送り直したもの。もう一度登録すると2件になるため
        text = answer_line(event)
        line_bot.reply(os.environ["LINE_CHANNEL_ACCESS_TOKEN"], event["replyToken"], text)
    return "OK"


def answer_line(event):
    """LINE のメッセージ1件に対する返事の文を作る（必要ならシートに登録する）"""
    if event.get("source", {}).get("userId") != os.environ["LINE_USER_ID"]:
        return line_bot.NOT_OWNER   # 友だち追加すれば誰でも送れるので、本人以外は登録しない
    message = event.get("message", {})
    if message.get("type") != "text":
        return line_bot.TEXT_ONLY
    kind, data = line_bot.parse_text(message.get("text", ""), TITLE_MAX, CONTENT_MAX)
    if kind == "help":
        return line_bot.HELP
    if kind == "error":
        return data
    try:
        sheet = open_sheet()
        todos = load_todos(sheet)
        if kind == "list":
            this_day = today().isoformat()
            pending = sort_todos([t for t in todos if not t["done"]])
            for todo in pending:
                todo["state"] = due_state(todo, this_day)
            return line_bot.list_text(pending, request.host_url)
        if kind == "done":
            start, end, _, _ = period_range("this_week", today())
            return line_bot.done_text(done_between(todos, start, end), request.host_url)
        priority = "高" if data["important"] else DEFAULT_PRIORITY
        add_todo(sheet, data["title"], data["content"], priority=priority)
        pending_count = sum(1 for t in todos if not t["done"]) + 1
        return line_bot.added_text(data["title"], priority, pending_count)
    except AppError as error:
        return f"⚠️ できませんでした：{error.what}\n→ 少し待って、もう一度送ってください。"


# ============================================================
# エラーの画面
# ============================================================
@app.errorhandler(AppError)
def show_app_error(error):
    """想定したエラー：何が起きたか → どうすればよいか"""
    return render_template("error.html", what=error.what, how=error.how), 500


@app.errorhandler(400)
def show_bad_request(error):
    return render_template("error.html", what="送信を受け付けられませんでした",
                           how=error.description), 400


@app.errorhandler(404)
def show_not_found(error):
    return render_template("error.html", what="そのページはありません",
                           how="一覧に戻ってください。"), 404


if __name__ == "__main__":
    # 手元で試すとき：python app.py → ブラウザで http://127.0.0.1:5000
    app.run(debug=True)
