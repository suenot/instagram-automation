"""A post of the signed-in account through Instagram's own editor, with one click on Share.

It works in the browser of the running service, on a page of its own. `igpub` keeps its own adapter and journal.
"""

import asyncio
import re
import time
from urllib.parse import urlparse

from PIL import Image, ImageOps

from inbox_automation import InboxError, Kind, Publishing, Refused
from inbox_automation.browser import one

from . import human
from .editor import CAPTION_LABEL, DIALOG, EDIT, FILES, lexical_text, next_step, open_new_post, show_whole
from .errors import PublishError
from .media import probe_video, validate_media
from .session import ORIGIN, blocked

AI_LABEL = "Add AI label"
CONFIGURE = re.compile(r"^/(?:api/v1/media|create)/configure(?:_sidecar|_to_clips)?/?$")
SHARED = re.compile(r"^\s*Your (?:post|reel) has been shared\.?\s*$")
NOT_SHARED = re.compile(r"could(?:n['’]t| not) be shared")
CODE = re.compile(r"[A-Za-z0-9_-]+")
PHOTOS = (".jpg", ".jpeg", ".png")
NARROWEST, WIDEST, ROUNDING = 3 / 4, 1.91, 0.01
SAME = 0.005        # how far two photos of one shape may differ, because their sides are whole pixels
SLOWEST = 250_000   # bytes a second an upload may be slow at before it counts as stuck
PROCESSING = 300    # seconds Instagram may work on a video after the upload


def shape(path) -> float:
    with Image.open(path) as image:
        width, height = ImageOps.exif_transpose(image).size
    return width / height


def check(post):
    try:
        if post.kind == "video":
            probe_video(post.media[0])
            return
        for path in post.media:
            validate_media(path, "photo")
        shapes = [shape(path) for path in post.media]
    except PublishError as error:
        if error.code == "FFPROBE_MISSING":  # without ffprobe Instagram decides about the file, still before the click
            return
        raise InboxError("INVALID_MEDIA", "Instagram takes JPEG and PNG photos, and MP4 videos with H.264.") from None
    if any(not NARROWEST * (1 - ROUNDING) <= each <= WIDEST * (1 + ROUNDING) for each in shapes):
        raise InboxError("INVALID_MEDIA", "Instagram would cut this photo: it shows shapes from 3:4 to 1.91:1. Crop it first.")
    if any(abs(each / shapes[0] - 1) > SAME for each in shapes):
        raise InboxError("INVALID_MEDIA", "Instagram gives all photos of a post the shape of the first and cuts the rest. Crop them to one shape first.")


PUBLISHING = Publishing(
    kinds=(Kind("photo", (1, 1), PHOTOS, 30 * 1024**2), Kind("carousel", (2, 10), PHOTOS, 30 * 1024**2), Kind("video", (1, 1), (".mp4",), 512 * 1024**2)),
    max_text=2200, ai_label=True, check=check)


async def publish(context, me: str, handle: str, post, before_send, timeout=45) -> str | None:
    """Fill in the editor and click Share once. Without before_send everything but the click is checked. Returns the address of the post."""
    page = await context.new_page()
    try:
        await open_new_post(page, timeout)
        if await owner(context) != me:
            raise InboxError("ACCOUNT_MISMATCH", "This browser is signed in to another Instagram account; run login again.")
        await (await one(page.locator(FILES), "the file field of the post")).set_input_files([str(path) for path in post.media])
        await show_whole(page, timeout)
        dialog = await _last_step(page, timeout)
        field = await one(dialog.get_by_role("textbox", name=CAPTION_LABEL), "the caption field")
        if post.text:
            await human.enter_message(page, field, post.text)
        label = await one(dialog.get_by_role("switch", name=AI_LABEL, exact=True), "the AI label switch")
        if await label.is_checked() != post.ai_generated:
            await human.click(page, label)
        await human.settle(page)
        button = await one(dialog.get_by_role("button", name="Share", exact=True), "the Share button")
        await button.click(trial=True, timeout=30_000)
        await _as_asked(dialog, field, handle, post)
        if before_send is None:
            return None
        asked, answers = [], []
        page.on("request", lambda r: asked.append(r) if creates(r) else None)
        page.on("response", lambda r: answers.append(r) if creates(r.request) else None)
        before_send()
        await button.click(no_wait_after=True, timeout=30_000)
        return await _shared(page, me, post, asked, answers)
    finally:
        await page.close()


