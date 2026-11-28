# บอทแจ้งข่าวเกมมือถือใหม่ (ไทย / SEA / Global)

## เริ่มใช้งาน
1. ติดตั้ง Python 3.9 ขึ้นไป (ไม่ต้องติดตั้งไลบรารีเพิ่ม)
2. ทดลองดูผลก่อน: `python bot.py --dry-run`
3. เปลี่ยนชื่อ `env.example` เป็น `.env` แล้วใส่ค่าช่องทางที่ต้องการ (อย่างน้อย 1 ช่องทาง)
4. ส่งจริง: `python bot.py` หรือรันค้างไว้ `python bot.py --loop 60`

## ตั้งค่าช่องทาง
- **Discord** (ง่ายสุด): Server Settings → Integrations → Webhooks → New Webhook → Copy URL
- **Telegram**: สร้างบอทกับ @BotFather เพื่อรับ token, ส่งข้อความหาบอท 1 ครั้ง
  แล้วเปิด `https://api.telegram.org/bot<TOKEN>/getUpdates` ดูค่า `chat.id`
- **LINE** (LINE Notify ปิดบริการแล้ว จึงใช้ Messaging API): สร้าง LINE Official Account,
  เปิด Messaging API, ออก Channel access token และใส่ userId/groupId ใน `LINE_TO`
  ข้อความแบบ push นับโควตารายเดือนตามจำนวนผู้รับ

## ตั้งเวลา (แทน --loop)
- Linux/macOS (`crontab -e`): `0 * * * * cd /path/gamebot && python3 bot.py >> bot.log 2>&1`
- Windows: Task Scheduler → Program `python`, Arguments `bot.py`, Start in = โฟลเดอร์บอท

## รันบน GitHub Actions
1. อัปโหลดไฟล์ทั้งหมดเข้า repo (รวม `.github/workflows/gamebot.yml`) ห้ามอัปโหลด `.env`
2. Settings → Secrets and variables → Actions → New repository secret
3. แท็บ Actions → game-news-bot → Run workflow (ติ๊ก dry_run เพื่อทดลอง)
4. หลังจากนั้นรันเองทุก 3 ชั่วโมง

## ความหมายของผลภาษาไทย
| ผล | ที่มา |
|---|---|
| ✅ ข้อมูล App Store | รายการภาษาของแอปมี TH |
| ✅ / ❌ ตามข่าว | หัวข่าวหรือเนื้อย่อระบุไว้ |
| ❌ ไม่พบใน App Store | รายการภาษาไม่มี TH (บางเกมใส่ภาษาในตัวเกมโดยไม่แจ้ง Store จึงอาจพลาด) |
| ❓ ยังไม่ทราบ | หาเกมใน App Store ไม่เจอ และข่าวไม่ได้ระบุ |

## ข้อจำกัด
- คัดข่าว สถานะ และโซนด้วยคำสำคัญ อาจหลุดหรือจัดผิดบ้าง ปรับได้ที่ `QUERIES`, `STATUS`, `REGIONS`
- เดาชื่อเกมจากหัวข่าว เกมที่มีแค่ชื่อไทย ชื่อคำเดียวสั้นๆ หรือลงเฉพาะ Android จะมักได้ ❓
- เกมเดียวกันจากหลายสำนักข่าวอาจถูกแจ้งมากกว่าหนึ่งครั้ง
- Google News RSS ไม่มีเอกสารทางการรองรับ รูปแบบอาจเปลี่ยนได้

## ทดสอบ
`python -m unittest test_bot -v`
