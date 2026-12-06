"""Generate an animated README demo GIF for LINE Vault using built-in demo data.

Starts an isolated local server against a temporary vault directory and drives
the real Web UI in headless Playwright (zero real user data, zero desktop capture).
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import threading
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from line_vault.server import create_server  # noqa: E402

OUTPUT = ROOT / "docs" / "screenshots" / "demo.gif"


def _png_to_pil(raw: bytes, target_width: int = 960) -> Image.Image:
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    if img.width > target_width:
        nh = int(img.height * (target_width / img.width))
        img = img.resize((target_width, nh), Image.Resampling.LANCZOS)
    return img


def generate(output_path: Path = OUTPUT) -> Path:
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        os.environ.pop(k, None)
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"

    tmp_dir = Path(tempfile.mkdtemp(prefix="line-vault-demo-gif-"))
    server = create_server(vault_dir=tmp_dir, host="127.0.0.1", port=0)
    port = server.server_port
    base_url = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    frames: list[Image.Image] = []
    durations: list[int] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 760})

            def snap(ms: int) -> None:
                frames.append(_png_to_pil(page.screenshot(type="png")))
                durations.append(ms)

            page.goto(base_url, wait_until="networkidle")
            page.wait_for_timeout(600)
            snap(2000)

            # Click "Seed Demo Data"
            page.click("#btnSeedDemo")
            page.wait_for_timeout(1200)
            snap(2600)

            # Click first chat item if present
            chat_items = page.locator(".chat-item")
            if chat_items.count() > 0:
                chat_items.first.click()
                page.wait_for_timeout(800)
                snap(2600)

            # Perform FTS5 search
            page.fill("#globalSearchInput", "合約")
            page.keyboard.press("Enter")
            page.wait_for_timeout(900)
            snap(2600)

            # Clear search and show About modal (with Support link)
            page.fill("#globalSearchInput", "")
            page.keyboard.press("Enter")
            page.wait_for_timeout(500)
            page.click("#btnOpenAbout")
            page.wait_for_timeout(500)
            snap(2600)

            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    pal_frames = [f.quantize(colors=128, method=Image.Quantize.MEDIANCUT) for f in frames]
    pal_frames[0].save(
        output_path,
        save_all=True,
        append_images=pal_frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    print(f"Wrote {output_path} ({output_path.stat().st_size // 1024} KB, {len(frames)} frames, {sum(durations)/1000:.1f}s)")
    return output_path


if __name__ == "__main__":
    generate()
