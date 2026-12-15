# Tingla Music — Telegram Bot (SQLite)

O'zbek musiqasi, global katalogdan qidirish, **videodan qo'shiqni topish**, havoladan audio yuklash, matnni ovozga o'girish (TTS) va Telegram ichida musiqa tinglash imkonini beruvchi **Telegram Bot** loyihasi.

## Imkoniyatlar
- **🎬 Kino qidirish**: TMDB orqali reyting, rejissyor, treyler va qonuniy ko'rish havolalari (o'zbek / rus / ingliz).
- **🎶 Videodan qo'shiq topish**: Video, dumaloq video, ovozli xabar, audio yoki fayl yuborsangiz, qo'shiqni aniqlab **MP3 audio** yoki **YouTube video** yuklab beradi (Shazam, zaxira sifatida ACRCloud / AudD).
- **🔍 Musiqa qidirish**: mahalliy katalog + global katalog, istalgan natijani bir bosishda to'liq MP3 qilib yuklash.
- **📥 Havoladan yuklash**: YouTube, Instagram, TikTok, SoundCloud'dan audio yuklash (`yt-dlp`).
- **🎙 Matn → Ovoz**: Matnni o'zbek, rus va ingliz ovozlariga o'girish (`edge-tts`).
- **🔥 Top-Chartlar / Janrlar / Sevimlilar / Pleylistlar**: Barchasi to'g'ridan-to'g'ri Telegram chatida ishlaydi (pleylistni o'chirish ham mumkin).
- **🔐 Admin panel**: statistika, trek qo'shish/o'chirish, ommaviy xabar (matn, rasm, video, audio).
- **Ma'lumotlar bazasi**: **SQLite (`tingla_music.db`)** — Docker va tashqi server talab qilmaydi.

## Ishga tushirish

1. Kutubxonalarni o'rnating:
   ```bash
   python -m pip install -r requirements.txt
   ```
   *(Videodan audio ajratish uchun kompyuteringizda `ffmpeg` o'rnatilgan bo'lishi tavsiya etiladi.)*

2. `.env.example` dan `.env` yarating va `BOT_TOKEN` hamda `ADMIN_IDS` ni yozing:
   ```bash
   cp .env.example .env      # Windows: copy .env.example .env
   ```

3. Botni ishga tushiring:
   ```bash
   python run.py
   ```
   *(yoki `python -m app.polling`)*

## Testlarni ishga tushirish
```bash
python -m pip install -r requirements-dev.txt
pytest -v
```

## Kino bo'limi
`.env` ga `TMDB_API_KEY` yozing (v3 API key yoki v4 Read Access Token), botda **🎬 Kino qidirish** ni bosing. Tilni almashtirish: /lang
Linklarni tekshirish: `python check_links.py`

## Ma'lumotlar bazasi migratsiyalari
`AUTO_INIT_DB=true` bo'lsa jadvallar avtomatik yaratiladi. Alembic bilan boshqarish uchun:
```bash
alembic upgrade head
```
