"""Capture submission screenshots from the live site with Playwright.

Usage: python bench/shots.py <live-url>
Writes docs/screenshots/1-play.png, 2-verdict.png, 3-developers.png, 4-mobile.png
"""
import os
import sys

from playwright.sync_api import sync_playwright

URL = sys.argv[1].rstrip("/") + "/"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "screenshots")
os.makedirs(OUT, exist_ok=True)

with sync_playwright() as p:
    try:
        browser = p.chromium.launch(channel="chrome")
    except Exception:
        browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
    page.goto(URL, wait_until="networkidle", timeout=60000)
    page.screenshot(path=os.path.join(OUT, "1-play.png"))

    # Play a preset end to end: open the preset tab, pick the first card, guess, ask the record.
    page.get_by_text("Pick an item", exact=True).first.evaluate("e=>e.click()")
    page.wait_for_timeout(500)
    try:
        page.locator("[data-preset-id]").first.evaluate("e=>{e.scrollIntoView();e.click()}")
    except Exception:
        page.get_by_text("Anker", exact=False).first.click(timeout=8000)
    try:
        page.wait_for_timeout(400); page.locator("[data-guess=\"not_recalled\"]").first.evaluate("e=>e.click()")
    except Exception:
        pass
    page.wait_for_timeout(400); page.locator("#goBtn").first.evaluate("e=>{e.disabled=false;e.click()}")
    page.wait_for_selector("[data-verdict]", timeout=90000)
    page.wait_for_timeout(1500)
    el = page.locator("[data-verdict]").first
    el.evaluate("e=>{e.scrollIntoView({block:'start'});window.scrollBy(0,-110)}")
    page.wait_for_timeout(500)
    page.screenshot(path=os.path.join(OUT, "2-verdict.png"), full_page=False)
    page.mouse.wheel(0, 700)
    page.wait_for_timeout(500)
    page.screenshot(path=os.path.join(OUT, "2b-what-sonnet-saw.png"), full_page=False)

    dev = page.locator("#developers")
    if dev.count():
        dev.scroll_into_view_if_needed()
        page.wait_for_timeout(600)
    page.screenshot(path=os.path.join(OUT, "3-developers.png"))

    m = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)
    m.goto(URL, wait_until="networkidle", timeout=60000)
    m.screenshot(path=os.path.join(OUT, "4-mobile.png"))
    browser.close()
print("saved to", OUT)
