# Instagram Reels Avto-Bot (@Yumshoq_h_bot → @incsuz)

> **Asoschi:** Abdurazokov (`@incsuz`)  
> **Admin Bot:** [@Yumshoq_h_bot](https://t.me/Yumshoq_h_bot)

Instagram Business (`@incsuz`) sahifasiga har soatda yoki jadval asosida yuqori sifatli (**HDR Boost / 1080p**) Reels videolarini avtomatik joylash, kommentariyalarga avto-javob berish va barcha jarayonlarni Telegram admin-panel orqali boshqarish tizimi.

## Asosiy imkoniyatlar

- **Ko'p manbali video qabul qilish:**
  - Telegram botga to'g'ridan-to'g'ri yuborilgan yoki uzatilgan (forwarded) videolar (`20 MB` gacha)
  - **TikTok**, **Instagram Reels** va ochiq `.mp4` havolalar (`yt-dlp` orqali)
- **HDR sifat & 9:16 Reels formatlash (`ffmpeg`):**
  - **HDR Boost (1080p Vivid):** Rang, kontrast va tiniqlikni kuchaytiradi, `1080x1920` (gorizontal videolar uchun chiroyli blur fon) + `AAC 192kbps` audio + `+faststart`
  - **HDR Cinema** va **Original (Tezkor)** rejimlari
- **To'liq Telegram Admin Panel:**
  - **Navbat:** Video qo'shish, navbatni ko'rish, 1-o'ringa chiqarish, **Hozir joylash**, izohni tahrirlash, **Tashlab ketish (O'chirish)**, tez navbat (Fast Queue) rejimi
  - **Jadval va Vaqt:** Avto-post ON/OFF, har soatda (yoki 15 daq — 12 soat oralig'i), aniq kunlik soatlar (`09:00, 12:00, ...`), faol soatlar oralig'i, kunlik limit (`Asia/Tashkent`)
  - **Hashtag va Izoh:** Avto (Hook + Rek hashtaglar), Qo'lda izoh + Avto hashtag, Faqat qo'lda izoh, yoki Bo'sh (izohsiz joylash); har postda aylanadigan trend o'zbek & romantik hashtag to'plamlari + ixtiyoriy AI (OpenRouter) sarlavhalar
  - **Kommentariya avto-javobi:** Kalit so'z qoidalari (`kalit=javob`), shablonlar va ixtiyoriy AI javoblar
  - **Statistika va Tarix:** `@incsuz` obunachilari, joylangan postlar tarixi, xatolar logi
- **Xotira tejamkorligi (Render Free + Firebase RTDB):**
  - Videolar **hech qachon** Firebase'da yoki Render diskida doimiy saqlanmaydi — faqat Telegram `file_id` yoki URL saqlanadi, joylash paytida `/tmp` da HDR tayyorlanadi va yuklangach **darhol o'chiriladi**.
  - Barcha navbat, jadval, hashtag to'plamlari va tarix **Firebase Realtime Database** da saqlanadi (Render qayta deploy bo'lganda yo'qolmaydi).
- **Render + UptimeRobot:**
  - Flask web servis (`/`, `/health`, `/ping`) va Telegram Webhook/Polling + fon scheduler.

## Render.com da ishga tushirish

1. Ushbu repozitoriyni **Render → New → Web Service** (yoki **Blueprint / `render.yaml`**) orqali ulang (`Docker` runtime avtomatik `ffmpeg` o'rnatadi).
2. **Environment Variables** bo'limiga quyidagilarni kiriting:
   - `BOT_TOKEN` — Telegram bot tokeni
   - `ADMIN_IDS` — `8426582765`
   - `FIREBASE_DB_URL` — Firebase Realtime Database URL
   - `IG_USER_ID` — `17841464703127192`
   - `IG_USERNAME` — `incsuz`
   - `BOT_USERNAME` — `Yumshoq_h_bot`
   - `ZAPIER_WEBHOOK_URL` — Zapier Webhook Bridge manzili *(yoki `IG_ACCESS_TOKEN`)*
   - `OPENROUTER_API_KEY` — *(ixtiyoriy)* AI sarlavha va avto-javoblar uchun
3. Deploy tugagach, `https://<servisingiz>.onrender.com/health` manzilini **UptimeRobot** ga har 5 daqiqalik HTTP(S) monitor sifatida qo'shing.

## Mahalliy testlar

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
```
