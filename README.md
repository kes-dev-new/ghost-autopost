# Ghost Reels autopost

Setiap malam sekitar 21:00 New York (09:00 WIB), GitHub Actions memposting video hari itu ke Instagram Reels (dan YouTube Shorts kalau `YT_ENABLED` = `true`).

- `schedule.json`: tanggal (tanggal New York), file video, caption, hashtag, judul YouTube. Buat ulang dengan `python gen_schedule.py 2026-12-09`.
- `videos/`: file MP4. Disajikan publik lewat GitHub Pages karena Instagram API butuh URL video publik.
- `posted/`: catatan apa yang sudah terposting (supaya tidak dobel).
- Secrets: `IG_ACCESS_TOKEN`, `GH_PAT`, dan untuk YouTube `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`.
- Variables (opsional): `YT_ENABLED`, `YT_PRIVACY`, `POST_TZ`, `IG_ENABLED`, `VIDEO_BASE_URL`.
