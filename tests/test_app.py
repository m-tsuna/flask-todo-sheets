"""
自動テスト（スプレッドシートにつながず、メモリの中のにせものの表で動かす）
実行：python -m unittest discover tests
"""
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.update({"SPREADSHEET_ID": "dummy", "APP_PASSWORD": "test-password",
                   "SECRET_KEY": "x" * 64, "GOOGLE_SERVICE_ACCOUNT_JSON": "{}"})
import app as todo_app  # noqa: E402


class FakeSheet:
    """gspread のシートのふりをする表（使う操作だけ）"""

    def __init__(self):
        self.rows = [list(todo_app.HEADERS)]

    def get_all_values(self):
        return [list(r) for r in self.rows]

    def append_row(self, row, **kwargs):
        self.rows.append(list(row))

    def batch_update(self, data, **kwargs):
        for item in data:
            m = re.match(r"([A-J])(\d+)(?::([A-J])\d+)?", item["range"])
            col, row = ord(m.group(1)) - 65, int(m.group(2))
            for i, value in enumerate(item["values"][0]):
                self.rows[row - 1][col + i] = value

    def delete_rows(self, row):
        del self.rows[row - 1]


class TodoAppTest(unittest.TestCase):
    def setUp(self):
        self.sheet = FakeSheet()
        patcher = mock.patch.object(todo_app, "open_sheet", return_value=self.sheet)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = todo_app.app.test_client()

    def csrf(self):
        with self.client.session_transaction() as s:
            s.setdefault("csrf", "token123")
            return s["csrf"]

    def login(self):
        return self.client.post("/login", data={"password": "test-password", "csrf": self.csrf()})

    def add(self, title, content="", due=""):
        return self.client.post("/new", data={"title": title, "content": content, "due": due,
                                              "csrf": self.csrf()}, follow_redirects=True)

    def test_T1_ログインしていないとログイン画面へ(self):
        for url in ["/", "/new", "/edit/abc"]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/login", r.headers["Location"])

    def test_T2_合言葉(self):
        r = self.client.post("/login", data={"password": "wrong", "csrf": self.csrf()})
        self.assertIn("合言葉が違います", r.get_data(as_text=True))
        r = self.login()
        self.assertEqual(r.headers["Location"], "/")
        self.assertIn("やることはまだありません", self.client.get("/").get_data(as_text=True))

    def test_T3_T4_登録と編集(self):
        self.login()
        r = self.add("買い物", "牛乳・卵", "2099-12-10")
        self.assertIn("「買い物」を登録しました", r.get_data(as_text=True))
        self.assertEqual(self.sheet.rows[1][1:5], ["買い物", "牛乳・卵", "2099-12-10", ""])
        self.add("別の用事")
        todo_id = self.sheet.rows[1][0]
        r = self.client.post(f"/edit/{todo_id}", data={"title": "買い物（スーパー）", "content": "牛乳",
                             "due": "2099-12-11", "csrf": self.csrf()}, follow_redirects=True)
        self.assertIn("保存しました", r.get_data(as_text=True))
        self.assertEqual(self.sheet.rows[1][1:4], ["買い物（スーパー）", "牛乳", "2099-12-11"])
        self.assertEqual(self.sheet.rows[2][1], "別の用事")  # ほかの行は変わらない

    def test_T5_並び順と色(self):
        self.login()
        today = todo_app.today()
        from datetime import timedelta
        self.add("未来", due=(today + timedelta(days=3)).isoformat())
        self.add("期日なし")
        self.add("今日", due=today.isoformat())
        self.add("過去", due=(today - timedelta(days=2)).isoformat())
        html = self.client.get("/").get_data(as_text=True)
        titles = re.findall(r'<div class="title">(.*?)</div>', html)
        self.assertEqual(titles, ["過去", "今日", "未来", "期日なし"])
        self.assertIn('class="item over', html)
        self.assertIn('class="item today', html)

    def test_T6_タイトルの間違い(self):
        self.login()
        for title, message in [("", "タイトルを入れてください"), ("   ", "タイトルを入れてください"),
                               ("あ" * 101, "100文字まで")]:
            r = self.add(title)
            self.assertIn(message, r.get_data(as_text=True))
        self.assertEqual(len(self.sheet.rows), 1)

    def test_T8_完了と戻す(self):
        self.login()
        self.add("A", due="2099-01-01")
        self.add("B", due="2099-02-01")
        a_id = self.sheet.rows[1][0]
        self.client.post(f"/toggle/{a_id}", data={"csrf": self.csrf()})
        self.assertEqual(self.sheet.rows[1][4], "済")
        self.assertRegex(self.sheet.rows[1][9], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")  # 完了日時
        titles = re.findall(r'<div class="title">(.*?)</div>', self.client.get("/").get_data(as_text=True))
        self.assertEqual(titles, ["B"])  # 課題2：完了したものは一覧に出さず「やったこと」へ
        self.assertIn(">A</div>", self.client.get("/done").get_data(as_text=True))
        self.client.post(f"/toggle/{a_id}", data={"csrf": self.csrf()})
        self.assertEqual(self.sheet.rows[1][4], "")
        self.assertEqual(self.sheet.rows[1][9], "")  # 戻すと完了日時も消える

    def test_T9_削除(self):
        self.login()
        self.add("消す")
        self.add("残す")
        self.client.post(f"/delete/{self.sheet.rows[1][0]}", data={"csrf": self.csrf()})
        self.assertEqual([r[1] for r in self.sheet.rows[1:]], ["残す"])

    def test_T10_CSRFトークンなし(self):
        self.login()
        r = self.client.post("/new", data={"title": "いたずら"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(self.sheet.rows), 1)

    def test_T12_scriptは文字のまま(self):
        self.login()
        self.add("<script>alert(1)</script>")
        html = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_見つからないID(self):
        self.login()
        r = self.client.get("/edit/nothing")
        self.assertIn("見つかりません", r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
