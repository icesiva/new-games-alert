"""ทดสอบแบบออฟไลน์ด้วยข้อมูลสมมติ:  python -m unittest test_bot -v"""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import bot

NOW = datetime.now(timezone.utc)


def news(title, summary="", age=1):
    return bot.News(title, "https://example.com/" + str(abs(hash(title))), "ตัวอย่าง", summary,
                    NOW - timedelta(days=age))


def app(name="Dragon Sample", langs=("EN", "TH"), days=10):
    return {"trackName": name, "genreIds": ["6014"], "languageCodesISO2A": list(langs),
            "releaseDate": (NOW + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "trackViewUrl": "https://example.com/app"}


class ClassifyTest(unittest.TestCase):
    def test_statuses(self):
        cases = {
            "Dragon Sample เกมมือถือใหม่ เปิดลงทะเบียนล่วงหน้าโซน SEA": "ลงทะเบียน",
            "Dragon Sample เกมมือถือ เปิดให้บริการแล้ววันนี้": "เปิดแล้ว",
            "Dragon Sample เกมมือถือ กำหนดเปิด 5 ธันวาคม": "มีกำหนด",
            "Dragon Sample mobile game launches on December 5 worldwide": "มีกำหนด",
            "Dragon Sample mobile game open beta begins": "ทดสอบ",
        }
        for title, expected in cases.items():
            n = news(title)
            self.assertTrue(bot.classify(n), title)
            self.assertIn(expected, n.status, title)

    def test_rejects(self):
        for n in (news("Dragon Sample เกมมือถือ ประกาศปิดให้บริการ"),
                  news("Dragon Sample mobile game shutting down after global launch"),
                  news("Dragon Sample mobile game launches in Japan"),
                  news("สมาร์ทโฟนรุ่นใหม่ เปิดตัวแล้ว"),
                  news("Dragon Sample เกมมือถือ เปิดแล้ว", age=30)):
            self.assertFalse(bot.classify(n), n.title)

    def test_region(self):
        n = news("Dragon Sample เกมมือถือ เปิดแล้วในประเทศไทย และ SEA")
        bot.classify(n)
        self.assertEqual(n.region, "ไทย, SEA")


class ThaiTest(unittest.TestCase):
    def check(self, title, a):
        n = news(title)
        bot.check_thai(n, a)
        return n.thai

    def test_results(self):
        self.assertIn("✅", self.check("X", app()))
        self.assertIn("❌", self.check("X", app(langs=["EN"])))
        self.assertIn("ตามข่าว", self.check("X รองรับภาษาไทย", app(langs=["EN"])))
        self.assertIn("❌", self.check("X ยังไม่รองรับภาษาไทย", None))
        self.assertIn("❓", self.check("X", None))
        self.assertIn("❓", self.check("X", app(langs=[])))

    def test_match_is_strict(self):
        title = "Dragon Sample เปิดลงทะเบียนล่วงหน้า"
        self.assertIsNotNone(bot.match_app([app("Dragon Sample: Legends")], title))
        self.assertIsNone(bot.match_app([app("Dragon")], title))
        self.assertIsNone(bot.match_app([app("Other Game")], title))
        self.assertIsNone(bot.match_app([dict(app(), genreIds=["6002"])], title))

    def test_candidate_names(self):
        names = bot.candidate_names("เกมมือถือ Dragon Sample เปิดลงทะเบียนโซน SEA บน iOS Android")
        self.assertEqual(names, ["Dragon Sample"])


class PipelineTest(unittest.TestCase):
    RSS = f"""<rss><channel><item>
    <title>Dragon Sample เกมมือถือ เปิดลงทะเบียนล่วงหน้า SEA - ตัวอย่าง</title>
    <link>https://example.com/1</link><source url="https://example.com">ตัวอย่าง</source>
    <pubDate>{NOW.strftime('%a, %d %b %Y %H:%M:%S GMT')}</pubDate>
    <description>&lt;a href="x"&gt;ข่าว&lt;/a&gt;</description></item></channel></rss>""".encode()

    def run_bot(self, db, send):
        with mock.patch.object(bot, "fetch_news", lambda: bot.parse_rss(self.RSS) * 2), \
             mock.patch.object(bot, "find_app", lambda t: app()), \
             mock.patch.object(bot, "configured_channels", lambda: [("fake", send, 2000)]), \
             mock.patch.object(bot.time, "sleep", lambda s: None):
            bot.run_once(db, False)

    def test_no_duplicate_and_retry(self):
        db = bot.open_db(":memory:")
        sent = []

        def fail(text):
            raise OSError("จำลองเน็ตล่ม")

        with self.assertRaises(RuntimeError):  # ส่งไม่ได้ ต้องแจ้งพลาดและไม่บันทึก
            self.run_bot(db, fail)
        self.run_bot(db, sent.append)    # รอบถัดมาส่งได้
        self.run_bot(db, sent.append)    # ต้องไม่ส่งซ้ำ
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].count("🎮"), 1)
        self.assertIn("✅ มีภาษาไทย", sent[0])
        self.assertNotIn(" - ตัวอย่าง", sent[0])

    def test_pack_limit(self):
        items = [news("A" * 300) for _ in range(8)]
        for text, _ in bot.pack(items, 1000):
            self.assertLessEqual(len(text), 1000)
        self.assertEqual(sum(len(g) for _, g in bot.pack(items, 1000)), 8)


if __name__ == "__main__":
    unittest.main()
