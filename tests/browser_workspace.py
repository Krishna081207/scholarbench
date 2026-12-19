"""Run against a disposable local ScholarBench stack with Playwright installed."""

import argparse
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from test_research import make_pdf


def run(url: str, channel: str | None):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel, headless=True)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(url + "/#library")
        expect(page.locator(".workspace-account")).to_be_visible(timeout=30000)
        page.locator("input[type=file]").first.set_input_files({
            "name": "Survey.pdf", "mimeType": "application/pdf",
            "buffer": make_pdf("The survey counted 37 trees in Plot Delta."),
        })
        expect(page.get_by_text("1 PDF ready to ask.", exact=True)).to_be_visible(timeout=120000)
        page.get_by_role("button", name="Ask these papers").click()
        engine = page.get_by_label("Answer engine")
        expect(engine.locator("option")).to_have_text(["LangGraph · Workflow", "Rust · Direct"])
        engine.select_option("rust")
        question = page.locator("#research-question")
        toggle = page.get_by_label("Temporary chat")
        send = page.get_by_role("button", name="Send", exact=True)
        question.fill("How many trees?")
        toggle.check()
        expect(question).to_have_value("")
        question.fill("Standalone draft")
        toggle.uncheck()
        expect(question).to_have_value("How many trees?")
        send.click()
        expect(page.locator("article").filter(has_text="How many trees?")).to_be_visible(timeout=140000)
        page.reload()
        expect(page.get_by_text("How many trees?", exact=True)).to_be_visible(timeout=30000)
        expect(engine).to_have_value("rust")
        expect(page.get_by_text("ScholarBench · Rust · Direct", exact=True)).to_be_visible()
        print("PASS saved answer, drafts and refresh", flush=True)

        # Hold a response until after switching back to saved chat.
        pending = []
        page.route("**/api/ask", lambda route: pending.append(route))
        toggle.check()
        expect(question).to_have_value("")
        question.fill("Independent?")
        with page.expect_request("**/api/ask") as request:
            send.click()
        assert request.value.post_data_json["temporary"]
        assert "chat_request_id" not in request.value.post_data_json
        toggle.uncheck()
        pending.pop().fulfill(json={"answer": "Temporary result", "hits": []})
        expect(page.get_by_text("How many trees?", exact=True)).to_be_visible()
        expect(page.get_by_text("Temporary result")).to_have_count(0)
        toggle.check()
        expect(page.get_by_text("Temporary result")).to_be_visible()
        expect(question).to_have_attribute("placeholder", "Ask an independent question…")
        page.unroute("**/api/ask")
        toggle.uncheck()
        page.get_by_role("button", name="Clear chat").click()
        expect(page.get_by_text("How many trees?", exact=True)).to_have_count(0)
        page.reload()
        expect(page.get_by_text("Ask about a finding", exact=False)).to_be_visible(timeout=30000)
        assert page.request.get(url + "/api/research/history").json() == []
        print("PASS late answer isolation, temporary placeholder and persistent clear", flush=True)

        account = page.locator(".workspace-account summary")
        account.click()
        username = "tester_" + uuid4().hex[:8]
        password = uuid4().hex
        page.get_by_role("button", name="New account").click()
        page.get_by_label("Username").fill(username)
        page.get_by_label("Password").fill(password)
        page.get_by_role("button", name="Create account").click()
        expect(account).to_contain_text(username, timeout=30000)
        other = browser.new_page(viewport={"width": 390, "height": 820})
        other.goto(url + "/#library")
        expect(other.get_by_text("Upload a PDF or save a publication", exact=False)).to_be_visible(timeout=30000)
        other.locator(".workspace-account summary").click()
        other.get_by_label("Username").fill(username)
        other.get_by_label("Password").fill(password)
        other.get_by_role("button", name="Sign in").click()
        expect(other.locator(".workspace-account summary")).to_contain_text(username, timeout=30000)
        expect(other.get_by_role("heading", name="Survey", exact=True)).to_be_visible()
        other.locator(".workspace-account summary").click()
        expect(other.get_by_text("1 question · 0 comparisons", exact=True)).to_be_visible()
        assert other.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        other.get_by_role("button", name="Sign out").click()
        expect(other.get_by_text("Upload a PDF or save a publication", exact=False)).to_be_visible(timeout=30000)
        print("PASS separate mobile guest, account restore, usage and sign-out", flush=True)
        page.get_by_role("link", name="Library", exact=True).click()
        page.get_by_role("button", name="Remove embeddings").click()
        reindex = page.get_by_role("button", name="Reindex PDF")
        expect(reindex).to_be_visible(timeout=30000)
        expect(page.get_by_role("button", name="Ask these papers")).to_be_disabled()
        reindex.click()
        expect(page.get_by_role("button", name="Remove embeddings")).to_be_visible(timeout=120000)
        print("PASS embedding removal and reindex controls", flush=True)

        page.goto(url + "/benchmark")
        page.get_by_role("tab", name="Run evaluation").click()
        page.locator("#cases").fill('[{"question":"How many trees?","expected_answer_terms":["absent-term"]}]')
        page.get_by_role("button", name="Run benchmark").click()
        expect(page.get_by_text("answer pairs matched exactly", exact=False)).to_be_visible(timeout=140000)
        expect(page.get_by_text("Median latency")).to_have_count(2)
        page.locator(".caseItem summary").click()
        expect(page.get_by_text("Missing terms · absent-term")).to_have_count(2)
        expect(page.get_by_text("PYTHON · FIRST")).to_be_visible()
        expect(page.get_by_text("RUST · SECOND")).to_be_visible()
        assert not errors, errors
        print("PASS paired timings, execution order and missing terms", flush=True)
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:3000")
    parser.add_argument("--channel")
    args = parser.parse_args()
    run(args.base_url, args.channel)
