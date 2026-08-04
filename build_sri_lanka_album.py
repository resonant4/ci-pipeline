from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlparse

from PIL import Image, ImageOps
from playwright.sync_api import sync_playwright
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas

OUT = Path("output")
IMG_DIR = OUT / "images"
OUT.mkdir(exist_ok=True)
IMG_DIR.mkdir(exist_ok=True)

@dataclass
class Candidate:
    slug: str
    name: str
    area: str
    url: str
    status: str
    summary: str

CANDIDATES = [
    Candidate("green-house", "The Green House Mawella", "Mawella", "https://greenhousemawella.com/en/overview", "Enquiry sent", "Three-bedroom private villa close to Mawella Beach, with private pool and living space for a two-week stay."),
    Candidate("mawella-hideaway", "Mawella Beach Hideaway", "Mawella", "https://www.mawellabeach.com/", "Reserve option", "Two-bedroom house with private pool, daily cleaning and a cook. Current concern: mobile-router internet may not support Slack video calls."),
    Candidate("m-beach", "M-Beach House", "Mawella", "https://www.m-beach.house/", "Enquiry sent", "High-end staffed beach house with large pool and direct access to Mawella Bay."),
    Candidate("mawella-villas", "Mawella Villas", "CJ's House and Sethsiri Bungalow", "https://www.mawellavillas.com/", "Contact form sent", "Two villas in a coconut estate near Mawella Beach. We asked the manager to recommend the better option for four guests."),
    Candidate("the-nest", "The Nest Sri Lanka", "South coast", "https://thenestsrilanka.com/", "Follow-up sent", "Private villa candidate managed by Villa Management Sri Lanka. Initial response did not address the requirements, so a detailed follow-up was sent."),
    Candidate("tanderra", "Villa Tanderra", "Kalametiya and Tangalle", "https://www.villatanderra.com/", "Contact form sent", "Fully staffed beachfront villa with private chef, service team and pool."),
    Candidate("dickwella", "Dickwella Resort and Spa", "Dickwella", "https://www.brownshotels.com/dickwella/", "Returning-guest enquiry sent", "Known resort option with Half Board requested. We asked for the largest family accommodation and a direct-booking returning-guest offer."),
    Candidate("701-mawella", "701 Mawella Villa", "Mawella", "https://701mawellavilla.com/", "Enquiry sent", "Private villa candidate with pool near Mawella Beach. Details are being verified directly with the property."),
]

KEYWORDS = ("gallery", "photo", "photos", "room", "rooms", "villa", "space", "accommodation", "stay", "house", "pool", "beach")
BAD_WORDS = ("logo", "icon", "favicon", "avatar", "sprite", "payment", "tripadvisor", "facebook", "instagram", "whatsapp")


def clean_overlays(page):
    page.evaluate("""
    () => {
      const selectors = [
        '[class*="cookie" i]', '[id*="cookie" i]', '[class*="consent" i]', '[id*="consent" i]',
        '[class*="popup" i]', '[class*="modal" i]', '[class*="newsletter" i]'
      ];
      for (const sel of selectors) document.querySelectorAll(sel).forEach(el => el.remove());
    }
    """)


def scroll_page(page):
    for y in range(0, 5000, 700):
        page.evaluate(f"window.scrollTo(0, {y})")
        page.wait_for_timeout(250)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(300)


def same_domain_links(page, base_url):
    domain = urlparse(base_url).netloc.replace("www.", "")
    links = []
    for href in page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)"):
        try:
            parsed = urlparse(href)
            if parsed.netloc.replace("www.", "") != domain:
                continue
            low = href.lower()
            if any(k in low for k in KEYWORDS) and href not in links:
                links.append(href.split('#')[0])
        except Exception:
            pass
    return links[:5]


def image_candidates(page):
    rows = page.eval_on_selector_all(
        "img",
        """els => els.map((e, i) => ({
          i,
          src: e.currentSrc || e.src || '',
          alt: e.alt || '',
          nw: e.naturalWidth || 0,
          nh: e.naturalHeight || 0,
          w: e.getBoundingClientRect().width || 0,
          h: e.getBoundingClientRect().height || 0,
          visible: !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)
        }))"""
    )
    good = []
    for row in rows:
        text = (row.get("src", "") + " " + row.get("alt", "")).lower()
        if any(x in text for x in BAD_WORDS):
            continue
        nw, nh = row.get("nw", 0), row.get("nh", 0)
        if not row.get("visible") or nw < 600 or nh < 350:
            continue
        ratio = nw / max(nh, 1)
        if ratio < 0.65 or ratio > 3.2:
            continue
        score = nw * nh
        if any(k in text for k in ("pool", "beach", "villa", "room", "garden", "house")):
            score *= 1.25
        good.append((score, row))
    good.sort(key=lambda x: x[0], reverse=True)
    return [row for _, row in good]


