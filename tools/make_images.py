"""Redraws the tab icons and the link preview picture. Needs Pillow and Chrome.

Run from the project folder: python tools/make_images.py
The icon shapes match static/img/icon.svg; the preview is tools/social-card.html.
"""
import os
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "static" / "img"
CHROME = os.getenv("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")


def icon(size, rounded=True):
    scale = 16   # drawn large, then shrunk, so the edges are smooth
    image = Image.new("RGBA", (64 * scale, 64 * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    at = lambda *points: [(x * scale, y * scale) for x, y in points]
    draw.rounded_rectangle(at((0, 0), (64, 64)), radius=14 * scale if rounded else 0, fill="#B3261E")
    draw.polygon(at((17, 16), (42, 32), (17, 48)), fill="white")
    draw.rectangle(at((43, 16), (50, 48)), fill="white")
    return image.resize((size, size), Image.LANCZOS)


icon(192).save(OUT / "icon-192.png")
icon(180, rounded=False).save(OUT / "apple-touch-icon.png")   # phones round the corners themselves
icon(256).save(ROOT / "static" / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                    "--allow-file-access-from-files", f"--user-data-dir={profile}",
                    "--force-device-scale-factor=1", "--window-size=1200,630",
                    "--virtual-time-budget=3000", f"--screenshot={OUT / 'social-card.png'}",
                    (ROOT / "tools" / "social-card.html").as_uri()], check=True, timeout=90)
