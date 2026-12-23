"""Optional Linux UI test. Pass the locally built installer and a Chromium path."""
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def exercise(browser, url, offline):
    context = browser.new_context(viewport={"width": 1060, "height": 746},
                                  permissions=["clipboard-read", "clipboard-write"])
    page = context.new_page()
    page.set_default_timeout(5000)
    errors, calls = [], []
    page.on("pageerror", lambda err: errors.append(str(err)))
    target = "https://192.0.2.20:8089" if offline else "http://127.0.0.1:8089"

    def mock(route):
        req = route.request
        key = req.url.split("/")[-1]
        if key == "state":
            route.continue_()
            return
        calls.append(key)
        if key == "connect":
            p = req.post_data_json
            assert p["host"] == "192.0.2.20" and p["user"] == "root" and p["password"] == "fixture"
            assert p["bind"] == ("0.0.0.0" if offline else "127.0.0.1")
            assert p["work"] == "/data/test dir"
            route.fulfill(json={"ready": "ok"} if p.get("fingerprint") else {"key": "SHA256:fixture"})
        elif key == "check":
            assert req.headers["x-image"] == "registry.example.org/team/agent-base:sec-agent-v1.0.0"
            route.fulfill(json={"status": "offline" if offline else "online"})
        elif key == "install":
            if offline:
                assert req.post_data_buffer == b"fixture-image" and req.headers["x-upload"] == "true"
            else:
                assert "x-image" in req.headers
            route.fulfill(json={"url": target, "password": "test-access" if offline else "",
                                "fingerprint": "A" * 64})
        else:
            raise AssertionError(key)

    page.route("**/api/*", mock)
    page.goto(url)
    page.fill("#host", "192.0.2.20")
    page.fill("#password", "fixture")
    page.fill("#work", "/data/test dir")
    if offline:
        page.select_option("#bind", "0.0.0.0")
    page.click("#connect")
    page.click("#confirm")
    page.locator("#source").wait_for()
    assert not page.input_value("#password")
    page.fill("#ref", "docker pull registry.example.org/team/agent-base:sec-agent-v1.0.0")
    page.click("#probe")
    if offline:
        page.locator("#fileView").wait_for()
        page.set_input_files("#archive", {"name": "demo.tar", "mimeType": "application/x-tar",
                                          "buffer": b"fixture-image"})
    page.click("#install")
    page.locator("#done").wait_for()
    assert calls == ["connect", "connect", "check", "install"]
    assert page.get_attribute("#open", "href") == target + "/"
    assert page.locator("#access").is_visible() == offline
    if offline:
        page.click("#showPass")
        assert page.input_value("#webPassword") == "test-access"
    page.click("#copyURL")
    page.locator("#toast").wait_for()
    assert page.evaluate("navigator.clipboard.readText()") == target
    assert not errors, errors
    if os.environ.get("INSTALLER_SCREENSHOTS"):
        page.screenshot(path=str(Path(os.environ["INSTALLER_SCREENSHOTS"]) / f"access-{offline}.png"))
    context.close()


if __name__ == "__main__":
    server = subprocess.Popen([sys.argv[1]], stdout=subprocess.PIPE, text=True)
    try:
        address = server.stdout.readline().strip()
        with sync_playwright() as pw:
            engine = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_BIN"))
            for upload in (True, False):
                exercise(engine, address, upload)
            engine.close()
        print("Installer UI passed for registry and file upload")
    finally:
        server.terminate()
        server.wait()
