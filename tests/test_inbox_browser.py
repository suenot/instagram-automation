"""The page requests and the composer in the real browser, against an invented page. Nothing leaves this computer.

Run with INSTAGRAM_AUTOMATION_BROWSER_TESTS=1.
"""

import os

import pytest

from inbox_automation import InboxError
from inbox_automation.browser import browser_session

from direct_page import HTML, READ, SCRIPT, SEND, Mailbox, raw_message, raw_thread
from instagram_automation.inbox import Instagram

pytestmark = pytest.mark.skipif(not os.environ.get("INSTAGRAM_AUTOMATION_BROWSER_TESTS"), reason="needs the browser")
DRAFT, NO_FIELD = "33333", "44444"  # what the invented page does with these conversations
TEXT = "Привет, Ann\n\nsecond line \U0001f334"


async def test_read_and_send_in_the_real_browser(tmp_path):
    mailbox = Mailbox({key: raw_thread(key, [raw_message(1, 1000, text="hello")]) for key in ("55555", DRAFT, NO_FIELD)})

    async def answer(route):
        url = route.request.url
        if url.endswith("/api/graphql"):
            await route.fulfill(json=mailbox.answer(route.request.post_data))
        elif url.endswith(".js"):
            await route.fulfill(content_type="text/javascript", body="var __d = () => {};\n" + SCRIPT)
        else:
            await route.fulfill(content_type="text/html", body=HTML)

    (tmp_path / "profile").mkdir()
    async with browser_session(tmp_path / "profile") as context:
        await context.route("**/*", answer)
        client = await Instagram(context, timeout=10).open()
        assert client.handle == "max.owner"
        assert "Ann Lee" in await client.shown() and "5m" not in await client.shown()
        assert [m["text"] for m in await client.messages("55555")] == ["hello"]
        assert await client.send("55555", TEXT, None) is None and mailbox.sent == []
        boundary = []
        sent = await client.send("55555", TEXT, lambda: boundary.append(len(mailbox.sent)))
        assert sent == {"id": "9000.mid.$sent", "created_at": "1970-01-01T00:00:09.000Z"}
        assert boundary == [0] and len(mailbox.sent) == 1 and mailbox.sent[0]["text"].split() == TEXT.split()
        # The page was told that its read mark was taken; Instagram never heard of it.
        assert await client.page.evaluate("document.body.dataset.marked") == "yes"
        assert READ not in {name for name, *_ in mailbox.asked} and SEND in {name for name, *_ in mailbox.asked}
        for conversation, expected in ((DRAFT, "DRAFT_PRESENT"), (NO_FIELD, "CANNOT_REPLY")):
            client.timeout = 5
            with pytest.raises(InboxError) as failure:
                await client.send(conversation, "x", None)
            assert failure.value.code == expected