async def owner(context) -> str | None:
    return next((c["value"] for c in await context.cookies(ORIGIN) if c["name"] == "ds_user_id"), None)


async def _last_step(page, timeout):
    last = page.locator(f"{DIALOG}:has(input[role=switch])").last
    await next_step(page, page.locator(EDIT).filter(visible=True), timeout)
    await next_step(page, last.get_by_role("textbox", name=CAPTION_LABEL), timeout)
    return last


async def _as_asked(dialog, field, handle, post):
    """The last look before the click."""
    if await lexical_text(field) != post.text:
        raise InboxError("TEXT_MISMATCH", "Instagram's editor does not hold the requested text.", 3)
    switches = await dialog.locator("input[role=switch]").evaluate_all("all => all.map(e => [e.getAttribute('aria-label'), e.checked])")
    if any(on and name != AI_LABEL for name, on in switches):
        raise InboxError("SHARED_ELSEWHERE", "Instagram would share this post in another place too.", 3)
    if [on for name, on in switches if name == AI_LABEL] != [post.ai_generated]:
        raise InboxError("AI_LABEL_MISMATCH", "Instagram's editor did not keep the AI label as requested.", 3)
    if not await dialog.get_by_text(handle, exact=True).filter(visible=True).count():
        raise InboxError("ACCOUNT_MISMATCH", "Instagram's editor shows another account.", 3)


def creates(request) -> bool:
    return request.method == "POST" and bool(CONFIGURE.search(urlparse(request.url).path))


async def _shared(page, me, post, asked, answers) -> str | None:
    """The page uploads the files after the click, then asks for the post, for a video again and again until it is processed."""
    size = sum(path.stat().st_size for path in post.media)
    deadline = time.monotonic() + 120 + size / SLOWEST + (PROCESSING if post.kind == "video" else 0)
    refusal, said_shared = None, None
    while time.monotonic() < deadline:
        while answers:
            answer = answers.pop(0)
            refusal = f"HTTP {answer.status}" if 400 <= answer.status < 500 else None
            if url := await _address(answer, me):
                return url
        if await page.get_by_text(SHARED).filter(visible=True).count():
            said_shared = said_shared or time.monotonic()
            if time.monotonic() - said_shared > 5:
                return None  # published, but the answer did not name the post
        elif await page.locator(DIALOG).get_by_text(NOT_SHARED).filter(visible=True).count() and not answers:
            if not asked:
                raise Refused("UPLOAD_FAILED", "Instagram did not take the files.")
            if refusal:
                raise Refused("POST_REFUSED", f"Instagram did not take the post ({refusal}).")
            break
        if problem := blocked(page.url):
            raise problem
        await asyncio.sleep(0.25)
    raise InboxError("POST_UNCONFIRMED", "Instagram did not show the new post; look at the profile before another request.", 4)


async def _address(answer, me) -> str | None:
    try:
        media = (await asyncio.wait_for(answer.json(), 20)).get("media") or {}
        author, code = media.get("user") or {}, media.get("code")
        if str(author.get("pk") or author.get("id")) == me and isinstance(code, str) and CODE.fullmatch(code):
            return f"{ORIGIN}/{'reel' if media.get('product_type') == 'clips' else 'p'}/{code}/"
    except Exception:
        pass  # an answer without a post: still processing, or a refusal
    return None
