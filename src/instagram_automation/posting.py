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
from .browser import CAPTION_LABEL, lexical_text
from .errors import PublishError
from .media import probe_video, validate_media
from .session import NOT_NOW, ORIGIN, blocked

# The menu shows Post at once, or behind New post or Create.
CREATE = tuple(f'a:not(main a):has(svg[aria-label="{name}"])' for name in ("Post", "New post", "Create"))
DIALOG = '[role="dialog"]'
FILES = f'{DIALOG} input[type="file"]'
CROP = f'{DIALOG} button:has(svg[aria-label="Select crop"])'
AI_LABEL = "Add AI label"
GRAPHQL = re.compile(r"/graphql")
FACEBOOK = b"fetchFBCrosspostingMetadataQuery"
CONFIGURE = re.compile(r"^/(?:api/v1/media|create)/configure(?:_sidecar|_to_clips)?/?$")
SHARED = re.compile(r"^\s*Your (?:post|reel) has been shared\.?\s*$")
NOT_SHARED = re.compile(r"could(?:n['’]t| not) be shared")
CODE = re.compile(r"[A-Za-z0-9_-]+")
PHOTOS = (".jpg", ".jpeg", ".png")
NARROWEST, WIDEST, ROUNDING = 3 / 4, 1.91, 0.01
SLOWEST = 250_000   # bytes a second an upload may be slow at before it counts as stuck
PROCESSING = 300    # seconds Instagram may work on a video after the upload

# How much of the previewed file is cut off, in pixels of the screen.
HIDDEN = """dialogs => {
  const shown = dialogs.filter(e => e.getClientRects().length).pop();
  const file = shown && (shown.querySelector('video') || [...shown.querySelectorAll('div')].find(e => /^url\\(.?blob/.test(getComputedStyle(e).backgroundImage)));
  if (!file) return null;
  const whole = file.getBoundingClientRect();
  let {left, right, top, bottom} = whole;
  for (let parent = file.parentElement; parent; parent = parent.parentElement) {
    const style = getComputedStyle(parent), box = parent.getBoundingClientRect();
    if (/hidden|clip/.test(style.overflowX)) { left = Math.max(left, box.left); right = Math.min(right, box.right); }
    if (/hidden|clip/.test(style.overflowY)) { top = Math.max(top, box.top); bottom = Math.min(bottom, box.bottom); }
  }
  return whole.width && whole.height ? Math.max(whole.width - (right - left), whole.height - (bottom - top)) : null;
}"""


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
    if any(abs(each / shapes[0] - 1) > 2 * ROUNDING for each in shapes):
        raise InboxError("INVALID_MEDIA", "Instagram gives all photos of a post the shape of the first and cuts the rest. Crop them to one shape first.")


PUBLISHING = Publishing(
    kinds=(Kind("photo", (1, 1), PHOTOS, 30 * 1024**2), Kind("carousel", (2, 10), PHOTOS, 30 * 1024**2), Kind("video", (1, 1), (".mp4",), 512 * 1024**2)),
    max_text=2200, ai_label=True, check=check)


async def publish(context, me: str, handle: str, post, before_send, timeout=45) -> str | None:
    """Fill in the editor and click Share once. Without before_send everything but the click is checked. Returns the address of the post."""
    page = await context.new_page()
    try:
        await page.route(GRAPHQL, only_instagram)
        await _opened(page, timeout)
        if await owner(context) != me:
            raise InboxError("ACCOUNT_MISMATCH", "This browser is signed in to another Instagram account; run login again.")
        await (await one(page.locator(FILES), "the file field of the post")).set_input_files([str(path) for path in post.media])
        await _uncut(page, timeout)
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


async def only_instagram(route):
    """The editor offers to share to Facebook as well, and for photos the switch is on. Without this answer it does not offer it."""
    if FACEBOOK in (route.request.post_data_buffer or b""):
        await route.abort()
    else:
        await route.fallback()


async def owner(context) -> str | None:
    return next((c["value"] for c in await context.cookies(ORIGIN) if c["name"] == "ds_user_id"), None)


async def _until(page, ready, seconds, error):
    deadline = time.monotonic() + seconds
    while not await ready():
        if problem := blocked(page.url):
            raise problem
        if time.monotonic() > deadline:
            raise error
        await asyncio.sleep(0.25)


async def _opened(page, timeout):
    """The home page, then its menu, until the file field is there. Dialogs over the page are put off."""
    await page.goto(ORIGIN + "/", wait_until="domcontentloaded", timeout=timeout * 1000)
    if not await _english(page):
        await page.goto(ORIGIN + "/?hl=en", wait_until="domcontentloaded", timeout=timeout * 1000)
        if not await _english(page):
            raise blocked(page.url) or InboxError("LANGUAGE", "Set the language of this Instagram account to English to publish from here.", 3)

    async def offered():
        if await page.locator(FILES).count():
            return True
        later = page.get_by_role("button", name=NOT_NOW).filter(visible=True)
        if await later.count() == 1:
            await later.click(timeout=5000)
        for name in CREATE:
            control = page.locator(name).filter(visible=True)
            if await control.count() == 1:
                try:
                    await control.click(trial=True, timeout=3000)
                except Exception:
                    return False  # something covers it
                await human.click(page, control)
                await page.wait_for_timeout(1500)
                return await page.locator(FILES).count() > 0
        return False

    await _until(page, offered, timeout, InboxError("PAGE_CHANGED", "Instagram's page did not open a new post.", 3))


async def _english(page) -> bool:
    return (await page.evaluate("document.documentElement.lang")).startswith("en")


async def _uncut(page, timeout):
    """Instagram cuts every file to a square unless told otherwise."""
    control, notice = page.locator(CROP).filter(visible=True), page.locator(DIALOG).get_by_role("button", name="OK", exact=True).filter(visible=True)

    async def loaded():
        if await notice.count() == 1:  # "Video posts are now shared as reels"
            await human.click(page, notice)
        return await control.count() > 0

    await _until(page, loaded, 2 * timeout, InboxError("MEDIA_REFUSED", "Instagram did not take the file.", 3))
    await human.click(page, await one(control, "the crop control"))
    whole = page.locator(DIALOG).get_by_role("button", name=re.compile("^Original")).filter(visible=True)
    await _until(page, lambda: _some(whole), 10, InboxError("UI_CHANGED", "Instagram's editor does not offer the original shape.", 3))
    await human.click(page, await one(whole, "the original shape"))

    async def uncut():
        hidden = await page.locator(DIALOG).evaluate_all(HIDDEN)
        return hidden is not None and hidden <= 2

    await _until(page, uncut, 10, InboxError("MEDIA_CUT", "Instagram would cut this file; crop it to another shape first.", 3))


async def _some(locator) -> bool:
    return await locator.count() > 0


async def _last_step(page, timeout):
    last = page.locator(f"{DIALOG}:has(input[role=switch])").last
    for arrived in (page.locator(f'{DIALOG}[aria-label="Edit"]').filter(visible=True), last.get_by_role("textbox", name=CAPTION_LABEL)):
        await human.click(page, await one(page.locator(DIALOG).get_by_role("button", name="Next", exact=True).filter(visible=True), "the Next button"))
        await _until(page, lambda: _some(arrived), timeout, InboxError("UI_CHANGED", "Instagram's editor did not go on to its next step.", 3))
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
