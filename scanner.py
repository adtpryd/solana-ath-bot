#!/usr/bin/env python3
"""Solana ATH scanner -> notifikasi Telegram.

Alur tiap run (dijalankan GitHub Actions tiap ~5 menit):
  1. Ambil kandidat token dari GeckoTerminal (trending, pool baru, volume teratas).
  2. Saring token sepi / likuiditas kecil.
  3. Token yang baru pertama kali terlihat -> ambil ATH historis dari candle harian
     (baseline), TANPA kirim notifikasi.
  4. Token yang sudah dikenal -> kalau harga sekarang > ATH tersimpan, itu ATH baru.
     Kirim notifikasi ke Telegram (dengan anti-spam).
  5. Simpan state ke state.json.
"""
import html
import json
import math
import os
import sys
import time
from datetime import datetime, timezone

import requests

GT = "https://api.geckoterminal.com/api/v2"
STATE_FILE = os.getenv("STATE_FILE", "state.json")

TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "")

MIN_LIQ = float(os.getenv("MIN_LIQUIDITY_USD", "15000"))
MIN_VOL = float(os.getenv("MIN_VOLUME_24H_USD", "30000"))
# Notif ulang untuk token yang sama hanya jika ATH baru >= ATH yang terakhir
# dinotif + X persen. Mencegah spam saat harga naik pelan-pelan.
MIN_STEP_PCT = float(os.getenv("MIN_ATH_STEP_PCT", "5"))
# Batas panggilan OHLCV (baseline) per run, supaya tidak kena rate limit.
MAX_BASELINES = int(os.getenv("MAX_NEW_BASELINES", "12"))
PAGES = int(os.getenv("PAGES", "2"))
STALE_DAYS = int(os.getenv("STALE_DAYS", "7"))
DRY_RUN = os.getenv("DRY_RUN", "") == "1"

# GeckoTerminal gratis: ~30 request/menit -> jeda antar request.
REQUEST_GAP = 2.2
_last_request = 0.0


def now_ts() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def gt_get(path: str, params: dict | None = None):
    """GET ke GeckoTerminal dengan jeda dan retry sederhana untuk 429."""
    global _last_request
    for attempt in range(3):
        wait = REQUEST_GAP - (time.time() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.time()
        try:
            r = requests.get(
                f"{GT}{path}",
                params=params,
                headers={"Accept": "application/json;version=20230302"},
                timeout=20,
            )
        except requests.RequestException as e:
            print(f"[warn] request error {path}: {e}")
            time.sleep(3)
            continue
        if r.status_code == 429:
            print(f"[warn] 429 di {path}, tunggu 20 detik")
            time.sleep(20)
            continue
        if r.status_code != 200:
            print(f"[warn] {r.status_code} di {path}")
            return None
        return r.json()
    return None


def parse_pool(p: dict) -> dict | None:
    try:
        a = p["attributes"]
        base_id = p["relationships"]["base_token"]["data"]["id"]  # "solana_<mint>"
        mint = base_id.split("_", 1)[1]
        price = float(a.get("base_token_price_usd") or 0)
        if price <= 0:
            return None
        return {
            "mint": mint,
            "pool": a["address"],
            "name": a.get("name", "?"),
            "price": price,
            "liq": float(a.get("reserve_in_usd") or 0),
            "vol": float((a.get("volume_usd") or {}).get("h24") or 0),
            "ch24": float((a.get("price_change_percentage") or {}).get("h24") or 0),
        }
    except (KeyError, TypeError, ValueError):
        return None


def fetch_candidates() -> list[dict]:
    """Gabungkan beberapa sumber, satu entri per token (pool dengan likuiditas terbesar)."""
    sources = [("/networks/solana/trending_pools", {})]
    sources += [("/networks/solana/new_pools", {"page": pg}) for pg in range(1, PAGES + 1)]
    sources += [
        ("/networks/solana/pools", {"page": pg, "sort": "h24_volume_usd_desc"})
        for pg in range(1, PAGES + 1)
    ]
    best: dict[str, dict] = {}
    for path, params in sources:
        data = gt_get(path, params)
        if not data:
            continue
        for p in data.get("data", []):
            c = parse_pool(p)
            if not c:
                continue
            cur = best.get(c["mint"])
            if cur is None or c["liq"] > cur["liq"]:
                best[c["mint"]] = c
    return list(best.values())


def fetch_baseline(pool: str) -> float | None:
    """ATH historis dari candle harian (maks 1000 hari). None kalau gagal."""
    data = gt_get(
        f"/networks/solana/pools/{pool}/ohlcv/day",
        {"aggregate": 1, "limit": 1000, "currency": "usd"},
    )
    if not data:
        return None
    try:
        candles = data["data"]["attributes"]["ohlcv_list"]
        highs = [float(c[2]) for c in candles]
        return max(highs) if highs else None
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def fmt_price(p: float) -> str:
    if p >= 1:
        return f"${p:,.4f}"
    decimals = max(4, -int(math.floor(math.log10(p))) + 3)
    return f"${p:.{decimals}f}"


def fmt_usd(v: float) -> str:
    if v >= 1_000_000:
        return f"${v / 1_000_000:.2f}M"
    if v >= 1_000:
        return f"${v / 1_000:.1f}K"
    return f"${v:.0f}"


def build_message(c: dict, prev_ath: float) -> str:
    gain = (c["price"] / prev_ath - 1) * 100 if prev_ath > 0 else 0
    mint = c["mint"]
    return (
        f"🚀 <b>ATH baru: {html.escape(c['name'])}</b>\n"
        f"Harga: <b>{fmt_price(c['price'])}</b> (ATH lama {fmt_price(prev_ath)}, +{gain:.1f}%)\n"
        f"24j: {c['ch24']:+.1f}% | Vol 24j: {fmt_usd(c['vol'])} | Liq: {fmt_usd(c['liq'])}\n"
        f"<code>{mint}</code>\n"
        f'<a href="https://dexscreener.com/solana/{c["pool"]}">DexScreener</a> · '
        f'<a href="https://www.geckoterminal.com/solana/pools/{c["pool"]}">GeckoTerminal</a> · '
        f'<a href="https://rugcheck.xyz/tokens/{mint}">RugCheck</a>'
    )


def send_telegram(text: str) -> bool:
    if DRY_RUN or not (TG_TOKEN and TG_CHAT):
        print("[dry-run] pesan:\n" + text + "\n")
        return True
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={
                "chat_id": TG_CHAT,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=20,
        )
        if r.status_code != 200:
            print(f"[warn] telegram {r.status_code}: {r.text[:200]}")
            return False
        return True
    except requests.RequestException as e:
        print(f"[warn] telegram error: {e}")
        return False


def load_state() -> dict:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            s = json.load(f)
            s.setdefault("tokens", {})
            return s
    except (FileNotFoundError, json.JSONDecodeError):
        return {"tokens": {}}


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, separators=(",", ":"), sort_keys=True)


