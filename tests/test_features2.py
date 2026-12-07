"""
課題2で足した機能の自動テスト（にせものの表と、署名付きのにせの LINE の知らせ）
実行：python -m unittest discover tests
"""
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.update({"SPREADSHEET_ID": "dummy", "APP_PASSWORD": "test-password",
                   "SECRET_KEY": "x" * 64, "GOOGLE_SERVICE_ACCOUNT_JSON": "{}",
                   "LINE_CHANNEL_SECRET": "s" * 32, "LINE_CHANNEL_ACCESS_TOKEN": "t" * 172,
                   "LINE_USER_ID": "U" + "a" * 32})
import app as todo_app  # noqa: E402
import line_bot  # noqa: E402
from test_app import FakeSheet  # noqa: E402

OWNER = "U" + "a" * 32
STRANGER = "U" + "b" * 32
FIXED_TODAY = date(2026, 12, 9)   # 水曜日（今週＝12/07〜12/13、先週＝11/30〜12/06）


def row(title, due="", done_at="", priority="中", category="未分類", created="2026-12-01 09:00"):
    """シートの1行を作る（答えの分かるデータ用）"""
    return [title[:8], title, "", due, "済" if done_at else "", created, created,
            priority, category, done_at]


class Base(unittest.TestCase):
    def setUp(self):
        self.sheet = FakeSheet()
        for name, value in [("open_sheet", self.sheet), ("today", FIXED_TODAY)]:
            patcher = mock.patch.object(todo_app, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = todo_app.app.test_client()

    def csrf(self):
        with self.client.session_transaction() as s:
            s.setdefault("csrf", "token123")
            return s["csrf"]

    def login(self):
        self.client.post("/login", data={"password": "test-password", "csrf": self.csrf()})

    def titles(self, html):
        return re.findall(r'<div class="title">(.*?)</div>', html)


class ListTest(Base):
    """F3 重要度・カテゴリと並び替え／絞り込み"""

    def setUp(self):
        super().setUp()
        # 答えの分かる8件（未完了6件・完了2件）
        self.sheet.rows += [
            row("A低い未来", "2026-12-20", priority="低", category="講座"),
            row("B高い期日なし", priority="高", category="家事育児"),
            row("C中ふつう今日", "2026-12-09", category="講座"),
            row("D高い期限切れ", "2026-12-01", priority="高", category="お金"),
            row("E中期日なし", category="買い物"),
            row("F低い期限切れ", "2026-12-05", priority="低"),
            row("G完了済み", "2026-12-02", done_at="2026-12-08 20:00"),
            row("H完了済み", done_at="2026-12-03 10:00", priority="高"),
        ]
        self.login()

    def test_T4_期日順と重要度順(self):
        html = self.client.get("/?sort=due").get_data(as_text=True)
        self.assertEqual(self.titles(html), ["D高い期限切れ", "F低い期限切れ", "C中ふつう今日",
                                             "A低い未来", "B高い期日なし", "E中期日なし"])
        html = self.client.get("/?sort=priority").get_data(as_text=True)
        self.assertEqual(self.titles(html), ["D高い期限切れ", "B高い期日なし", "C中ふつう今日",
                                             "E中期日なし", "F低い期限切れ", "A低い未来"])
        self.assertEqual(html.count('class="badge imp"'), 2)   # 「重要」の印は高の2件

    def test_T5_絞り込みと覚えておく(self):
        html = self.client.get("/?cat=講座").get_data(as_text=True)
        self.assertEqual(self.titles(html), ["C中ふつう今日", "A低い未来"])
        self.client.get("/?sort=priority")
        html = self.client.get("/").get_data(as_text=True)   # 開き直しても残る
        self.assertEqual(self.titles(html), ["C中ふつう今日", "A低い未来"])
        self.assertIn('class="on">重要度順', html)
        html = self.client.get("/?cat=その他").get_data(as_text=True)
        self.assertIn("「その他」の未完了のやることはありません", html)
        html = self.client.get("/?cat=いたずら&sort=xx").get_data(as_text=True)  # 知らない値は無視
        self.assertIn("「その他」の未完了", html)

    def test_T3_重要度とカテゴリの登録と編集(self):
        self.client.post("/new", data={"title": "新しい", "csrf": self.csrf()})
        self.assertEqual(self.sheet.rows[-1][7:10], ["中", "未分類", ""])   # 初期値
        new_id = self.sheet.rows[-1][0]
        self.client.post(f"/edit/{new_id}", data={"title": "新しい", "priority": "高",
                                                   "category": "お金", "csrf": self.csrf()})
        self.assertEqual(self.sheet.rows[-1][7:9], ["高", "お金"])
        r = self.client.post("/new", data={"title": "x", "priority": "超", "csrf": self.csrf()})
        self.assertIn("重要度は「高・中・低」から", r.get_data(as_text=True))
        html = self.client.get(f"/edit/{new_id}").get_data(as_text=True)
        self.assertIn('value="高" checked', html)
        self.assertIn('value="お金" selected', html)


class OldSheetTest(Base):
    def test_T2_課題1の7列の行(self):
        self.sheet.rows = [todo_app.OLD_HEADERS,
                           ["id1", "前からある", "", "", "", "2026-12-07 10:00", "2026-12-07 10:00"],
                           ["id2", "前に完了", "", "", "済", "2026-12-07 10:00", "2026-12-08 11:00"]]
        todos = todo_app.load_todos(self.sheet)
        self.assertEqual((todos[0]["priority"], todos[0]["category"]), ("中", "未分類"))
        self.assertEqual(todos[1]["done_at"], "2026-12-08 11:00")   # 更新日時で代わりにする


class MigrateTest(unittest.TestCase):
    """課題1の7列のシートに、右に3列を足して見出しを書く（open_sheet の本物の処理）"""

    def test_T2_7列のシートに列を足す(self):
        sheet = FakeSheet()
        sheet.rows = [list(todo_app.OLD_HEADERS), ["id1", "前から"] + [""] * 5]
        sheet.col_count = 7
        sheet.add_cols = lambda n: setattr(sheet, "col_count", sheet.col_count + n)
        sheet.row_values = lambda n: sheet.rows[n - 1]
        def update(values, cell):
            if len(values[0]) > sheet.col_count:
                raise AssertionError("表の幅より右に書こうとした")
            sheet.rows[0] = list(values[0])
        sheet.update = update
        book = mock.Mock(); book.worksheet.return_value = sheet
        client = mock.Mock(); client.open_by_key.return_value = book
        todo_app._sheet_cache.clear()
        self.addCleanup(todo_app._sheet_cache.clear)
        with mock.patch.object(todo_app.gspread, "service_account_from_dict", return_value=client):
            self.assertIs(todo_app.open_sheet(), sheet)
        self.assertEqual(sheet.col_count, 10)
        self.assertEqual(sheet.rows[0], todo_app.HEADERS)
        self.assertEqual(sheet.rows[1][1], "前から")


class DoneTest(Base):
    """F2 やったこと"""

    def setUp(self):
        super().setUp()
        self.sheet.rows += [
            row("今週1", done_at="2026-12-09 08:00"),
            row("今週2", done_at="2026-12-07 21:00"),
            row("今週3", done_at="2026-12-07 09:30"),
            row("先週1", done_at="2026-12-06 12:00"),
            row("先々週", done_at="2026-11-29 12:00"),
            row("未完了"),
        ]
        self.login()

    def test_T7_期間ごとの件数と日ごとの見出し(self):
        html = self.client.get("/done").get_data(as_text=True)
        self.assertIn("3件 完了", html)
        self.assertIn("先週より +2件", html)
        self.assertEqual(re.findall(r'<div class="day">(.*?)<small>(\d+)件', html),
                         [("12/09（水）", "1"), ("12/07（月）", "2")])
        self.assertEqual(self.titles(html), ["今週1", "今週2", "今週3"])
        html = self.client.get("/done?period=last_week").get_data(as_text=True)
        self.assertIn("1件 完了", html)
        self.assertIn("先々週と同じ", html)
        html = self.client.get("/done?period=this_month").get_data(as_text=True)
        self.assertIn("4件 完了", html)
        self.assertIn("先月より +3件", html)   # 11月は先々週の1件

    def test_T6_完了の直後だけ元に戻すが出る(self):
        self.client.post("/toggle/未完了", data={"csrf": self.csrf()})
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('action="/toggle/未完了"', html.split('class="tools"')[0].replace("%E6%9C%AA%E5%AE%8C%E4%BA%86", "未完了"))
        self.assertIn("元に戻す", html)
        self.assertNotIn("元に戻す", self.client.get("/").get_data(as_text=True))   # 開き直すと消える

    def test_レビュー_元に戻すを2回押しても未完了のまま(self):
        for _ in range(2):
            self.client.post("/toggle/今週1", data={"csrf": self.csrf(), "to": "open"})
        self.assertEqual((self.sheet.rows[1][4], self.sheet.rows[1][9]), ("", ""))
        for _ in range(2):
            self.client.post("/toggle/今週1", data={"csrf": self.csrf(), "to": "done"})
        self.assertEqual(self.sheet.rows[1][4], "済")

    def test_T6_やったことから戻すと同じ画面に帰る(self):
        r = self.client.post("/toggle/今週1", data={"csrf": self.csrf(), "back": "this_week"})
        self.assertIn("/done?period=this_week", r.headers["Location"])
        self.assertEqual(self.sheet.rows[1][4], "")


class LineTest(Base):
    """F1 LINE に送るだけで登録（署名付きのにせの知らせ）"""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(line_bot, "reply", return_value=True)
        self.reply = patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, text=None, user=OWNER, message=None, signature=None, source_type="user",
             redelivery=False, body=None):
        message = message or {"type": "text", "text": text}
        if body is None:
            body = json.dumps({"events": [{"type": "message", "replyToken": "r" * 32,
                                           "source": {"type": source_type, "userId": user},
                                           "deliveryContext": {"isRedelivery": redelivery},
                                           "message": message}]}).encode()
        if signature is None:
            digest = hmac.new(os.environ["LINE_CHANNEL_SECRET"].encode(), body, hashlib.sha256).digest()
            signature = base64.b64encode(digest).decode()
        return self.client.post("/callback", data=body, headers={"X-Line-Signature": signature},
                                content_type="application/json")

    def answer(self):
        return self.reply.call_args.args[2]

    def test_T8_登録(self):
        self.assertEqual(self.post("  牛乳を買う ").status_code, 200)
        self.assertEqual(self.sheet.rows[1][1:5] + self.sheet.rows[1][7:9],
                         ["牛乳を買う", "", "", "", "中", "未分類"])
        self.assertEqual(self.answer(), "✅「牛乳を買う」を登録しました（未完了 1件）")
        self.post("！保育園の書類")
        self.assertEqual((self.sheet.rows[2][1], self.sheet.rows[2][7]), ("保育園の書類", "高"))
        self.assertIn("重要度「高」で登録しました（未完了 2件）", self.answer())
        self.post("大掃除\n窓\n換気扇")
        self.assertEqual(self.sheet.rows[3][1:3], ["大掃除", "窓\n換気扇"])

    def test_T9_一覧_やったこと_使い方(self):
        self.sheet.rows += [row("期日なし"), row("きれた", "2026-12-01", priority="高"),
                            row("きょう", "2026-12-09"), row("済んだ", done_at="2026-12-08 10:00")]
        self.post("一覧")
        self.assertEqual(self.answer(), "📋 未完了 3件\n1. 【期限切れ】【重要】きれた（12/01）\n"
                                        "2. 【今日】きょう（12/09）\n3. 期日なし\n開く → http://localhost/")
        self.post("やったこと")
        self.assertEqual(self.answer(), "🎉 今週やったこと 1件\n・12/08 済んだ\nくわしく → http://localhost/done")
        self.post("使い方")
        self.assertEqual(self.answer(), line_bot.HELP)
        self.assertEqual(len(self.sheet.rows), 5)   # どれも登録しない
        self.post("一覧を作る")                      # 完全に同じでなければ登録
        self.assertEqual(self.sheet.rows[-1][1], "一覧を作る")

    def test_T9_一覧は20件まで(self):
        self.sheet.rows += [row(f"用事{i:02d}") for i in range(25)]
        self.post("一覧")
        self.assertIn("20. 用事19", self.answer())
        self.assertIn("…ほか 5件", self.answer())

    def test_T10_署名が違うと断る(self):
        for signature in ["", "abc", "にせの署名"]:
            self.assertEqual(self.post("いたずら", signature=signature).status_code, 400)
        self.assertEqual(len(self.sheet.rows), 1)
        self.reply.assert_not_called()

    def test_T11_ほかの人_スタンプ_長すぎる(self):
        self.post("いたずら", user=STRANGER)
        self.assertEqual(self.answer(), line_bot.NOT_OWNER)
        self.post(message={"type": "sticker", "packageId": "1", "stickerId": "1"})
        self.assertEqual(self.answer(), line_bot.TEXT_ONLY)
        self.post("あ" * 101)
        self.assertIn("タイトルは100文字まで", self.answer())
        self.post("！")
        self.assertIn("タイトルが空です", self.answer())
        self.assertEqual(len(self.sheet.rows), 1)

    def test_T12_LINEの設定が無い(self):
        with mock.patch.dict(os.environ, {"LINE_CHANNEL_SECRET": ""}):
            self.assertEqual(self.post("牛乳").status_code, 500)
        self.login()
        self.assertEqual(self.client.get("/").status_code, 200)   # 一覧は使える

    def test_レビュー_グループと送り直しは登録しない(self):
        self.post("了解", source_type="group")
        self.post("牛乳", redelivery=True)
        self.assertEqual(len(self.sheet.rows), 1)
        self.reply.assert_not_called()

    def test_レビュー_壊れた文字は400(self):
        self.assertEqual(self.post(body=b'{"events": "\xff\xfe"}').status_code, 400)
        self.assertEqual(self.post(body=b'{"events": [1, "x"]}').status_code, 200)

    def test_検証ボタン_eventsが空(self):
        body = b'{"events":[]}'
        digest = hmac.new(os.environ["LINE_CHANNEL_SECRET"].encode(), body, hashlib.sha256).digest()
        r = self.client.post("/callback", data=body, content_type="application/json",
                             headers={"X-Line-Signature": base64.b64encode(digest).decode()})
        self.assertEqual(r.status_code, 200)

    def test_シートにつながらない(self):
        with mock.patch.object(todo_app, "open_sheet",
                               side_effect=todo_app.AppError("Google につながりません", "")):
            self.post("牛乳")
        self.assertIn("できませんでした：Google につながりません", self.answer())


if __name__ == "__main__":
    unittest.main()