def perceptual_key(path: Path):
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("L").resize((16, 16))
        return hashlib.sha1(im.tobytes()).hexdigest()


def capture_candidate(browser, c: Candidate):
    context = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
    page = context.new_page()
    pages = [c.url]
    captured = []
    seen_src = set()
    seen_hash = set()

    try:
        page.goto(c.url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)
        clean_overlays(page)
        scroll_page(page)
        pages += [u for u in same_domain_links(page, c.url) if u not in pages]
    except Exception as exc:
        print(f"Initial page failed for {c.name}: {exc}")

    for page_url in pages:
        if len(captured) >= 3:
            break
        try:
            page.goto(page_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3500)
            clean_overlays(page)
            scroll_page(page)
            for row in image_candidates(page):
                if len(captured) >= 3:
                    break
                src = row.get("src", "")
                if not src or src in seen_src:
                    continue
                seen_src.add(src)
                locator = page.locator("img").nth(row["i"])
                try:
                    locator.scroll_into_view_if_needed(timeout=5000)
                    page.wait_for_timeout(250)
                    target = IMG_DIR / f"{c.slug}-{len(captured)+1}.png"
                    locator.screenshot(path=str(target), timeout=12000)
                    with Image.open(target) as im:
                        if im.width < 500 or im.height < 300:
                            target.unlink(missing_ok=True)
                            continue
                    ph = perceptual_key(target)
                    if ph in seen_hash:
                        target.unlink(missing_ok=True)
                        continue
                    seen_hash.add(ph)
                    captured.append(target)
                except Exception:
                    continue
        except Exception as exc:
            print(f"Page failed for {c.name}: {page_url}: {exc}")

    # Fallback: capture large CSS background elements if fewer than three photos were found.
    if len(captured) < 3:
        try:
            page.goto(c.url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4000)
            clean_overlays(page)
            scroll_page(page)
            bg_rows = page.eval_on_selector_all(
                "body *",
                """els => els.map((e, i) => { const s=getComputedStyle(e); const r=e.getBoundingClientRect(); return {i, bg:s.backgroundImage||'', w:r.width, h:r.height}; }).filter(x => x.bg.startsWith('url(') && x.w>600 && x.h>320)"""
            )
            bg_rows.sort(key=lambda r: r["w"] * r["h"], reverse=True)
            for row in bg_rows:
                if len(captured) >= 3:
                    break
                loc = page.locator("body *").nth(row["i"])
                try:
                    loc.scroll_into_view_if_needed(timeout=5000)
                    target = IMG_DIR / f"{c.slug}-{len(captured)+1}.png"
                    loc.screenshot(path=str(target), timeout=12000)
                    ph = perceptual_key(target)
                    if ph in seen_hash:
                        target.unlink(missing_ok=True)
                        continue
                    seen_hash.add(ph)
                    captured.append(target)
                except Exception:
                    continue
        except Exception as exc:
            print(f"Background fallback failed for {c.name}: {exc}")

    context.close()
    print(c.name, "captured", len(captured), "photos")
    return captured


def register_font():
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    bolds = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    ]
    for f, b in zip(candidates, bolds):
        if os.path.exists(f) and os.path.exists(b):
            pdfmetrics.registerFont(TTFont("AlbumSans", f))
            pdfmetrics.registerFont(TTFont("AlbumSansBold", b))
            return "AlbumSans", "AlbumSansBold"
    return "Helvetica", "Helvetica-Bold"


def draw_cover_image(pdf, path: Path, x, y, w, h):
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        target_ratio = w / h
        ratio = im.width / im.height
        if ratio > target_ratio:
            new_w = int(im.height * target_ratio)
            left = (im.width - new_w) // 2
            im = im.crop((left, 0, left + new_w, im.height))
        else:
            new_h = int(im.width / target_ratio)
            top = (im.height - new_h) // 2
            im = im.crop((0, top, im.width, top + new_h))
        temp = path.with_name(path.stem + "-crop.jpg")
        im.save(temp, quality=90)
    pdf.drawImage(str(temp), x, y, w, h, preserveAspectRatio=False, mask='auto')
    temp.unlink(missing_ok=True)


