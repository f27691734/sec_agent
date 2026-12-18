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
        links = {"示例报告", "审计记录", "企业规范", "架构分析", "覆盖与原件", "安全问题"}
        page.get_by_role("link" if label in links else "button", name=label, exact=True).click()

    def supply(name="demo.zip"):
        page.locator(".dropzone input[type=file]").set_input_files({
            "name": name, "mimeType": "application/zip", "buffer": source_archive(),
        })

    page.get_by_text("暂无审计记录").wait_for()
    assert page.url == url + "/#/dashboard"
    assert page.locator(".metric").count() == 4
    assert page.get_by_role("radio", name="标准审计").is_checked()
    click("切换深色模式")
    page.reload()
    click("切换浅色模式")
    click("使用帮助")
    page.get_by_text("服务与帮助").wait_for()
    click("关闭")
    click("示例报告")
    page.get_by_text("示例审计报告").wait_for()
    assert page.url.endswith("#/example")
    page.reload()
    page.locator(".finding-title").first.click()
    assert page.get_by_role("button", name="确认为问题").count() == 0
    click("返回列表")
    supply()
    with page.expect_request("**/api/audits?*") as created:
        click("创建审计任务")
    assert "mode=audit&profile=standard" in created.value.url
    page.get_by_text("当前阶段 · 1 / 6").wait_for()
    task_url = page.url
    assert task_url.startswith(url + "/#/audits/")
    page.reload()
    page.get_by_text("当前阶段 · 1 / 6").wait_for()
    click("导入统计")
    page.get_by_label("脱敏运行统计").fill(
        "===== Recent SubAgent Files =====\n2\n===== Recent SubAgent Storage =====\n0.12 MiB\n"
        "must never upload\nD01 P01 09:20:00 Explore A01\nD02 P01 09:20:05 general-purpose A02\n"
        "A01 ? calls 1 events 13 start 09:20:15 end 09:21:15 span 59.8 s\n"
        "A02 ? calls 1 events 20 start 09:20:25 end 09:22:00 span 95.3 s")
    with page.expect_request("**/activity") as req:
        click("保存统计")
    assert "must never upload" not in req.value.post_data
    page.get_by_text("首次达到峰值", exact=False).wait_for()
    assert page.locator(".track i.peak").count() == 2
    assert page.locator(".numbers strong").all_text_contents() == ["2", "2", "2", "33", "00:02:00"]
    click("委派记录")
    page.get_by_text("D02", exact=True).wait_for()
    click("收起明细")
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
    assert "finding=2" in page.url, page.url
    page.reload()
    page.locator(".finding-detail").wait_for()
    assert page.get_by_label("搜索问题").input_value() == "汇总数量"
    click("确认为问题")
    page.get_by_text("人工确认 1 个", exact=False).first.wait_for()
    click("企业规范")
    page.get_by_label("选择规范").select_option("SC-ORG-01")
    assert page.locator(".issue").count() == 1
    standards_url = page.url
    assert standards_url.startswith(task_url + "/standards?")
    click("架构分析")
    page.locator("article table").wait_for()
    architecture_url = page.url
    assert architecture_url.startswith(task_url + "/architecture?")
    page.go_back()
    page.get_by_label("选择规范").wait_for()
    assert page.url == standards_url
    assert page.get_by_label("选择规范").input_value() == "SC-ORG-01"
    page.go_forward()
    page.locator("article table").wait_for()
    assert page.url == architecture_url
    other = page.context.new_page()
    other.goto(architecture_url)
    other.locator("article table").wait_for(timeout=8000)
    other.get_by_role("button", name="返回列表").click()
    other.locator("a.job-row").wait_for(timeout=8000)
    assert other.url.endswith("#/audits")
    other.close()
    assert page.locator("article img").count() == 0
    click("原文")
    page.reload()
    page.get_by_text("![external]", exact=False).first.wait_for()
    click("预览")
    page.set_viewport_size({"width": 375, "height": 812})
    click("查看明细")
    click("活动时间线")
    page.get_by_text("09:20:15 – 09:21:15").wait_for()
    assert page.evaluate("document.body.scrollWidth <= innerWidth")
    click("更新统计")
    page.get_by_label("脱敏运行统计").fill("\n".join(
        f"D{i} P01 10:00:00 Explore A{i}" for i in range(1, 102)))
    click("覆盖统计")
    click("下一页")
    page.get_by_text("A101", exact=True).wait_for()
    click("委派记录")
    page.get_by_text("D01", exact=True).wait_for()
    click("下一页")
    page.get_by_text("D101", exact=True).wait_for()
    assert "activity=calls" in page.url and "page=2" in page.url
    page.reload()
    page.get_by_text("D101", exact=True).wait_for()
    click("更新统计")
    page.once("dialog", lambda dialog: dialog.accept())
    click("清除统计")
    page.get_by_role("button", name="导入统计").wait_for()
    click("覆盖与原件")
    page.reload()
    page.get_by_role("heading", name="审计覆盖范围").wait_for()
    click("安全问题")
    click("返回列表")
    page.locator(".job-row [data-title=文件]", has_text="1").wait_for()
    page.locator(".job-row [data-title=行数]", has_text="400").wait_for()
    page.locator(".job-row [data-title=确认]", has_text="1").wait_for()
    assert page.url.endswith("#/dashboard")
    page.get_by_role("radio", name="威胁建模").check()
    supply("model.zip")
    with page.expect_request("**/api/audits?*") as created:
        click("打开模型草稿")
    assert "mode=threat" in created.value.url and "profile=" not in created.value.url
    assert not page.locator(".activity").count()
    box = page.locator("textarea")
    assert "## Principals" in box.input_value()
    box.fill("# 我的模型\n\n## System\n\n测试模型")
    page.once("dialog", lambda dialog: dialog.dismiss())
    click("审计记录")
    assert "我的模型" in box.input_value()
    model_url = page.url
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.go_back()
    page.wait_for_url(model_url)
    assert "我的模型" in box.input_value()
    click("保存草稿")
    page.get_by_text("v2", exact=True).wait_for()
    click("确认模型")
    page.locator(".model").wait_for()
    assert page.url == model_url + "/preview"
    page.reload()
    page.locator(".model").wait_for()
    with page.expect_download() as info:
        page.get_by_text("下载模型").click()
    assert info.value.path().read_text().startswith("# 我的模型")
    assert page.evaluate("document.body.scrollWidth <= innerWidth")
    click("返回列表")
    click("审计记录")
    page.get_by_label("搜索软件包").fill("model")
    page.get_by_label("筛选任务状态").select_option("completed")
    filtered = page.url
    page.reload()
    page.locator("a.job-row").wait_for()
    assert page.get_by_label("搜索软件包").input_value() == "model"
    assert page.get_by_label("筛选任务状态").input_value() == "completed"
    page.locator("a.job-row").click()
    assert "我的模型" in box.input_value()
    page.reload()
    box.wait_for()
    page.on("dialog", lambda dialog: dialog.accept())
    click("删除任务")
    page.get_by_text("没有匹配的记录").wait_for()
    assert page.url == filtered
    page.get_by_label("搜索软件包").fill("")
    page.get_by_label("筛选任务状态").select_option("draft")
    page.get_by_text("没有匹配的记录").wait_for()
    page.get_by_label("筛选任务状态").select_option("all")
    page.locator(".job-row").wait_for()
    page.goto(model_url)
    page.get_by_text("找不到任务或已过期。").wait_for()
    click("查看审计记录")
    page.locator(".job-row").wait_for()
    page.goto(url + "/#/audits/../wrong")
    page.get_by_text("页面不存在，请检查链接。").wait_for()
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
            page = browser.new_context().new_page()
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
