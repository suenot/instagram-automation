"""The steps of Instagram's post editor that both publishers take: the service (posting.py) and igpub (browser.py)."""

import asyncio
import re
import time

from inbox_automation import InboxError
from inbox_automation.browser import one

from . import human
from .session import NOT_NOW, ORIGIN, blocked

# The menu shows Post at once, or behind New post or Create.
CREATE = tuple(f'a:not(main a):has(svg[aria-label="{name}"])' for name in ("Post", "New post", "Create"))
DIALOG = '[role="dialog"]'
FILES = f'{DIALOG} input[type="file"]'
EDIT = f'{DIALOG}[aria-label="Edit"]'
CROP = f'{DIALOG} button:has(svg[aria-label="Select crop"])'
GRAPHQL = re.compile(r"/graphql")
FACEBOOK = b"fetchFBCrosspostingMetadataQuery"
CAPTION_LABEL = re.compile(r"^(Write a caption\.\.\.|Add a caption(?:\.\.\.)?|Description)$")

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


async def only_instagram(route):
    """The editor offers to share to Facebook as well, and for photos the switch is on. Without this answer it does not offer it."""
    if FACEBOOK in (route.request.post_data_buffer or b""):
        await route.abort()
    else:
        await route.fallback()


async def until(page, ready, seconds, error):
    deadline = time.monotonic() + seconds
    while not await ready():
        if problem := blocked(page.url):
            raise problem
        if time.monotonic() > deadline:
            raise error
        await asyncio.sleep(0.25)


async def open_new_post(page, timeout):
    """The home page, then its menu, until the file field is there. Dialogs over the page are put off."""
    await page.route(GRAPHQL, only_instagram)
    await page.goto(ORIGIN + "/", wait_until="domcontentloaded", timeout=timeout * 1000)
    if not await _english(page):
        await page.goto(ORIGIN + "/?hl=en", wait_until="domcontentloaded", timeout=timeout * 1000)
        await until(page, lambda: _english(page), 5, InboxError("LANGUAGE", "Set the language of this Instagram account to English to publish from here.", 3))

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

    await until(page, offered, timeout, InboxError("PAGE_CHANGED", "Instagram's page did not open a new post.", 3))


async def _english(page) -> bool:
    return (await page.locator("html").get_attribute("lang") or "").startswith("en")


async def show_whole(page, timeout):
    """Instagram cuts every file to a square unless told otherwise."""
    control, notice = page.locator(CROP).filter(visible=True), page.locator(DIALOG).get_by_role("button", name="OK", exact=True).filter(visible=True)

    async def loaded():
        if await notice.count() == 1:  # "Video posts are now shared as reels"
            await human.click(page, notice)
        return await control.count() > 0

    await until(page, loaded, 2 * timeout, InboxError("MEDIA_REFUSED", "Instagram did not take the file.", 3))
    await human.click(page, await one(control, "the crop control"))
    whole = page.locator(DIALOG).get_by_role("button", name=re.compile("^Original")).filter(visible=True)
    await until(page, lambda: some(whole), 10, InboxError("UI_CHANGED", "Instagram's editor does not offer the original shape.", 3))
    await human.click(page, await one(whole, "the original shape"))

    async def uncut():
        hidden = await page.locator(DIALOG).evaluate_all(HIDDEN)
        return hidden is not None and hidden <= 2

    await until(page, uncut, 10, InboxError("MEDIA_CUT", "Instagram would cut this file; crop it to another shape first.", 3))


async def next_step(page, arrived, timeout):
    await human.click(page, await one(page.locator(DIALOG).get_by_role("button", name="Next", exact=True).filter(visible=True), "the Next button"))
    await until(page, lambda: some(arrived), timeout, InboxError("UI_CHANGED", "Instagram's editor did not go on to its next step.", 3))


async def some(locator) -> bool:
    return await locator.count() > 0


async def lexical_text(editor):
    """The text of Instagram's rich text field, with its line breaks."""
    return await editor.locator(":scope > p").evaluate_all(r"""paragraphs => {
        const text=node => node.nodeType===Node.TEXT_NODE ? node.nodeValue :
            node.nodeName==='BR' ? '\n' : Array.from(node.childNodes).map(text).join('');
        return paragraphs.map(paragraph => paragraph.children.length===1 &&
            paragraph.firstElementChild.tagName==='BR' ? '' : text(paragraph)).join('\n');
    }""")