def wrap_text(pdf, text, x, y, width, font, size, leading):
    words = text.split()
    line = ""
    lines = []
    for word in words:
        test = (line + " " + word).strip()
        if pdf.stringWidth(test, font, size) <= width:
            line = test
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    for item in lines:
        pdf.drawString(x, y, item)
        y -= leading
    return y


def build_pdf(photo_map):
    pdf_path = OUT / "Sri_Lanka_Villa_Candidates_Photo_Album.pdf"
    page_w, page_h = landscape(A4)
    regular, bold = register_font()
    pdf = Canvas(str(pdf_path), pagesize=(page_w, page_h))
    navy = HexColor("#18333B")
    teal = HexColor("#167C78")
    sand = HexColor("#F2EBDD")
    muted = HexColor("#5F7077")

    # Cover
    pdf.setFillColor(teal)
    pdf.rect(0, 0, page_w, page_h, fill=1, stroke=0)
    cover = next((p for paths in photo_map.values() for p in paths), None)
    if cover:
        draw_cover_image(pdf, cover, page_w * 0.48, 0, page_w * 0.52, page_h)
        pdf.setFillColor(HexColor("#0E5F5D"))
        pdf.rect(0, 0, page_w * 0.52, page_h, fill=1, stroke=0)
    pdf.setFillColor(white)
    pdf.setFont(bold, 28)
    pdf.drawString(42, page_h - 100, "Sri Lanka New Year 2026/27")
    pdf.setFont(bold, 44)
    pdf.drawString(42, page_h - 160, "Villa candidates")
    pdf.setFont(regular, 15)
    wrap_text(pdf, "Family photo album prepared from real photographs displayed on the official property websites.", 44, page_h - 210, page_w * 0.40, regular, 15, 22)
    pdf.setFont(regular, 11)
    pdf.drawString(44, 45, "Three adults and one child | 13 to 15 nights after Christmas")
    pdf.showPage()

    for c in CANDIDATES:
        photos = photo_map.get(c.slug, [])
        pdf.setFillColor(sand)
        pdf.rect(0, 0, page_w, page_h, fill=1, stroke=0)
        pdf.setFillColor(navy)
        pdf.setFont(bold, 25)
        pdf.drawString(34, page_h - 43, c.name)
        pdf.setFillColor(teal)
        pdf.setFont(bold, 10)
        pdf.drawString(35, page_h - 62, c.area.upper())
        pdf.setFillColor(muted)
        pdf.setFont(regular, 9)
        pdf.drawRightString(page_w - 34, page_h - 45, c.status)

        top = page_h - 78
        bottom = 112
        gap = 8
        image_h = top - bottom
        left_w = page_w * 0.60
        right_x = 34 + left_w + gap
        right_w = page_w - right_x - 34
        if photos:
            draw_cover_image(pdf, photos[0], 34, bottom, left_w, image_h)
        else:
            pdf.setFillColor(HexColor("#D8E0DD"))
            pdf.rect(34, bottom, left_w, image_h, fill=1, stroke=0)
            pdf.setFillColor(muted)
            pdf.setFont(regular, 12)
            pdf.drawCentredString(34 + left_w/2, bottom + image_h/2, "Official website did not expose a usable photo")
        if len(photos) > 1:
            draw_cover_image(pdf, photos[1], right_x, bottom + image_h/2 + gap/2, right_w, image_h/2 - gap/2)
        if len(photos) > 2:
            draw_cover_image(pdf, photos[2], right_x, bottom, right_w, image_h/2 - gap/2)
        elif len(photos) == 2:
            draw_cover_image(pdf, photos[1], right_x, bottom, right_w, image_h/2 - gap/2)

        pdf.setFillColor(navy)
        pdf.setFont(regular, 11)
        wrap_text(pdf, c.summary, 34, 90, page_w - 68, regular, 11, 15)
        pdf.setFillColor(muted)
        pdf.setFont(regular, 7.5)
        pdf.drawString(34, 22, "Photo source: " + c.url)
        pdf.showPage()

    pdf.save()
    return pdf_path


def main():
    photo_map = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-dev-shm-usage", "--no-sandbox"])
        for c in CANDIDATES:
            photo_map[c.slug] = capture_candidate(browser, c)
        browser.close()
    pdf_path = build_pdf(photo_map)
    report = OUT / "capture_report.txt"
    report.write_text("\n".join(f"{c.name}: {len(photo_map.get(c.slug, []))} photos" for c in CANDIDATES), encoding="utf-8")
    print(pdf_path)

if __name__ == "__main__":
    main()