def run() -> int:
    state = load_state()
    tokens = state["tokens"]
    ts = now_ts()

    candidates = fetch_candidates()
    print(f"kandidat: {len(candidates)}")
    if not candidates:
        print("[warn] tidak ada data dari API, state tidak diubah")
        return 0

    filtered = [c for c in candidates if c["liq"] >= MIN_LIQ and c["vol"] >= MIN_VOL]
    print(f"lolos filter: {len(filtered)}")

    # Token yang sudah dikenal diproses lebih dulu, baseline token baru sesudahnya.
    filtered.sort(key=lambda c: c["mint"] not in tokens)

    baselines_used = 0
    alerts = 0
    for c in filtered:
        mint = c["mint"]
        t = tokens.get(mint)

        if t is None:
            if baselines_used >= MAX_BASELINES:
                continue  # giliran run berikutnya
            baselines_used += 1
            hist = fetch_baseline(c["pool"])
            if hist is None:
                continue
            tokens[mint] = {
                "ath": max(hist, c["price"]),
                "notified": 0.0,
                "name": c["name"],
                "pool": c["pool"],
                "seen": ts,
            }
            continue

        t["seen"] = ts
        t["pool"] = c["pool"]
        t["name"] = c["name"]

        if c["price"] > t["ath"]:
            prev_ath = t["ath"]
            threshold = t["notified"] * (1 + MIN_STEP_PCT / 100)
            if c["price"] < threshold:
                t["ath"] = c["price"]  # ATH naik tapi belum cukup untuk notif ulang
            elif send_telegram(build_message(c, prev_ath)):
                t["ath"] = c["price"]
                t["notified"] = c["price"]
                alerts += 1
            # kalau kirim gagal, ATH tidak diubah supaya dicoba lagi di run berikutnya

    cutoff = ts - STALE_DAYS * 86400
    for mint in [m for m, t in tokens.items() if t.get("seen", 0) < cutoff]:
        del tokens[mint]

    save_state(state)
    print(f"selesai: {alerts} notif, {len(tokens)} token dipantau, {baselines_used} baseline baru")
    return 0


if __name__ == "__main__":
    sys.exit(run())
