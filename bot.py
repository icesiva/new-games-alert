#!/usr/bin/env python3
"""บอทปฏิทินเกมมือถือและ PC ที่กำลังจะเปิด / เปิดลงทะเบียนล่วงหน้า โซนไทย SEA และ Global
ใช้เฉพาะ standard library (Python 3.9 ขึ้นไป) ไม่ต้อง pip install

  python bot.py --dry-run    แสดงผลบนจอ ไม่ส่ง ไม่บันทึก
  python bot.py              ส่งข่าวใหม่ 1 รอบ
  python bot.py --loop 60    วนทำงานทุก 60 นาที
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
TZ = timezone(timedelta(hours=7))
UA = "Mozilla/5.0 (compatible; MobileGameNewsBot/1.0)"
MAX_AGE_DAYS = 7      # เอาเฉพาะข่าวไม่เกินกี่วัน
MAX_PER_RUN = 15      # ส่งสูงสุดกี่เกมต่อรอบ
REMIND_DAYS = 1       # แจ้งซ้ำล่วงหน้ากี่วันก่อนวันเปิด
REMIND_FROM_HOUR = 9  # ไม่แจ้งซ้ำก่อนกี่โมง (เวลาไทย) จะได้ไม่เด้งกลางดึก

# (คำค้น, ภาษา, ประเทศ, ceid) ของ Google News RSS แก้/เพิ่มได้ตามต้องการ
QUERIES = [
    ("เกมมือถือ เปิดลงทะเบียนล่วงหน้า", "th", "TH", "TH:th"),
    ("เกมมือถือใหม่ เปิดให้บริการ", "th", "TH", "TH:th"),
    ("เกมมือถือ กำหนดเปิด SEA", "th", "TH", "TH:th"),
    ('"mobile game" "pre-registration" (SEA OR "Southeast Asia" OR Thailand)', "en-SG", "SG", "SG:en"),
    ('"mobile game" "global launch" OR "release date" Android iOS', "en-US", "US", "US:en"),
    ("เกม PC ใหม่ กำหนดวางจำหน่าย", "th", "TH", "TH:th"),
    ("เกมออนไลน์ PC เปิดลงทะเบียนล่วงหน้า", "th", "TH", "TH:th"),
    ('"PC game" "release date" (Steam OR "pre-registration")', "en-US", "US", "US:en"),
    ('game PC "Southeast Asia" ("release date" OR "pre-registration")', "en-SG", "SG", "SG:en"),
]


def rx(pattern):
    return re.compile(pattern, re.IGNORECASE)


MOBILE = rx(r"มือถือ|สมาร์ทโฟน|\bmobile\b|\bandroid\b|\bios\b|app store|play store|google play")
PC = rx(r"(?<![A-Za-z])PC(?![A-Za-z])|(?<![A-Za-z])steam(?![A-Za-z])|พีซี|เกมคอม|windows|epic games store")
GAME = rx(r"เกม|\bgames?\b|gaming|rpg|moba|gacha")
# "เปิด" มีคำว่า "ปิด" ซ้อนอยู่ จึงต้องกันด้วย (?<!เ)
SHUTDOWN = rx(r"(?<!เ)ปิดให้บริการ|(?<!เ)ปิดตัว|ยุติ(การ)?ให้บริการ|(?<!เ)ปิดเซิร์ฟ|"
              r"end of service|shut(ting|s)? ?down|\bsunset(ting)?\b|\bdelisted\b")
STATUS = [  # ลำดับสำคัญ: อันแรกที่ตรงชนะ
    ("🟡 ลงทะเบียนล่วงหน้า", rx(r"ลงทะเบียนล่วงหน้า|pre[- ]?regist|pre[- ]?order")),
    ("🧪 ช่วงทดสอบ", rx(r"\bCBT\b|\bOBT\b|closed beta|open beta|soft[- ]?launch|ทดสอบ(เกม|ระบบ|รอบ)|เปิดทดสอบ")),
    ("🔵 มีกำหนดเปิด / กำลังจะเปิด", rx(
        r"กำหนด(การ)?(วัน)?(เปิด|วางจำหน่าย)|เตรียม(พร้อม)?เปิด|จ่อเปิด|ใกล้เปิด|เตรียมลง|"
        r"(จะ|พร้อม)เปิด|release date|coming soon|launch(es|ing)? (on|in|this|next)|"
        r"(will|set to|slated to) (be )?(launch|releas|arriv)|announce[sd]? .*(launch|release) date")),
    ("🟢 เปิดแล้ว", rx(
        r"เปิดให้(บริการ|เล่น|ดาวน์โหลด|มันส์)|เปิดแล้ว|เปิดตัว|วางจำหน่ายแล้ว|"
        r"out now|now (available|live|out)|officially launch|launche[sd]\b|has launched|goes live")),
]
REGIONS = [
    ("ไทย", rx(r"ประเทศไทย|(เซิร์ฟ(เวอร์)?|โซน) ?ไทย|\bthailand\b|thai server")),
    ("SEA", rx(r"\bSEA\b|southeast asia|south[- ]east asia|เอเชียตะวันออกเฉียงใต้|อาเซียน")),
    ("Global", rx(r"\bglobal\b|worldwide|ทั่วโลก|โกลบอล")),
]
# ตลาดที่ไม่ต้องการ: ตัดทิ้งถ้าข่าวไม่ได้พูดถึงไทย/SEA/Global เลย
OTHER_MARKET = rx(r"เฉพาะ(จีน|ญี่ปุ่น|เกาหลี|ไต้หวัน)|เซิร์ฟ(เวอร์)? ?(จีน|ญี่ปุ่น|เกาหลี|ไต้หวัน)|"
                  r"(china|japan|korea|taiwan|japanese|chinese|korean)([- ]only| server| release| launch)|"
                  r"(launch|release)\w* (only )?in (china|japan|korea|taiwan|india)")
NO_THAI = rx(r"(ไม่(มี|รองรับ)|ยังไม่(มี|รองรับ))\s*(ซับ|เมนู)?\s*ภาษาไทย|"
             r"(no|without|lacks?) thai (language|support|sub)")
HAS_THAI = rx(r"(รองรับ|มี|พร้อม)\s*(ซับ|เมนู|คำบรรยาย)?\s*ภาษาไทย|ภาษาไทย(เต็มรูปแบบ|ทั้งเกม|แล้ว)|"
              r"thai (language|localization|subtitles?|support)|support(s|ing)? thai")


@dataclass
class News:
    title: str
    link: str
    source: str
    summary: str
    published: datetime
    status: str = ""
    platform: str = ""
    launch: str = ""      # วันเปิด (ข้อความพร้อมแสดง)
    prereg: str = ""      # วันเปิดลงทะเบียนล่วงหน้า
    test: str = ""        # วันทดสอบ
    other: str = ""       # วันที่ที่ระบุชนิดไม่ได้
    name: str = ""        # ชื่อเกม (เท่าที่หาได้)
    matched: bool = False
    region: str = ""
    thai: str = ""
    store: str = ""

    @property
    def key(self):
        norm = re.sub(r"\W+", "", self.title.lower())
        return hashlib.sha256(norm.encode()).hexdigest()

    @property
    def game_key(self):
        """กันแจ้งเกมเดิมซ้ำจากหลายสำนักข่าว ใช้เมื่อมั่นใจชื่อเกม หรือมีวันที่ประกอบ"""
        dates = (self.launch + self.prereg + self.test).replace(" (App Store)", "")
        if not words(self.name) or not (self.matched or dates):
            return None
        return "game:" + "|".join([words(self.name), self.status, dates])


def http(url, payload=None, headers=None, timeout=20):
    data = json.dumps(payload).encode() if payload is not None else None
    h = {"User-Agent": UA, **(headers or {})}
    if data:
        h["Content-Type"] = "application/json"
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
        return r.read()


# ---------- ดึงและกรองข่าว ----------
def parse_rss(xml_bytes):
    items = []
    for it in ET.fromstring(xml_bytes).iter("item"):
        title = (it.findtext("title") or "").strip()
        source = (it.findtext("source") or "").strip()
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        try:
            published = parsedate_to_datetime(it.findtext("pubDate"))
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        summary = re.sub(r"<[^>]+>|&nbsp;", " ", it.findtext("description") or "")
        link = (it.findtext("link") or "").strip()
        if title and link:
            items.append(News(title, link, source, summary, published))
    return items


def fetch_news():
    items, ok = [], 0
    for query, hl, gl, ceid in QUERIES:
        params = urllib.parse.urlencode(
            {"q": f"{query} when:{MAX_AGE_DAYS}d", "hl": hl, "gl": gl, "ceid": ceid})
        try:
            items += parse_rss(http("https://news.google.com/rss/search?" + params))
            ok += 1
        except Exception as e:
            print(f"[warn] ดึงข่าวไม่ได้ ({query}): {e}", file=sys.stderr)
        time.sleep(1)
    if not ok:
        raise RuntimeError("ดึงข่าวไม่ได้เลยสักแหล่ง ตรวจอินเทอร์เน็ต/พร็อกซี")
    return items


# ---------- อ่านวันที่จากหัวข่าว ----------
TH_MONTHS = [("มกราคม", "ม.ค."), ("กุมภาพันธ์", "ก.พ."), ("มีนาคม", "มี.ค."), ("เมษายน", "เม.ย."),
             ("พฤษภาคม", "พ.ค."), ("มิถุนายน", "มิ.ย."), ("กรกฎาคม", "ก.ค."), ("สิงหาคม", "ส.ค."),
             ("กันยายน", "ก.ย."), ("ตุลาคม", "ต.ค."), ("พฤศจิกายน", "พ.ย."), ("ธันวาคม", "ธ.ค.")]
EN_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_TH = "|".join(re.escape(m) for pair in TH_MONTHS for m in pair)
_EN = (r"(?<![A-Za-z])(?:January|February|March|April|May|June|July|August|September|October|November|"
       r"December|(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.?)(?![A-Za-z])")
DATE = rx(
    rf"(?<!\d)(?P<d1>\d{{1,2}})\s*(?P<th>{_TH})(?:\s*(?P<y1>25\d\d|20\d\d|[67]\d(?!\d)))?"
    rf"|(?P<en2>{_EN})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?!\d)(?:,?\s*(?P<y2>20\d\d))?"
    rf"|(?<!\d)(?P<d3>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<en3>{_EN})(?:,?\s*(?P<y3>20\d\d))?")
DATE_KIND = [
    ("prereg", rx(r"ลงทะเบียน|pre[- ]?regist|pre[- ]?order")),
    ("test", rx(r"ทดสอบ|\bCBT\b|\bOBT\b|beta|soft[- ]?launch")),
    ("launch", rx(r"เปิดให้|เปิดจริง|เปิดเกม|เปิดตัว|เตรียมเปิด|จะเปิด|กำหนดเปิด|วางจำหน่าย|"
                  r"launch|release|arriv|coming|out on")),
]


def find_dates(text, published):
    """คืน [(ชนิด, วันที่)] ชนิด: prereg / test / launch / other"""
    out, prev_end = [], 0
    for m in DATE.finditer(text):
        g = m.groupdict()
        day = int(g["d1"] or g["d2"] or g["d3"])
        if g["th"]:
            month = next(i for i, pair in enumerate(TH_MONTHS, 1) if g["th"] in pair)
        else:
            month = EN_MONTHS.index((g["en2"] or g["en3"])[:3].lower()) + 1
        raw = g["y1"] or g["y2"] or g["y3"]
        year = int(raw) if raw else published.year
        if raw and year < 100:
            year += 2500          # 69 -> พ.ศ. 2569
        if year > 2400:
            year -= 543
        try:
            date = datetime(year, month, day).date()
            if not raw and date < published.date() - timedelta(days=60):
                date = date.replace(year=year + 1)
        except ValueError:
            continue
        # ชนิดของวันที่ = คำสำคัญที่อยู่ใกล้ก่อนหน้าวันที่ที่สุด ถ้าไม่มีจึงดูคำที่ตามหลัง
        before = text[max(prev_end, m.start() - 60):m.start()]
        after = text[m.end():m.end() + 30]
        hits = [(h.end(), kind) for kind, p in DATE_KIND for h in p.finditer(before)]
        if hits:
            kind = max(hits)[1]
        else:
            ahead = [(h.start(), kind) for kind, p in DATE_KIND for h in p.finditer(after)]
            kind = min(ahead)[1] if ahead else "other"
        out.append((kind, date))
        prev_end = m.end()
    return out


def classify(n, now=None):
    """คืน True ถ้าเป็นเกมที่ยังไม่เปิด / กำลังจะมา พร้อมเติมสถานะ แพลตฟอร์ม โซน และวันที่"""
    now = now or datetime.now(timezone.utc)
    if now - n.published > timedelta(days=MAX_AGE_DAYS):
        return False
    text = f"{n.title} {n.summary}"
    platforms = [label for label, p in (("มือถือ", MOBILE), ("PC", PC)) if p.search(text)]
    if SHUTDOWN.search(n.title) or not (platforms and GAME.search(text)):
        return False
    # ดูสถานะจากหัวข่าวก่อน แล้วค่อยดูเนื้อย่อ
    for part in (n.title, n.summary):
        n.status = next((label for label, p in STATUS if p.search(part)), "")
        if n.status:
            break
    if not n.status:
        return False
    today = now.astimezone(TZ).date()
    found = find_dates(n.title, n.published.astimezone(TZ)) or find_dates(n.summary, n.published.astimezone(TZ))
    for kind, date in found:
        if not getattr(n, kind):
            setattr(n, kind, f"{date:%d/%m/%Y}")
    launches = [d for k, d in found if k == "launch"]
    if launches and launches[0] < today:
        return False  # เปิดไปแล้ว
    if "เปิดแล้ว" in n.status:
        if not (launches and launches[0] > today):
            return False
        n.status = "🔵 มีกำหนดเปิด / กำลังจะเปิด"
    regions = [name for name, p in REGIONS if p.search(text)]
    if not regions and OTHER_MARKET.search(text):
        return False
    n.region = ", ".join(regions) or "ไม่ระบุ"
    n.platform = " / ".join(platforms)
    names = candidate_names(n.title)
    n.name = names[0] if names else ""
    return True


# ---------- ตรวจภาษาไทย ----------
def words(s):
    return " ".join(re.findall(r"[a-z0-9]+", s.lower()))


def candidate_names(title):
    """เดาชื่อเกมจากหัวข่าว: ข้อความในเครื่องหมายคำพูด และกลุ่มคำภาษาอังกฤษ"""
    quoted = re.findall(r"[\"“‘「『《]([^\"”’」』》]{3,60})[\"”’」』》]", title)
    latin = re.findall(r"[A-Za-z0-9][A-Za-z0-9 :'&.\-]{2,}", title)
    noise = rx(r"\b(pre[- ]?registration|pre[- ]?register|pre[- ]?order|mobile|games?|android|ios|pc|"
               r"sea|global|southeast asia|thailand|launch(es|ed|ing)?|release[sd]?|date|opens?|now|"
               r"available|announces?|officially|cbt|obt|on|for|in|the new|steam|windows|playstation|ps[45]|"
               r"xbox|nintendo|switch|epic games store|beta|soft|january|february|march|april|may|june|"
               r"july|august|september|october|november|december)\b")
    out = []
    for c in quoted + latin:
        c = re.sub(r"\s+", " ", noise.sub("|", c))
        for piece in c.split("|"):
            piece = piece.strip(" :-.'&")
            if len(words(piece)) >= 4 and piece not in out:
                out.append(piece)
    return out[:3]


def match_app(results, title):
    """จับคู่แบบเข้มงวด: ชื่อแอป (หรือชื่อหลักก่อน : / -) ต้องปรากฏในหัวข่าวแบบเต็มคำ"""
    haystack = f" {words(title)} "
    best, best_len = None, 0
    for app in results:
        if "6014" not in app.get("genreIds", []):  # 6014 = หมวด Games
            continue
        name = app.get("trackName", "")
        main = re.split(r"\s*[:：|(]|\s[-–—]\s", name)[0]
        for variant in (words(name), words(main)):
            # ชื่อคำเดียวสั้นๆ เสี่ยงจับผิดเกม จึงไม่ใช้
            if (len(variant) >= 8 or " " in variant) and f" {variant} " in haystack and len(variant) > best_len:
                best, best_len = app, len(variant)
    return best


_cache = {}


def itunes_search(term, country):
    if (term, country) not in _cache:
        q = urllib.parse.urlencode({"term": term, "country": country, "entity": "software", "limit": 10})
        time.sleep(3.1)  # Apple จำกัดราว 20 คำขอ/นาที
        _cache[(term, country)] = json.loads(http("https://itunes.apple.com/search?" + q))["results"]
    return _cache[(term, country)]


def find_app(title):
    for term in candidate_names(title):
        for country in ("th", "us"):
            try:
                app = match_app(itunes_search(term, country), title)
            except Exception as e:
                print(f"[warn] ค้น App Store ไม่ได้ ({term}): {e}", file=sys.stderr)
                return None
            if app:
                return app
    return None


def check_thai(n, app, now=None):
    now = now or datetime.now(timezone.utc)
    text = f"{n.title} {n.summary}"
    langs = [c.upper() for c in (app or {}).get("languageCodesISO2A", [])]
    if app:
        n.name, n.matched = app.get("trackName", n.name), True
        n.store = app.get("trackViewUrl", "")
        try:
            rel = datetime.fromisoformat(app["releaseDate"].replace("Z", "+00:00"))
            if rel > now and not n.launch:
                n.launch = f"{rel.astimezone(TZ):%d/%m/%Y} (App Store)"
        except (KeyError, ValueError):
            pass
    if NO_THAI.search(text):
        n.thai = "❌ ไม่มี (ตามข่าว)"
    elif "TH" in langs:
        n.thai = "✅ มี (App Store iOS)"
    elif HAS_THAI.search(text):
        n.thai = "✅ มี (ตามข่าว)"
    elif langs:
        n.thai = "❌ ไม่พบใน App Store iOS"
    else:
        n.thai = "❓ ยังไม่ทราบ"


# ---------- ส่งแจ้งเตือน ----------
def format_news(n):
    """ข้อความสั้น: ชื่อเกม วันเปิด/ลงทะเบียน โซน ภาษาไทย ลิงก์"""
    title = n.name if n.matched else (n.title if len(n.title) <= 110 else n.title[:109] + "…")
    lines = [f"🎮 {title} [{n.platform}]"]
    if n.launch:
        lines.append(f"📅 เปิด: {n.launch}")
    elif "เปิดแล้ว" not in n.status:
        lines.append("📅 เปิด: ยังไม่พบวันที่")
    if n.prereg:
        lines.append(f"📝 ลงทะเบียนล่วงหน้า (วันที่ในข่าว): {n.prereg}")
    elif "ลงทะเบียน" in n.status:
        lines.append("📝 ลงทะเบียนล่วงหน้า: มีข่าวเปิดรับ (ไม่พบวันที่)")
    if n.test:
        lines.append(f"🧪 ทดสอบ: {n.test}")
    elif "ทดสอบ" in n.status:
        lines.append("🧪 ช่วงทดสอบ (ไม่พบวันที่)")
    if n.other:
        lines.append(f"🗓 วันที่ในข่าว: {n.other}")
    lines.append(f"🌏 โซน: {n.region}")
    lines.append(f"🇹🇭 ภาษาไทย: {n.thai}")
    if n.store:
        lines.append(f"🍎 {n.store}")
    lines.append(f"🔗 {n.link}")
    return "\n".join(lines)


def configured_channels():
    """คืนรายการ (ชื่อ, ฟังก์ชันส่ง, ความยาวสูงสุดต่อข้อความ)"""
    env, out = os.environ.get, []
    if env("DISCORD_WEBHOOK_URL"):
        out.append(("discord", lambda t: http(
            env("DISCORD_WEBHOOK_URL"),
            {"content": t, "allowed_mentions": {"parse": []}}), 2000))
    if env("TELEGRAM_BOT_TOKEN") and env("TELEGRAM_CHAT_ID"):
        out.append(("telegram", lambda t: http(
            f"https://api.telegram.org/bot{env('TELEGRAM_BOT_TOKEN')}/sendMessage",
            {"chat_id": env("TELEGRAM_CHAT_ID"), "text": t,
             "link_preview_options": {"is_disabled": True}}), 4096))
    if env("LINE_CHANNEL_TOKEN") and env("LINE_TO"):
        out.append(("line", lambda t: http(
            "https://api.line.me/v2/bot/message/push",
            {"to": env("LINE_TO"), "messages": [{"type": "text", "text": t}]},
            {"Authorization": f"Bearer {env('LINE_CHANNEL_TOKEN')}"}), 4900))
    return out


def send_heartbeat(found, now=None):
    """ข้อความเงียบ (ไม่มีเสียง) บอกว่าบอทยังทำงาน ส่งเฉพาะ Telegram"""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    now = (now or datetime.now(timezone.utc)).astimezone(TZ)
    http(f"https://api.telegram.org/bot{token}/sendMessage",
         {"chat_id": chat, "disable_notification": True,
          "text": f"✅ เช็คแล้ว {now:%d/%m %H:%M} น. ยังไม่มีเกมใหม่ (ข่าวเข้าเงื่อนไข {found} ข่าว)"})


def pack(items, limit, fmt=None):
    """รวมหลายข่าวในข้อความเดียว (ประหยัดโควตา LINE) คืน [(ข้อความ, [ข่าว])]"""
    batches, text, group = [], "", []
    for n in items:
        block = (fmt or format_news)(n)
        if len(block) > limit:  # ลิงก์ยาวผิดปกติ: ตัดให้พอดี
            block = block[: limit - 1] + "…"
        joined = f"{text}\n\n{block}" if text else block
        if len(joined) > limit:
            batches.append((text, group))
            text, group = block, [n]
        else:
            text, group = joined, group + [n]
    if group:
        batches.append((text, group))
    return batches


# ---------- ฐานข้อมูลกันส่งซ้ำ (แยกตามช่องทาง) ----------
def open_db(path):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS sent (key TEXT, channel TEXT, at TEXT, PRIMARY KEY (key, channel))")
    db.execute(WATCH_SCHEMA)
    return db


WATCH_SCHEMA = """CREATE TABLE IF NOT EXISTS watch (
    key TEXT PRIMARY KEY, title TEXT, platform TEXT, region TEXT, thai TEXT,
    link TEXT, store TEXT, launch TEXT, updated TEXT)"""


def launch_date(n):
    """แปลงวันเปิดของข่าว (dd/mm/yyyy ...) เป็น date หรือ None"""
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", n.launch or "")
    try:
        return datetime(int(m[3]), int(m[2]), int(m[1])).date() if m else None
    except ValueError:
        return None


def watch_key(n):
    return "watch:" + (words(n.name) or n.key)


def update_watch(db, items, today):
    """จดเกมที่มีวันเปิดในอนาคตไว้ แม้เคยแจ้งไปแล้ว เพื่อใช้แจ้งซ้ำก่อนเปิด"""
    now = datetime.now(TZ).isoformat()
    for n in items:
        d = launch_date(n)
        if not d or d < today:
            continue
        title = n.name if n.matched else (n.title if len(n.title) <= 110 else n.title[:109] + "…")
        db.execute(
            """INSERT INTO watch VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(key) DO UPDATE SET title=excluded.title, platform=excluded.platform,
                 region=excluded.region, link=excluded.link, launch=excluded.launch, updated=excluded.updated,
                 thai=CASE WHEN excluded.thai<>'' THEN excluded.thai ELSE watch.thai END,
                 store=CASE WHEN excluded.store<>'' THEN excluded.store ELSE watch.store END""",
            (watch_key(n), title, n.platform, n.region, n.thai, n.link, n.store, d.isoformat(), now))
    # ลบเกมที่เปิดไปนานแล้วออก ไม่ให้ตารางโตไม่หยุด
    db.execute("DELETE FROM watch WHERE launch < ?", ((today - timedelta(days=7)).isoformat(),))
    db.commit()


@dataclass
class Reminder:
    key: str        # remind:<เกม>:<วันเปิด> เปลี่ยนวันเปิด = แจ้งใหม่ได้อีกครั้ง
    title: str
    platform: str
    region: str
    thai: str
    link: str
    store: str
    launch: str
    days_left: int


def due_reminders(db, now=None):
    now = (now or datetime.now(timezone.utc)).astimezone(TZ)
    if now.hour < REMIND_FROM_HOUR:
        return []
    out = []
    for key, title, plat, region, thai, link, store, launch in db.execute(
            "SELECT key, title, platform, region, thai, link, store, launch FROM watch ORDER BY launch"):
        left = (datetime.fromisoformat(launch).date() - now.date()).days
        if 0 <= left <= REMIND_DAYS:
            out.append(Reminder(f"remind:{key}:{launch}", title, plat, region, thai or "❓ ยังไม่ทราบ",
                                link, store, datetime.fromisoformat(launch).strftime("%d/%m/%Y"), left))
    return out


def format_reminder(r):
    when = "พรุ่งนี้" if r.days_left == 1 else "วันนี้"
    lines = [f"⏰ {when}เปิดให้เล่น! 🎮 {r.title} [{r.platform}]",
             f"📅 เปิด: {r.launch}",
             f"🌏 โซน: {r.region}",
             f"🇹🇭 ภาษาไทย: {r.thai}"]
    if r.store:
        lines.append(f"🍎 {r.store}")
    lines.append(f"🔗 {r.link}")
    return "\n".join(lines)


def is_sent(db, key, channel):
    return db.execute("SELECT 1 FROM sent WHERE key=? AND channel=?", (key, channel)).fetchone() is not None


def mark(db, keys, channels):
    now = datetime.now(TZ).isoformat()
    db.executemany("INSERT OR IGNORE INTO sent VALUES (?,?,?)", [(k, c, now) for k in keys for c in channels])
    db.commit()


def run_once(db, dry_run, now=None):
    channels = [] if dry_run else configured_channels()
    if not dry_run and not channels:
        print("ยังไม่ได้ตั้งค่าช่องทางส่ง จึงทำงานแบบ dry-run")
        dry_run = True
    names = [c[0] for c in channels]
    found = {}
    for n in fetch_news():
        if n.key not in found and classify(n):
            found[n.key] = n
    fresh = [n for n in found.values() if dry_run or any(not is_sent(db, n.key, c) for c in names)]
    # ที่มีวันเปิดขึ้นก่อน ตามด้วยโซนไทย/SEA แล้วข่าวใหม่
    fresh.sort(key=lambda n: (bool(n.launch or n.prereg), "ไทย" in n.region or "SEA" in n.region,
                              n.published), reverse=True)
    picked, seen = [], set()
    for n in fresh:
        if len(picked) >= MAX_PER_RUN:
            break
        # ค้น App Store เฉพาะข่าวเกมมือถือ
        check_thai(n, find_app(n.title) if "มือถือ" in n.platform else None)
        gk = n.game_key
        if gk:
            old = [c for c in names if is_sent(db, gk, c)]
            if gk in seen or (names and len(old) == len(names)):
                if not dry_run and gk not in seen:  # เคยแจ้งแล้ว จดหัวข่าวนี้ไว้ด้วย
                    mark(db, [n.key], names)
                continue
            seen.add(gk)
        picked.append(n)
    fresh = picked
    if not dry_run:
        update_watch(db, found.values(), (now or datetime.now(timezone.utc)).astimezone(TZ).date())
    reminders = due_reminders(db, now)
    print(f"พบข่าวเข้าเงื่อนไข {len(found)} ข่าว จะแสดง/ส่ง {len(fresh)} ข่าว, แจ้งซ้ำใกล้เปิด {len(reminders)} เกม")
    if dry_run:
        for n in fresh:
            print("\n" + format_news(n))
        for r in reminders:
            print("\n" + format_reminder(r))
        return
    failed = []
    # รอบที่ Telegram ไม่มีอะไรใหม่ (ทั้งข่าวและแจ้งซ้ำ) ให้ส่งข้อความเช็คแทน
    if "telegram" in names and all(is_sent(db, n.key, "telegram") for n in fresh) \
            and all(is_sent(db, r.key, "telegram") for r in reminders):
        try:
            send_heartbeat(len(found))
        except Exception as e:
            print(f"[error] ส่งข้อความเช็คไม่สำเร็จ: {e}", file=sys.stderr)
            failed.append("telegram (ข้อความเช็ค)")
    for name, send, limit in channels:
        pending = [n for n in fresh if not is_sent(db, n.key, name)]
        for text, group in pack(pending, limit):
            try:
                send(text)
            except Exception as e:  # ไม่บันทึก จะลองใหม่รอบหน้า
                print(f"[error] ส่ง {name} ไม่สำเร็จ: {e}", file=sys.stderr)
                failed.append(name)
                break
            mark(db, [k for n in group for k in (n.key, n.game_key) if k], [name])
            time.sleep(1.5)
        due = [r for r in reminders if not is_sent(db, r.key, name)]
        for text, group in pack(due, limit, format_reminder):
            try:
                send(text)
            except Exception as e:
                print(f"[error] ส่งแจ้งซ้ำ {name} ไม่สำเร็จ: {e}", file=sys.stderr)
                failed.append(name)
                break
            mark(db, [r.key for r in group], [name])
            time.sleep(1.5)
    if failed:  # ให้ exit code ไม่เป็น 0 เพื่อให้ GitHub Actions แจ้งว่ารันพลาด
        raise RuntimeError("ส่งไม่สำเร็จ: " + ", ".join(failed))


def load_env(path):
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # กันภาษาไทยเพี้ยนบน Windows
    ap = argparse.ArgumentParser(description="บอทแจ้งข่าวเกมมือถือใหม่")
    ap.add_argument("--dry-run", action="store_true", help="แสดงผลอย่างเดียว")
    ap.add_argument("--loop", type=int, metavar="นาที", help="วนทำงานทุกกี่นาที (ขั้นต่ำ 10)")
    args = ap.parse_args()
    load_env(BASE / ".env")
    db = open_db(BASE / "sent.db")
    while True:
        _cache.clear()
        try:
            run_once(db, args.dry_run)
        except Exception as e:
            print(f"[error] {e}", file=sys.stderr)
            if not args.loop:
                sys.exit(1)
        if not args.loop:
            break
        time.sleep(max(args.loop, 10) * 60)


if __name__ == "__main__":
    main()
