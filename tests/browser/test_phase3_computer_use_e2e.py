"""
Phase 3 Live Browser Verification — Vision-Guided Desktop Computer-Use & Screen Monitoring
Verifies:
  - #estop-btn is visible and enabled (never clicked)
  - Screen sharing & monitoring controls (#cc-share-screen-btn, #screen-monitor-badge)
  - Toggle state: 'Share screen' -> 'Stop sharing', 'Monitoring ON' badge
  - Toggle back: 'Stop sharing' -> 'Share screen', badge hidden
  - Active desktop drawer (#active-desktop-drawer)
  - Screenshots saved at 1440×900 and 1280×720 into docs/jarvis-ui/evidence/phase-3/screenshots/
"""

import os
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE_URL = "http://127.0.0.1:8000"
EVIDENCE_DIR = Path(__file__).parent.parent.parent / "docs" / "jarvis-ui" / "evidence" / "phase-3" / "screenshots"
EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

VIEWPORTS = [
    {"name": "1440x900", "width": 1440, "height": 900},
    {"name": "1280x720", "width": 1280, "height": 720},
]


def run_verification(viewport: dict) -> list[str]:
    """Run all checks for a single viewport size. Returns list of errors."""
    name = viewport["name"]
    errors = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": viewport["width"], "height": viewport["height"]})

        try:
            page.goto(BASE_URL, wait_until="networkidle", timeout=15000)
        except Exception as e:
            errors.append(f"[{name}] Page load failed: {e}")
            browser.close()
            return errors

        # --- 1. E-stop button: visible & enabled, NEVER clicked ---
        try:
            estop = page.locator("#estop-btn")
            assert estop.is_visible(), "#estop-btn not visible"
            assert estop.is_enabled(), "#estop-btn not enabled"
            print(f"  [{name}] ✅ #estop-btn visible and enabled (NEVER clicked)")
        except AssertionError as e:
            errors.append(f"[{name}] ESTOP: {e}")

        # --- 2. Screen sharing / monitoring toggle on Home tab ---
        try:
            home_tab = page.locator("#tab-home-btn, [data-tab='home'], button:has-text('Home')")
            if home_tab.count() > 0:
                home_tab.first.click()
                page.wait_for_timeout(300)

            share_btn = page.locator("#cc-share-screen-btn")
            assert share_btn.is_visible(), "#cc-share-screen-btn not visible"
            initial_text = share_btn.text_content().strip()
            assert "Share screen" in initial_text, f"Expected 'Share screen', got '{initial_text}'"
            print(f"  [{name}] ✅ #cc-share-screen-btn visible with text '{initial_text}'")

            badge = page.locator("#screen-monitor-badge")
            assert not badge.is_visible(), "#screen-monitor-badge should initially be hidden"
            print(f"  [{name}] ✅ #screen-monitor-badge initially hidden")

            # Take screenshot of home dashboard with screen share button
            page.screenshot(path=str(EVIDENCE_DIR / f"{name}-01-home-screen-share-initial.png"))
            print(f"  [{name}] 📸 Saved initial screen controls screenshot")

            # Click toggle to start monitoring
            share_btn.click()
            page.wait_for_timeout(400)

            toggled_text = share_btn.text_content().strip()
            assert "Stop sharing" in toggled_text, f"Expected 'Stop sharing', got '{toggled_text}'"
            assert badge.is_visible(), "#screen-monitor-badge should be visible after toggle"
            badge_text = badge.text_content().strip()
            assert "Monitoring ON" in badge_text, f"Expected 'Monitoring ON', got '{badge_text}'"
            print(f"  [{name}] ✅ Screen monitoring enabled: '{toggled_text}' and '{badge_text}' badge visible")

            page.screenshot(path=str(EVIDENCE_DIR / f"{name}-02-screen-monitoring-on.png"))
            print(f"  [{name}] 📸 Saved monitoring ON screenshot")

            # Click toggle to stop monitoring
            share_btn.click()
            page.wait_for_timeout(300)

            stopped_text = share_btn.text_content().strip()
            assert "Share screen" in stopped_text, f"Expected 'Share screen' after stop, got '{stopped_text}'"
            assert not badge.is_visible(), "#screen-monitor-badge should be hidden after stop"
            print(f"  [{name}] ✅ Screen monitoring stopped cleanly: '{stopped_text}' and badge hidden")

            page.screenshot(path=str(EVIDENCE_DIR / f"{name}-03-screen-monitoring-off.png"))
            print(f"  [{name}] 📸 Saved monitoring OFF screenshot")

        except AssertionError as e:
            errors.append(f"[{name}] Screen monitoring controls: {e}")
            page.screenshot(path=str(EVIDENCE_DIR / f"{name}-screen-controls-ERROR.png"))

        # --- 3. Chat tab & Active Desktop Drawer ---
        try:
            chat_tab = page.locator("#tab-chat-btn, [data-tab='chat'], button:has-text('Chat')")
            if chat_tab.count() > 0:
                chat_tab.first.click()
                page.wait_for_timeout(400)

            drawer = page.locator("#active-desktop-drawer")
            assert drawer.count() > 0, "#active-desktop-drawer exists in DOM"
            print(f"  [{name}] ✅ #active-desktop-drawer exists in DOM")

            page.screenshot(path=str(EVIDENCE_DIR / f"{name}-04-chat-active-desktop.png"))
            print(f"  [{name}] 📸 Saved Chat active desktop screenshot")

        except AssertionError as e:
            errors.append(f"[{name}] Active Desktop drawer: {e}")
            page.screenshot(path=str(EVIDENCE_DIR / f"{name}-drawer-ERROR.png"))

        browser.close()

    return errors


def main():
    print("=" * 60)
    print("Phase 3 Live Browser Verification — Computer Use & Screen Monitoring")
    print(f"Backend: {BASE_URL}")
    print(f"Evidence dir: {EVIDENCE_DIR}")
    print("=" * 60)

    all_errors = []

    for vp in VIEWPORTS:
        print(f"\n--- Viewport: {vp['name']} ({vp['width']}x{vp['height']}) ---")
        errs = run_verification(vp)
        all_errors.extend(errs)
        for e in errs:
            print(f"  ❌ {e}")

    print("=" * 60)
    if all_errors:
        print(f"❌ FAILED — {len(all_errors)} error(s):")
        for e in all_errors:
            print(f"  • {e}")
        sys.exit(1)
    else:
        screenshots = list(EVIDENCE_DIR.glob("*.png"))
        print(f"✅ ALL CHECKS PASSED — {len(screenshots)} screenshot(s) saved to:")
        print(f"   {EVIDENCE_DIR}")
        for s in sorted(screenshots):
            print(f"   • {s.name}")
    print("=" * 60)


if __name__ == "__main__":
    main()
