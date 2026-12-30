import asyncio
import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)

ARTISTS_FILE = ROOT / "artists.txt"
CSV_FILE = DATA / "musicas.csv"
JSON_FILE = DATA / "musicas.json"

HEADLESS = True
DELAY_MS = 1500

DOWNLOAD_WORDS = (
    "baixar", "download", "baixar música", "baixar musica"
)

def clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()

def looks_like_mp3(url: str) -> bool:
    u = url.lower()
    return ".mp3" in u or "audio/mpeg" in u

def load_artists():
    if not ARTISTS_FILE.exists():
        return []
    return [
        line.strip()
        for line in ARTISTS_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]

async def extract_from_page(page, artist_url):
    await page.goto(artist_url, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(DELAY_MS)

    # Scroll para permitir que listas lazy-load apareçam.
    for _ in range(5):
        await page.mouse.wheel(0, 1800)
        await page.wait_for_timeout(500)

    html = await page.content()
    soup = BeautifulSoup(html, "html.parser")

    artist_name = clean(
        soup.select_one("h1").get_text(" ", strip=True)
        if soup.select_one("h1") else ""
    )

    rows = []
    seen = set()

    # Primeiro caminho: links que o DOM já apresenta como download.
    for a in soup.find_all("a", href=True):
        label = clean(a.get_text(" ", strip=True))
        title = clean(a.get("title", ""))
        aria = clean(a.get("aria-label", ""))
        blob = " ".join([label, title, aria]).lower()

        if not any(word in blob for word in DOWNLOAD_WORDS):
            continue

        href = urljoin(artist_url, a["href"])
        if not looks_like_mp3(href):
            continue

        # Tenta identificar a música pelo bloco mais próximo.
        container = a
        for _ in range(5):
            if container.parent:
                container = container.parent
            text = clean(container.get_text(" ", strip=True))
            if text and len(text) < 500:
                break

        song = clean(a.get("data-title", "")) or clean(a.get("download", ""))
        if not song:
            # Heurística conservadora: remove textos de interface.
            parts = [p for p in text.split(" | ") if p]
            song = parts[0] if parts else ""

        key = href
        if key in seen:
            continue
        seen.add(key)

        rows.append({
            "artista": artist_name,
            "musica": song,
            "pagina": page.url,
            "url_mp3": href,
        })

    return rows

async def main():
    artists = load_artists()
    if not artists:
        print("Nenhuma URL encontrada em artists.txt")
        return

    all_rows = []
    seen_urls = set()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=HEADLESS)
        context = await browser.new_context(
            user_agent=(
                "RadarFM-PalcoExtractor/1.0 "
                "(catalogacao de links de download publicamente oferecidos)"
            )
        )
        page = await context.new_page()

        for i, url in enumerate(artists, 1):
            print(f"[{i}/{len(artists)}] {url}")
            try:
                rows = await extract_from_page(page, url)
                for row in rows:
                    if row["url_mp3"] not in seen_urls:
                        seen_urls.add(row["url_mp3"])
                        row["coletado_em"] = datetime.now(timezone.utc).isoformat()
                        all_rows.append(row)
                print(f"  -> {len(rows)} links encontrados")
            except Exception as exc:
                print(f"  -> ERRO: {exc}")

        await browser.close()

    fields = ["artista", "musica", "pagina", "url_mp3", "coletado_em"]

    with CSV_FILE.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(all_rows)

    JSON_FILE.write_text(
        json.dumps(all_rows, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print()
    print(f"Total: {len(all_rows)} links MP3")
    print(f"CSV:   {CSV_FILE}")
    print(f"JSON:  {JSON_FILE}")

if __name__ == "__main__":
    asyncio.run(main())
