"""Optional Linux UI test. Pass the locally built installer and a Chromium path."""
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def exercise(browser, url, offline, runtime_dir=None):
    context = browser.new_context(viewport={"width": 1060, "height": 732},
                                  permissions=["clipboard-read", "clipboard-write"])
    page = context.new_page()
    page.set_default_timeout(5000)
    errors, calls = [], []
    page.on("pageerror", lambda err: errors.append(str(err)))
    target = "https://192.0.2.20:8089" if offline else "http://127.0.0.1:8089"

    if runtime_dir:
        # Load the pinned Wails production JS, with only the Windows message
        # endpoint simulated. This exercises the same JS API as the .exe.
        def index(route):
            response = route.fetch()
            scripts = '<script src="/ipc.js"></script><script src="/runtime.js"></script>'
            route.fulfill(response=response, body=response.text().replace("<head>", "<head>" + scripts))

        page.route(url.split("#")[0], index)
        page.route("**/ipc.js", lambda r: r.fulfill(path=runtime_dir / "ipc.js"))
        page.route("**/runtime.js", lambda r: r.fulfill(path=runtime_dir / "runtime_prod_desktop.js"))
        page.add_init_script("""
          window.actions = []
          window.maximized = false
          window.chrome.webview = { postMessage(msg) {
            if (msg.startsWith('C{')) {
              const call = JSON.parse(msg.slice(1))
              let result = window.maximized
              if (call.name.endsWith('ClipboardSetText')) {
                window.copied = call.args[0]
                result = true
              }
              window.wails.Callback(JSON.stringify({callbackid:call.callbackID, result}))
              return
            }
            window.actions.push(msg)
            if (msg === 'Q') document.body.dataset.quit = 'yes'
            if (msg === 'Wt') {
              window.maximized = !window.maximized
              window.dispatchEvent(new Event('resize'))
            }
          }}
        """)

    prefs = {"canRemember": True, "saved": False}
    removals = []

    def mock(route):
        req = route.request
        key = req.url.split("/")[-1]
        if key == "state":
            route.continue_()
            return
        if key == "preferences":
            route.fulfill(json=prefs)
            return
        if key == "save":
            v = req.post_data_json
            assert "password" not in v
            if v.get("forget"):
                prefs["saved"] = False
            route.fulfill(json=True)
            return
        if key == "prepare-uninstall":
            route.fulfill(json={"ticket": "handle", "peer": "root@192.0.2.20", "path": "/data/test dir/sec-agent-codeagent"})
            return
        if key == "cancel-uninstall":
            route.fulfill(json=True)
            return
        if key == "uninstall":
            p = req.post_data_json
            assert p["ticket"] == "handle"
            removals.append(p["purge"])
            route.fulfill(json={"removed": True, "purged": p["purge"]})
            return
        calls.append(key)
        if key == "connect":
            p = req.post_data_json
            if p.get("uninstall"):
                assert p["password"] == "" and p["saved"] and p["remember"]
                route.fulfill(json={"ticket": "handle", "peer": "root@192.168.1.10", "path": "/opt/sec-agent/sec-agent-codeagent"})
                return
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
    if runtime_dir:
        page.locator("#windowControls").wait_for()
        assert page.locator("#titlebar").evaluate(
            "el => getComputedStyle(el).getPropertyValue('--wails-draggable').trim()") == "drag"
        assert page.locator("#closeWindow").evaluate(
            "el => getComputedStyle(el).getPropertyValue('--wails-draggable').trim()") == "no-drag"

        def frame_style():
            return page.locator("body").evaluate("""el => {
                const css = getComputedStyle(el)
                return [css.borderWidth, css.borderRadius, css.borderColor]
            }""")

        normal_frame = ["1px", "8px", "rgb(182, 182, 182)"]
        assert frame_style() == normal_frame
        if os.environ.get("INSTALLER_SCREENSHOTS"):
            page.wait_for_timeout(350)
            page.screenshot(path=str(Path(os.environ["INSTALLER_SCREENSHOTS"]) / "frameless.png"),
                            omit_background=True)
        page.dblclick("#titlebar", position={"x": 470, "y": 26})
        page.locator('#maximize[title="还原"]').wait_for()
        assert frame_style()[:2] == ["0px", "0px"]
        assert page.is_visible("#maximize .restore")
        page.click("#maximize")
        page.locator('#maximize[title="最大化"]').wait_for()
        assert frame_style() == normal_frame
        assert page.is_visible("#maximize .expand")
        page.click("#minimize")
        assert page.is_visible("#uninstall")
        assert page.evaluate("window.actions.filter(x => x === 'Wt' || x === 'Wm')") == ["Wt", "Wt", "Wm"]
    else:
        assert not page.is_visible("#windowControls")
    assert not page.is_checked("#remember")
    page.fill("#host", "192.0.2.20")
    page.fill("#password", "fixture")
    page.fill("#work", "/data/test dir")
    assert page.is_hidden("#advanced")
    if offline:
        page.click("#options")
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
    if runtime_dir:
        assert page.evaluate("window.copied") == target
        page.click("#open")
        assert page.evaluate("window.actions.at(-1)") == "BO:" + target + "/"
    else:
        assert page.evaluate("navigator.clipboard.readText()") == target
    assert not errors, errors
    if os.environ.get("INSTALLER_SCREENSHOTS"):
        page.screenshot(path=str(Path(os.environ["INSTALLER_SCREENSHOTS"]) / f"access-{offline}.png"))
    # The same SSH connection can be used from the completion screen.
    page.click("#uninstall")
    page.locator("#removeDialog").wait_for()
    assert not page.is_checked("#purge")
    page.check("#purge")
    expect(page.locator("#purgeNote")).to_contain_text("源码")
    page.click("#cancelRemove")
    assert not removals
    page.click("#uninstall")
    page.locator("#removeDialog").wait_for()
    assert not page.is_checked("#purge")
    page.keyboard.press("Escape")
    assert not removals

    # Simulate reopening with a protected password, without putting it in the DOM.
    prefs.update({"server": {"Host": "192.168.1.10", "User": "root", "SSHPort": 22,
                             "Port": 8089, "Bind": "0.0.0.0", "Work": "/opt/sec-agent"},
                  "saved": True, "image": "registry.example.org/team/agent-base:sec-agent-v1.0.0"})
    page.reload()
    expect(page.locator("#remember")).to_be_checked()
    assert page.input_value("#host") == "192.168.1.10" and page.input_value("#bind") == "0.0.0.0"
    assert page.input_value("#ref") == prefs["image"] and not page.input_value("#password")
    if runtime_dir and os.environ.get("INSTALLER_SCREENSHOTS"):
        page.mouse.move(5, 5)
        page.wait_for_timeout(350)
        page.screenshot(path=str(Path(os.environ["INSTALLER_SCREENSHOTS"]) / "saved.png"), omit_background=True)
    page.click("#uninstall")
    page.locator("#removeDialog").wait_for()
    assert not page.is_checked("#purge")
    if runtime_dir and os.environ.get("INSTALLER_SCREENSHOTS"):
        page.mouse.move(5, 5)
        page.wait_for_timeout(350)
        page.screenshot(path=str(Path(os.environ["INSTALLER_SCREENSHOTS"]) / "removal.png"), omit_background=True)
    if offline:
        page.check("#purge")
    page.click("#confirmRemove")
    page.locator("#removed").wait_for()
    assert removals == [offline]
    page.click("#returnHome")
    page.uncheck("#remember")
    expect(page.locator("#password")).to_have_js_property("required", True)
    assert not page.input_value("#password")
    if runtime_dir:
        page.click("#closeWindow")
        page.locator("body[data-quit=yes]").wait_for()
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    server = subprocess.Popen([sys.argv[1]], stdout=subprocess.PIPE, text=True)
    try:
        address = server.stdout.readline().strip()
        with sync_playwright() as pw:
            engine = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_BIN"))
            for upload in (True, False):
                exercise(engine, address, upload)
                if os.environ.get("WAILS_RUNTIME"):
                    exercise(engine, address, upload, Path(os.environ["WAILS_RUNTIME"]))
            engine.close()
        print("Installer UI passed for registry and file upload")
    finally:
        server.terminate()
        server.wait()
