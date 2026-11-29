# Video yuklovchi Telegram bot

YouTube yoki Instagram havolasini yuborsangiz, bot **videoni** va uning **ovozini** (M4A, kerak bo'lsa MP3) qaytaradi.

## Ishga tushirish

1. **Python 3.10 yoki yangirog'i** kerak: https://www.python.org/downloads/
   (Windowsda o'rnatayotganda **Add python.exe to PATH** ni belgilang).
2. Telegramda **@BotFather** ga kiring, `/newbot` yozing va tokenni oling.
3. ZIP faylni oching.
4. `.env.example` nusxasini oling, nomini `.env` qiling va tokenni yozing:
   ```
   BOT_TOKEN=123456:ABC...
   ```
5. Botni yoqing:
   - **Windows:** `start.bat` faylini ikki marta bosing.
   - **Linux / macOS:** terminalda `sh start.sh`

Birinchi marta kutubxonalar yuklanadi, bu bir necha daqiqa olishi mumkin.
ffmpeg va Deno ham avtomatik o'rnatiladi.
`Bot ishga tushdi` yozuvi chiqsa, botga havola yuboring.

VS Code terminalida qo'lda (Windows):
```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python bot.py
```

## Tezlik

- Video bo'laklari parallel yuklanadi.
- Video va ovoz bir vaqtda yuboriladi (ovoz videodan oldin kelishi mumkin).
- Har bosqich vaqti logda `Vaqt:` yozuvi bilan chiqadi.
- Ovoz qayta kodlanmasdan ajratiladi.
- Avval yuborilgan havola `cache.db` orqali darhol qaytariladi.
  Keshni tozalash uchun shu faylni o'chiring. Serverda doimiy disk ulanmagan bo'lsa,
  qayta joylashtirilganda kesh o'zi tozalanadi.

## Musiqani topish

Ovoz fayli ostida **🎵 Musiqani topish** tugmasi chiqadi. Bot qo'shiq nomi va ijrochisini aniqlab,
YouTube, Spotify, Genius (matn) va Shazam havolalarini beradi.
Qidiruv norasmiy `shazamio` kutubxonasi orqali ishlaydi, shuning uchun vaqtincha ishlamay qolishi mumkin.
Ovoz fayli 20 MB dan katta bo'lsa, qidirilmaydi.

## Chegaralar

| Narsa | Qiymat |
|---|---|
| Fayl hajmi | 50 MB gacha (Telegram cheklovi) |
| Sifat | 480p (`VIDEO_QUALITY`), sig'masa 360p |
| Video uzunligi | 30 daqiqagacha |
| Instagram karusel | 10 tagacha video |
| Bir vaqtda yuklash | 3 ta (`MAX_PARALLEL`), har bir odamga 1 ta |
| Navbat | 1000 kishigacha (`MAX_QUEUE`) |
| Server himoyasi | 200 MB dan katta yoki 5 daqiqadan uzoq yuklash to'xtatiladi |

Yuklash chegaralari `downloader.py` boshida, navbat sozlamalari `.env` faylida (yoki hosting o'zgaruvchilarida).

Navbat xotirada saqlanadi: bot qayta ishga tushsa, kutayotganlar havolani qayta yuborishi kerak.

## Muammo bo'lsa

**Bot ishlamay qoldi.** YouTube va Instagram tez-tez o'zgaradi. Botni o'chirib,
`start.bat` ni qayta yoqing: u kutubxonalarni yangilaydi.

**Instagram "login" so'rayapti.** Brauzerdan Netscape formatidagi `cookies.txt`
eksport qiling, shu papkaga qo'ying va `.env` ga yozing: `COOKIES_FILE=cookies.txt`.
Buning uchun alohida (asosiy bo'lmagan) akkaunt ishlating, chunki u bloklanishi mumkin.
`cookies.txt` ni hech kimga bermang: u akkauntga kirish kaliti.

**Serverda YouTube "Sign in to confirm you're not a bot" desa.** YouTube ko'pincha
hosting serverlarining IP manzilini cheklaydi. Avval o'z kompyuteringizda sinab ko'ring.

## Eslatma

- `.env` faylini GitHubga yuklamang.
- Faqat o'zingizga tegishli yoki yuklashga ruxsat berilgan videolarni yuklang.
  YouTube va Instagram qoidalari yuklab olishni cheklaydi.
