"""Optional integration check. Build frontend/dist first and install Playwright Chromium."""

import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from socket import socket

from playwright.sync_api import sync_playwright

from test_audits import source_archive
from test_report_import import originals, sample


def check(page, out, url):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: errors.append(req.url) if not req.url.startswith(url + "/") else None)
    page.goto(url)

    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    def supply():
        page.locator("main>section input[type=file]").set_input_files({
            "name": "demo.zip", "mimeType": "application/zip", "buffer": source_archive(),
        })

    supply()
    click("创建审计任务")
    page.get_by_text("当前阶段 · 1 / 6").wait_for()
    page.locator(".phases button").last.click()
    page.get_by_text("当前阶段 · 6 / 6").wait_for()
    click("提交审计结果")
    page.locator("input[webkitdirectory]").set_input_files(out)
    with page.expect_request("**/api/audits/import?*") as req:
        click("导入并查看")
    assert "must never upload" not in req.value.post_data
    page.get_by_label("搜索问题").fill("汇总数量")
    assert page.locator(".finding-title").count() == 1
    page.locator(".finding-title").first.click()
    click("确认为问题")
    page.get_by_text("人工确认 1 个", exact=False).first.wait_for()
    click("企业规范")
    page.get_by_label("选择规范").select_option("SC-ORG-01")
    assert page.locator(".issue").count() == 1
    click("架构分析")
    page.locator("article table").wait_for()
    assert page.locator("article img").count() == 0
    click("原文")
    page.get_by_text("![external]", exact=False).first.wait_for()
    click("预览")
    page.set_viewport_size({"width": 375, "height": 812})
    assert page.evaluate("document.body.scrollWidth <= innerWidth")
    click("覆盖与原件")
    click("安全问题")
    click("返回列表")
    click("威胁建模")
    supply()
    click("打开模型草稿")
    box = page.locator("textarea")
    assert "## Principals" in box.input_value()
    box.fill("# 我的模型\n\n## System\n\n测试模型")
    click("保存草稿")
    page.get_by_text("v2", exact=True).wait_for()
    click("确认模型")
    page.locator(".model").wait_for()
    with page.expect_download() as info:
        page.get_by_text("下载模型").click()
    assert info.value.path().read_text().startswith("# 我的模型")
    assert page.evaluate("document.body.scrollWidth <= innerWidth")
    click("返回列表")
    page.locator("button.record").first.click()
    assert "我的模型" in box.input_value()
    page.on("dialog", lambda dialog: dialog.accept())
    click("删除任务")
    page.get_by_text("暂无记录").wait_for()
    assert not errors, errors


def exercise(tmp):
    out = Path(tmp) / "run-1"
    out.mkdir()
    data = sample()
    data["architecture.md"] = ("# 架构概述\n\n## 项目结构\n\n|模块|说明|\n|---|---|\n|测试|数据|\n\n"
                               '<img src="https://example.org/bad">\n\n![external](https://example.org/test)')
    for key, value in originals(data).items():
        (out / key).write_bytes(value)
    (out / "nested").mkdir()
    (out / "nested/findings.json").write_text("must never upload")
    (out / "test.py").write_text("must never upload")
    with socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    url = "http://127.0.0.1:" + port
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.main:app", "--port", port, "--log-level", "warning"],
        env=dict(os.environ, AUDIT_DATA_DIR=tmp + "/db"),
    )
    try:
        for _ in range(80):
            try:
                with urllib.request.urlopen(url + "/api/health", timeout=1):
                    break
            except OSError:
                time.sleep(.1)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_BIN"))
            page = browser.new_page()
            page.set_default_timeout(8000)
            check(page, out, url)
            browser.close()
            print("Browser checks passed")
    finally:
        server.terminate()
        server.wait()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        exercise(directory)
