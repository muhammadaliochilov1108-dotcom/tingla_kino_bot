# Tingla Music — Telegram Bot (SQLite)

O'zbek musiqasi, global katalogdan qidirish, **videodan qo'shiqni topish**, havoladan audio yuklash, matnni ovozga o'girish (TTS) va Telegram ichida musiqa tinglash imkonini beruvchi **Telegram Bot** loyihasi.

## Imkoniyatlar
- **🎶 Videodan qo'shiq topish**: Video, dumaloq video, ovozli xabar yoki audio yuborsangiz, qo'shiqni aniqlab **MP3 audio** yoki **YouTube video** yuklab beradi.
- **📥 Havoladan yuklash**: YouTube, Instagram, TikTok, SoundCloud'dan audio yuklash (`yt-dlp`).
- **💡 Tugmasiz ishlash**: Qo'shiq nomini yozing yoki havola tashlang — bot o'zi tushunadi.
- **🎬 Kino va seriallar**: Reyting, janr, treyler, haftaning trendlari (TMDB).
- **💎 VIP obuna**: Telegram Stars orqali to'lov, cheksiz yuklash, havoladan video, alohida navbat.
- **🔐 Admin panel**: Statistika, foydalanuvchilar, VIP berish, narx va limitlar, to'lovlar va pulni qaytarish.
- **🎙 Matn → Ovoz**: Matnni o'zbek, rus va ingliz ovozlariga o'girish (`edge-tts`).
- **🔥 Top-Chartlar / Janrlar / Sevimlilar / Pleylistlar**: Barchasi to'g'ridan-to'g'ri Telegram chatida ishlaydi.
- **Ma'lumotlar bazasi**: **SQLite (`tingla_music.db`)** — Docker va tashqi server talab qilmaydi.

## Ishga tushirish

1. Kutubxonalarni o'rnating:
   ```bash
   python -m pip install -r requirements.txt
   ```
   *(`ffmpeg` alohida kerak emas, kutubxonalar bilan birga o'rnatiladi. YouTube barqaror ishlashi uchun [Node.js](https://nodejs.org) yoki Deno o'rnatilgan bo'lishi tavsiya etiladi.)*

2. `.env.example` dan `.env` yarating va `BOT_TOKEN` hamda `ADMIN_IDS` ni yozing:
   ```bash
   copy .env.example .env
   ```

3. Botni ishga tushiring:
   ```bash
   python run.py
   ```
   *(yoki `python -m app.polling`)*

## Yuklash yoki ovoz ishlamay qolsa
YouTube va Microsoft o'z tizimini tez-tez o'zgartiradi. Avval kutubxonalarni yangilang:
```bash
python -m pip install -U "yt-dlp[default]" edge-tts shazamio-core
```

## Testlarni ishga tushirish
```bash
python -m pip install -r requirements-dev.txt
pytest -v
```

## Kino bo'limi
`.env` ga `TMDB_API_KEY` yozing, botda **🎬 Kino qidirish** ni bosing. Tilni almashtirish: /lang
Linklarni tekshirish: `python check_links.py`
