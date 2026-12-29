"""Optional local browser smoke test. Run from backend with the local demo stack up."""

import os
import uuid
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.db import engine, verify_target
from sqlalchemy import text
from playwright.sync_api import sync_playwright, expect


def exercise():
    assert os.environ["FORGEPILOT_MODE"] == "demo"
    with engine.begin() as c:
        verify_target(c)
    username = "smoke45_" + uuid.uuid4().hex[:16]
    secret = uuid.uuid4().hex
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("FP_BROWSER", "chrome"))
        page = browser.new_page(viewport={"width": 1366, "height": 940})
        page.set_default_timeout(9000)
        errors = []
        streams = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "response",
            lambda r: streams.append(r.status) if "/events?" in r.url else None,
        )

        def btn(name):
            return page.get_by_role("button", name=name, exact=True)

        def click(name):
            btn(name).click()

        def capture(name):
            if folder := os.getenv("FP_CAPTURE"):
                page.screenshot(path=str(Path(folder) / (name + ".png")))

        try:
            page.goto("http://127.0.0.1:15173/")
            click("第一次使用？创建账号")
            page.locator("input[autocomplete=username]").fill(username)
            page.locator("input[type=password]").first.fill(secret)
            page.locator("input[type=password]").last.fill(secret)
            click("注册并进入")
            expect(page.locator(".inputs tbody tr")).to_have_count(3)
            if "--chat" in sys.argv:
                width = page.locator(".inputs table").evaluate("(el)=>el.offsetWidth")
                click("AI 助手")
                assert page.locator(".inputs table").evaluate("(el)=>el.offsetWidth") == width
                click("通用对话")
                page.on("dialog", lambda d: d.accept())
                card = page.locator(".scard").last

                def ask(q):
                    count = page.locator(".scard").count()
                    page.locator(".composer textarea").fill(q)
                    click("发送 ↑")
                    expect(page.locator(".scard")).to_have_count(
                        count + 1, timeout=12000
                    )

                ask("生成2027年1月生产计划")
                click("创建并开始排程")
                expect(card).to_contain_text("方案 B", timeout=15000)
                ask("把产品A需求改为350件再试算")
                expect(card).to_contain_text("300 → 350")
                capture("change")
                click("仅试算")
                expect(card).to_contain_text("r6", timeout=15000)
                expect(card).to_contain_text("私有试算")
                page.reload()
                click("AI 助手")
                click("通用对话")
                expect(card).to_contain_text("私有试算")
                capture("trial")
                click("保存约束并重算")
                expect(card).to_contain_text("r9", timeout=15000)
                ask("选择方案 B")
                click("选择方案 B")
                expect(card).to_contain_text("✓ 已选")
                ask("确认正式计划")
                click("核对正式计划")
                expect(btn("确认写入正式计划")).to_be_disabled()
                capture("review")
                card.locator("input").check()
                click("确认写入正式计划")
                expect(card).to_contain_text("已确认正式计划")
                ask("从 r9 创建分支")
                click("从 r9 创建分支")
                expect(card).to_contain_text("分支来源")
                capture("branch")
                card.get_by_text("查看工作台").click()
                expect(page.locator(".canvas")).to_contain_text("分支来源")
                if btn("关闭助手").is_visible():
                    click("关闭助手")
                click("询问 AI")
                click("发送 ↑")
                expect(card).to_contain_text("分支来源", timeout=10000)
                assert not errors, errors
                print("Chat scheduling smoke passed")
                return
            click("排程管理")
            page.get_by_role("link", name="排程任务").click()
            click("＋ 新建排程")
            expect(btn("创建任务")).to_be_visible()
            capture("create")
            click("创建任务")
            click("开始排程")
            click("选择方案 B")
            expect(page.locator(".picked")).to_contain_text("方案 B")
            page.reload()
            expect(page.locator(".picked")).to_contain_text("方案 B")
            capture("compare")
            page.locator(".desk").evaluate("(el)=>el.scrollTo(0,el.scrollHeight)")
            capture("details")
            page.locator(".proposal").first.get_by_text("查看明细").click()
            expect(page.locator(".picked")).to_contain_text("方案 B")
            page.locator(".timeline button").first.click()
            expect(page.locator(".warn").first).to_contain_text("仅供阅读")
            expect(btn("确认方案")).to_have_count(0)
            btn("返回最新版本").first.click()
            click("确认方案")
            expect(btn("确认写入正式计划")).to_be_disabled()
            capture("confirm")
            page.locator("dialog input").check()
            click("确认写入正式计划")
            expect(page.locator(".successnote").first).to_contain_text("当月正式计划")
            click("结束任务")
            expect(page.locator(".titleline h1")).to_contain_text("已完成")
            click("← 返回排程任务")
            page.set_viewport_size({"width": 390, "height": 844})
            click("＋ 新建排程")
            click("创建任务")
            click("开始排程")
            click("选择方案 A")
            expect(page.locator(".picked")).to_contain_text("方案 A")
            capture("mobile")
            assert page.evaluate(
                "document.body.scrollWidth<=innerWidth && document.querySelector('.desk').scrollWidth<=innerWidth"
            )
            click("确认方案")
            page.locator("dialog input").first.check()
            expect(btn("确认写入正式计划")).to_be_disabled()
            page.locator("dialog input").last.check()
            click("确认写入正式计划")
            expect(page.locator(".successnote").first).to_contain_text("当月正式计划")
            click("后台生成报告")
            page.get_by_role("link", name="在报告中心查看 →").click()
            expect(page.locator(".rc-heading")).to_contain_text("已完成", timeout=30000)
            expect(page.locator(".rc-view")).to_contain_text("需求量")
            assert page.locator("a[download]").count() == 0
            click("← 返回报告列表")
            click("阅读报告")
            expect(page.locator(".rc-view")).to_contain_text("需求量")
            assert not errors, errors
            assert 200 in streams, streams
            print("Planning smoke passed", streams)
        except Exception:
            print(errors, streams, page.locator("body").inner_text()[-1050:])
            capture("failure")
            raise
        finally:
            browser.close()
            with engine.begin() as c:
                verify_target(c)
                space = c.scalar(
                    text(
                        "DELETE FROM chat_user WHERE username=:u RETURNING workspace_id"
                    ),
                    {"u": username},
                )
                if space:
                    c.execute(text("DELETE FROM workspace WHERE id=:w"), {"w": space})


if __name__ == "__main__":
    exercise()
