"""The post editor in the real browser, against an invented page. Nothing leaves this computer.

Run with INSTAGRAM_AUTOMATION_BROWSER_TESTS=1.
"""

import json
import os

import pytest

from inbox_automation import InboxError, Post, Refused
from inbox_automation.browser import browser_session

from editor_page import HANDLE, HTML, ME, PROCESSING, REFUSED, shared
from instagram_automation import posting

pytestmark = pytest.mark.skipif(not os.environ.get("INSTAGRAM_AUTOMATION_BROWSER_TESTS"), reason="needs the browser")


async def test_posts_in_the_real_browser(tmp_path, monkeypatch):
    async def click(page, locator, *_):  # nobody watches this page
        await locator.click()

    monkeypatch.setattr(posting.human, "click", click)
    sent, answers, page, clicks, uploads = [], [], [HTML], [], []

    async def answer(route):
        url = route.request.url
        if "/api/v1/media/" in url:
            sent.append((url.rstrip("/").rsplit("/", 1)[1], json.loads(route.request.post_data)))
            status, body = answers.pop(0) if answers else shared()
            await route.fulfill(status=status, content_type="application/json", body=body)
        elif "/rupload" in url:
            await route.fulfill(status=uploads.pop(0) if uploads else 200, body="{}")
        else:
            await route.fulfill(content_type="text/html", body=page[0])

    def post(text, *names, ai=False):
        media = tuple(tmp_path / name for name in names)
        for path in media:
            path.write_bytes(b"invented")
        kind = "video" if names[0].endswith(".mp4") else "photo" if len(names) == 1 else "carousel"
        return Post(kind=kind, text=text, media=media, audience="public", ai_generated=ai, folder=tmp_path)

    (tmp_path / "profile").mkdir()
    async with browser_session(tmp_path / "profile") as context:
        async def publish(what, dry=False, me=ME, handle=HANDLE):
            return await posting.publish(context, me, handle, what, None if dry else lambda: clicks.append(len(sent)), timeout=10)

        async def failure(what, **options):
            with pytest.raises(InboxError) as caught:
                await publish(what, **options)
            return caught.value.code

        await context.route("**/*", answer)
        await context.add_cookies([{"name": "ds_user_id", "value": ME, "url": "https://www.instagram.com"}])

        # Published, each with one click
        text = "Привет, мир \U0001f334\n\nsecond line & #tag\nlast"
        assert await publish(post(text, "one.png", ai=True), dry=True) is None and sent == [] and clicks == []
        assert await publish(post(text, "one.png", ai=True)) == "https://www.instagram.com/p/ABC_1-x/"
        assert await publish(post("", "one.png", "two.jpg")) == "https://www.instagram.com/p/ABC_1-x/"
        answers += [PROCESSING, shared(product_type="clips")]
        assert await publish(post("clip", "clip.mp4")) == "https://www.instagram.com/reel/ABC_1-x/"
        clip = ("configure_to_clips", {"text": "clip", "files": ["clip.mp4"], "ai": False, "whole": True})
        assert sent[0] == ("configure", {"text": text, "files": ["one.png"], "ai": True, "whole": True})
        assert sent[1][0] == "configure_sidecar" and sent[1][1]["files"] == ["one.png", "two.jpg"] and sent[1][1]["text"].strip() == ""
        assert sent[2:] == [clip, clip] and clicks == [0, 1, 2]
        answers.append((200, "{}"))
        assert await publish(post("no address", "one.png")) is None

        # Nothing was clicked
        before = len(clicks), len(sent)
        assert await failure(post("x", "one.png"), me="2000") == "ACCOUNT_MISMATCH"
        assert await failure(post("x", "one.png"), handle="another") == "ACCOUNT_MISMATCH"
        assert await failure(post("x", "broken.png")) == "MEDIA_REFUSED"
        for was, now, code in (("original = 'whole'", "original = 'same'", "MEDIA_CUT"), ("crossposting = true", "crossposting = false", "SHARED_ELSEWHERE"),
                               ('<html lang="en">', '<html lang="ru">', "LANGUAGE"), ('aria-label="Add a caption..."', 'aria-label="Add a caption..." oninput="this.firstChild.append(1)"', "TEXT_MISMATCH")):
            assert was in HTML
            page[0] = HTML.replace(was, now)
            assert await failure(post("some text", "one.png")) == code
        page[0] = "<script>if (!location.pathname.startsWith('/accounts/login')) location.replace('/accounts/login/')</script>"
        assert await failure(post("x", "one.png")) == "SIGNED_OUT"
        page[0] = HTML
        assert (len(clicks), len(sent)) == before

        # Clicked, but not published
        answers.append(REFUSED)
        with pytest.raises(Refused, match="HTTP 400"):
            await publish(post("refused", "one.png"))
        uploads.append(500)
        with pytest.raises(Refused, match="did not take the files"):
            await publish(post("not uploaded", "one.png"))
        answers.append((500, "{}"))
        assert await failure(post("unclear", "one.png")) == "POST_UNCONFIRMED"
        assert len(context.pages) == 1
