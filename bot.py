#!/usr/bin/env python3
"""บอทแจ้งข่าวเกมมือถือเปิดใหม่ / ใกล้เปิด โซนไทย SEA และ Global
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
MAX_PER_RUN = 10      # ส่งสูงสุดกี่ข่าวต่อรอบ

# (คำค้น, ภาษา, ประเทศ, ceid) ของ Google News RSS แก้/เพิ่มได้ตามต้องการ
QUERIES = [
    ("เกมมือถือ เปิดลงทะเบียนล่วงหน้า", "th", "TH", "TH:th"),
    ("เกมมือถือใหม่ เปิดให้บริการ", "th", "TH", "TH:th"),
    ("เกมมือถือ กำหนดเปิด SEA", "th", "TH", "TH:th"),
    ('"mobile game" "pre-registration" (SEA OR "Southeast Asia" OR Thailand)', "en-SG", "SG", "SG:en"),
    ('"mobile game" "global launch" OR "release date" Android iOS', "en-US", "US", "US:en"),
]


def rx(pattern):
    return re.compile(pattern, re.IGNORECASE)


MOBILE = rx(r"มือถือ|สมาร์ทโฟน|\bmobile\b|\bandroid\b|\bios\b|app store|play store|google play")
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
    region: str = ""
    thai: str = ""
    store: str = ""

    @property
    def key(self):
        norm = re.sub(r"\W+", "", self.title.lower())
        return hashlib.sha256(norm.encode()).hexdigest()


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


def classify(n, now=None):
    """คืน True ถ้าเป็นข่าวที่ต้องการ พร้อมเติมสถานะและโซน"""
    now = now or datetime.now(timezone.utc)
    if now - n.published > timedelta(days=MAX_AGE_DAYS):
        return False
    text = f"{n.title} {n.summary}"
    if SHUTDOWN.search(n.title) or not (MOBILE.search(text) and GAME.search(text)):
        return False
    # ดูสถานะจากหัวข่าวก่อน แล้วค่อยดูเนื้อย่อ
    for part in (n.title, n.summary):
        n.status = next((label for label, p in STATUS if p.search(part)), "")
        if n.status:
            break
    if not n.status:
        return False
    regions = [name for name, p in REGIONS if p.search(text)]
    if not regions and OTHER_MARKET.search(text):
        return False
    n.region = ", ".join(regions) or "ไม่ระบุ (ตรวจในข่าว)"
    return True


# ---------- ตรวจภาษาไทยจาก App Store ----------
def words(s):
    return " ".join(re.findall(r"[a-z0-9]+", s.lower()))


def candidate_names(title):
    """เดาชื่อเกมจากหัวข่าว: ข้อความในเครื่องหมายคำพูด และกลุ่มคำภาษาอังกฤษ"""
    quoted = re.findall(r"[\"“‘「『《]([^\"”’」』》]{3,60})[\"”’」』》]", title)
    latin = re.findall(r"[A-Za-z0-9][A-Za-z0-9 :'&.\-]{2,}", title)
    noise = rx(r"\b(pre[- ]?registration|pre[- ]?register|pre[- ]?order|mobile|games?|android|ios|pc|"
               r"sea|global|southeast asia|thailand|launch(es|ed|ing)?|release[sd]?|date|opens?|now|"
               r"available|announces?|officially|cbt|obt|on|for|in|the new)\b")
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
        for country in ("th", "sg", "us"):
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
        n.store = f"{app.get('trackName')} → {app.get('trackViewUrl', '')}"
        try:
            rel = datetime.fromisoformat(app["releaseDate"].replace("Z", "+00:00"))
            label = "กำหนดเปิดบน App Store" if rel > now else "ลง App Store เมื่อ"
            n.store = f"{label} {rel.astimezone(TZ):%d/%m/%Y} | {n.store}"
        except (KeyError, ValueError):
            pass
    if NO_THAI.search(text):
        n.thai = "❌ ไม่มีภาษาไทย (ตามข่าว)"
    elif "TH" in langs:
        n.thai = "✅ มีภาษาไทย (ข้อมูล App Store)"
    elif HAS_THAI.search(text):
        n.thai = "✅ มีภาษาไทย (ตามข่าว)"
    elif langs:
        n.thai = "❌ ไม่พบภาษาไทยในรายการภาษาของ App Store"
    else:
        n.thai = "❓ ยังไม่ทราบ"


# ---------- ส่งแจ้งเตือน ----------
def format_news(n):
    lines = [f"🎮 {n.title}",
             f"สถานะ: {n.status}",
             f"โซน: {n.region}",
             f"ภาษาไทย: {n.thai}"]
    if n.store:
        lines.append(n.store)
    lines.append(f"ข่าว: {n.source} ({n.published.astimezone(TZ):%d/%m %H:%M}) {n.link}")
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


def pack(items, limit):
    """รวมหลายข่าวในข้อความเดียว (ประหยัดโควตา LINE) คืน [(ข้อความ, [ข่าว])]"""
    batches, text, group = [], "", []
    for n in items:
        block = format_news(n)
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
    return db


def is_sent(db, key, channel):
    return db.execute("SELECT 1 FROM sent WHERE key=? AND channel=?", (key, channel)).fetchone() is not None


def run_once(db, dry_run):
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
    # ข่าวที่ระบุโซนไทย/SEA ขึ้นก่อน แล้วเรียงใหม่ไปเก่า
    fresh.sort(key=lambda n: (("ไทย" in n.region or "SEA" in n.region), n.published), reverse=True)
    fresh = fresh[:MAX_PER_RUN]
    for n in fresh:
        check_thai(n, find_app(n.title))
    print(f"พบข่าวเข้าเงื่อนไข {len(found)} ข่าว จะแสดง/ส่ง {len(fresh)} ข่าว")
    if dry_run:
        for n in fresh:
            print("\n" + format_news(n))
        return
    failed = []
    for name, send, limit in channels:
        pending = [n for n in fresh if not is_sent(db, n.key, name)]
        for text, group in pack(pending, limit):
            try:
                send(text)
            except Exception as e:  # ไม่บันทึก จะลองใหม่รอบหน้า
                print(f"[error] ส่ง {name} ไม่สำเร็จ: {e}", file=sys.stderr)
                failed.append(name)
                break
            now = datetime.now(TZ).isoformat()
            db.executemany("INSERT OR IGNORE INTO sent VALUES (?,?,?)", [(n.key, name, now) for n in group])
            db.commit()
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
