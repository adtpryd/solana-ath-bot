# Solana ATH Bot

Bot Telegram yang jalan di GitHub Actions. Tiap ~5 menit dia scan token Solana
(trending, pool baru, volume teratas) dan kirim notifikasi kalau harga tembus ATH baru.

## Setup

1. **Buat bot Telegram**: chat @BotFather → `/newbot` → simpan token-nya.
2. **Ambil chat ID**: kirim pesan apa saja ke bot kamu, lalu buka
   `https://api.telegram.org/bot<TOKEN>/getUpdates` dan cari `"chat":{"id": ...}`.
3. **Buat repo GitHub** (sebaiknya **public**, lihat catatan di bawah), lalu upload:
   - `scanner.py`
   - `requirements.txt`
   - `ath-scan.yml` → taruh di `.github/workflows/ath-scan.yml`
4. Di repo: **Settings → Secrets and variables → Actions → New repository secret**
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
5. Tab **Actions** → *ATH Scan* → **Run workflow** untuk tes pertama.

Run pertama hanya membangun baseline ATH (tanpa notif). Notifikasi mulai muncul di
run-run berikutnya.

## Cara kerja ATH

- Token baru terlihat → ATH awal diambil dari candle harian (maks 1000 hari) pool tersebut.
- Run berikutnya, kalau harga sekarang di atas ATH tersimpan → notif.
- Anti-spam: notif ulang untuk token yang sama hanya jika ATH baru ≥ ATH yang terakhir
  dinotif + 5% (`MIN_ATH_STEP_PCT`).
- State disimpan di `state.json` (di-commit oleh workflow). Token yang tidak muncul 7 hari
  dihapus dari state.

## Catatan penting

- **Repo private = menit gratis habis.** Run tiap 5 menit ≈ 8.600 menit/bulan, sedangkan
  jatah gratis private cuma 2.000. Pakai repo public (secret tetap aman), atau ubah cron
  jadi `*/20 * * * *` kalau mau private.
- **Spike sesaat bisa terlewat**: harga hanya dicek tiap 5 menit.
- **Wick palsu**: pool tipis kadang punya candle dengan high tidak wajar, jadi baseline ATH
  bisa terlalu tinggi dan token itu tidak pernah notif. Naikkan `MIN_LIQUIDITY_USD` untuk
  menguranginya.
- **ATH ≠ aman.** Banyak token yang tembus ATH justru lagi dipompa. Tombol RugCheck di
  notif cuma alat bantu, bukan jaminan.
- Sumber data: GeckoTerminal API gratis (~30 request/menit). Kalau error terus, cek log
  di tab Actions.

## Tes lokal

```bash
pip install -r requirements.txt
DRY_RUN=1 python scanner.py     # pesan dicetak ke terminal, tidak dikirim
```
