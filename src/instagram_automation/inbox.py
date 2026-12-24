"""Direct messages of one signed-in account, through Instagram's own web page.

The page asks Instagram for its inbox itself. This client watches that request, keeps its exact form and repeats it from
inside the page for other conversations and older messages. The ids of those queries change with Instagram's releases, so
they are read from the page's scripts. A message goes through the page's own composer and one click on Send.
"""

import asyncio
from functools import partial
import json
import re
import time
from urllib.parse import parse_qsl, urlencode, urlparse

from inbox_automation import Client, InboxError, Network, before_time, page_size
from inbox_automation.browser import one
from inbox_automation.cli import main as run
from inbox_automation.client import PAGE, accepted_message

from . import human
from . import inbox_parse as parse

ORIGIN = "https://www.instagram.com"
INBOX = ORIGIN + "/direct/inbox/"
GRAPHQL = "/api/graphql"
SIGNED_OUT = re.compile(r"^/accounts/(login/?$|logout|onetap|emailsignup|signup)")
CHALLENGE = re.compile(r"^/(challenge|checkpoint|auth_platform|consent)(/|$)|^/accounts/(login/two_|suspended|disabled)")
CONVERSATION_ID = re.compile(r"\d{5,40}")

LIST, OLDER, OLDER_PROFESSIONAL = "PolarisDirectInboxQuery", "IGDThreadListOffMsysPaginationQuery", "IGDThreadListProfessionalOffMsysPaginationQuery"
THREAD, HISTORY, ACCOUNT = "IGDThreadDetailQuery", "IGDMessageListOffMsysQuery", "IGDThreadListHeaderAccountSwitcherOffMsysQuery"
SEND = "IGDirectTextSendMutation"
# Opening a conversation tells the other side it was read; reading here must not.
READ_MARKS = re.compile(r"Mark\w*(Read|Seen)\w*Mutation")
# Instagram's queries take these from its release settings, and answer with errors only when one is missing.
SETTINGS = {
    OLDER: {"IGDMaxUnreadMessagesCount": 5, "IGDPinnedThreadsRenderEnabledGK": True, "IGDThreadListActionsEnabledGK": True},
    THREAD: {"IGDEnableOffMsysChatThemesQE": False, "IGDInitialMessagePageCount": PAGE, "IGDStoryReplyGroupingEnabled": False,
             "IGDHideSeenWhenReadReceiptsOffGK": False, "IGDSafetyNoticesWebEnabled": True},
    HISTORY: {"IGDInitialMessagePageCount": PAGE, "IGDStoryReplyGroupingEnabled": False},
    ACCOUNT: {},
}
SETTINGS[OLDER_PROFESSIONAL] = SETTINGS[OLDER]
NOT_SIGNED_IN, SLOW_DOWN = {1357001}, {1675004, 1390008}
ANSWER_WITHIN = 20  # seconds for one whole answer

FETCH = """async ([url, headers, body, limit]) => {
  const answer = await fetch(url, {method: 'POST', headers, body, credentials: 'include', signal: AbortSignal.timeout(limit)});
  return [answer.status, answer.url, await answer.text()];
}"""
QUERY_IDS = """async ([names, limit]) => {
  const urls = new Set([...document.querySelectorAll('script[src]')].map(e => e.src));
  for (const e of performance.getEntriesByType('resource')) if (/\\.js(\\?|$)/.test(e.name)) urls.add(e.name);
  const found = {};
  await Promise.all([...urls].filter(u => /cdninstagram|fbcdn|instagram\\.com/.test(u)).map(async u => {
    let text = '';
    try { text = await (await fetch(u, {signal: AbortSignal.timeout(limit)})).text(); } catch { return; }
    for (const name of names) {
      const id = text.match(new RegExp('__d\\\\("' + name + '_instagramRelayOperation",\\\\[\\\\],[^"]*"(\\\\d+)"'));
      if (id) found[name] = id[1];
    }
  }));
  return found;
}"""
# What the page shows right now. Instagram keeps it current itself, so a change here means "ask again". Ages such as "5m" change alone.
SHOWN = """() => {
  const list = document.querySelector('[data-pagelet="IGDInboxThreadListScrollableAreaPagelet"]') || document.querySelector('[role="main"]') || document.body;
  return document.title + '|' + (list ? list.innerText : '').slice(0, 4000).split('\\n').filter(line => !/^\\W*\\d+\\s?\\p{L}{1,4}\\W*$/u.test(line)).join('|');
}"""
EDITOR = '[contenteditable="true"][data-lexical-editor="true"]'
NOT_NOW = re.compile(r"^\s*(Not now|Не сейчас)\s*$", re.IGNORECASE)


def blocked(url: str) -> InboxError | None:
    path = urlparse(url).path or "/"
    if CHALLENGE.search(path):
        return InboxError("CHALLENGE", "Instagram asks for a verification; run login again and pass it in the window.")
    if SIGNED_OUT.search(path):
        return InboxError("SIGNED_OUT", "Instagram ended this session; run login again.")
    return None


def conversation_id(value: str) -> str:
    if not isinstance(value, str) or not CONVERSATION_ID.fullmatch(value):
        raise InboxError("INVALID_CONVERSATION", "Take the conversation id from the conversations list.")
    return value


def form_of(request) -> dict:
    """The form of one of the page's own queries, or nothing for any other request."""
    if request.method != "POST" or urlparse(request.url).path.rstrip("/") != GRAPHQL:
        return {}
    try:
        return dict(parse_qsl(request.post_data or "", keep_blank_values=True))
    except Exception:
        return {}  # a file upload is not text


def called(request) -> str:
    return form_of(request).get("fb_api_req_friendly_name", "")


def refused(answer: dict, code: int = 3) -> InboxError | None:
    """Instagram reports a refusal inside an answer with status 200."""
    errors = [e for e in answer.get("errors") or [] if isinstance(e, dict)]
    numbers = {parse.number(e.get("code")) for e in errors}
    if numbers & NOT_SIGNED_IN:
        return InboxError("SIGNED_OUT", "Instagram ended this session; run login again.")
    if numbers & SLOW_DOWN:
        return InboxError("RATE_LIMITED", "Instagram asks to slow down; try again later.", code)
    if errors:
        return InboxError("INSTAGRAM_ERROR", f"Instagram refused the request with code {', '.join(map(str, sorted(numbers)))}.", code)
    return None


def decoded(body: str) -> dict:
    answer = json.loads(body.removeprefix("for (;;);").strip().split("\n", 1)[0])
    if not isinstance(answer, dict):
        raise ValueError("not an answer")
    return answer


class Instagram(Client):
    def __init__(self, context, timeout=45):
        self.context, self.timeout = context, timeout
        self.page, self.me, self.handle, self.name = None, None, "", ""
        self.form, self.headers, self.inbox, self.ids = {}, {}, None, {}
        self._threads, self._seen, self._tasks = {}, asyncio.Event(), set()

    @property
    def owner(self) -> dict:
        return {"handle": self.handle, "name": self.name}

    async def open(self):
        """Open the mailbox and learn who is signed in."""
        self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
        await self.page.route(re.compile(re.escape(ORIGIN + GRAPHQL)), self._keep_unread)
        self.page.on("response", self._watch)
        await self.page.goto(INBOX, wait_until="domcontentloaded", timeout=self.timeout * 1000)
        await self._learned()
        user = (((await self._ask(ACCOUNT)).get("viewer") or {}).get("xdt_user")) or {}
        if not user.get("id") or not user.get("username"):
            raise InboxError("PAGE_CHANGED", "Instagram did not say who is signed in.", 3)
        self.me, self.handle, self.name = str(user["id"]), user["username"], user["username"]
        return self

    async def _keep_unread(self, route):
        name = called(route.request)
        if READ_MARKS.search(name):
            await route.fulfill(status=200, content_type="application/json", body='{"data":{},"extensions":{"is_final":true}}')
        else:
            await route.fallback()  # not continue_, which would step over whatever else watches this browser's requests

    def _watch(self, response):
        if response.status == 200 and called(response.request):
            task = asyncio.ensure_future(self._learn(response.request))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _learn(self, request):
        """Keep the newest form: the tokens in it grow old."""
        form = form_of(request)
        try:
            headers = await request.all_headers()
        except Exception:
            return  # the page moved on; it will ask again
        if form.get("fb_api_req_friendly_name") == LIST and form.get("doc_id"):
            self.inbox, self.ids[LIST] = json.loads(form.get("variables") or "{}"), form["doc_id"]
        self.form = {k: v for k, v in form.items() if k not in {"variables", "doc_id"}}
        self.headers = {k: v for k, v in headers.items() if k in {"accept", "content-type"} or k.startswith("x-") and k != "x-root-field-name"}
        self._seen.set()

    async def _learned(self):
        deadline = time.monotonic() + self.timeout
        while self.inbox is None:
            error = blocked(self.page.url)
            if error:
                raise error
            if time.monotonic() > deadline:
                raise InboxError("PAGE_CHANGED", "Instagram's inbox page did not ask for its conversations.", 3)
            self._seen.clear()
            try:
                await asyncio.wait_for(self._seen.wait(), 0.5)
            except TimeoutError:
                pass

    async def shown(self) -> str:
        error = blocked(self.page.url)
        if error:
            raise error
        return await self.page.evaluate(SHOWN)

    async def _ask(self, query, **values) -> dict:
        """One of the page's own queries, with the page's own form."""
        await self._learned()
        if query not in self.ids:
            self.ids |= await self.page.evaluate(QUERY_IDS, [list(SETTINGS), ANSWER_WITHIN * 1000])
            if query not in self.ids:
                raise InboxError("PAGE_CHANGED", "Instagram changed its message requests; update instagram-automation.", 3)
        if query == LIST:
            variables = self.inbox
        else:
            variables = {f"__relay_internal__pv__{k}relayprovider": v for k, v in SETTINGS[query].items()} | values
        form = self.form | {"fb_api_req_friendly_name": query, "variables": json.dumps(variables, separators=(",", ":")), "doc_id": self.ids[query]}
        status, url, body = await self.page.evaluate(FETCH, [ORIGIN + GRAPHQL, self.headers | {"x-fb-friendly-name": query}, urlencode(form), ANSWER_WITHIN * 1000])
        if status == 429:
            raise InboxError("RATE_LIMITED", "Instagram asks to slow down; try again later.", 3)
        if "checkpoint_required" in body[:2000] or "challenge_required" in body[:2000]:
            raise blocked(ORIGIN + "/challenge/")
        if status in {401, 403} or "login_required" in body[:2000]:
            raise blocked(ORIGIN + "/accounts/login/")
        if blocked(url):
            raise blocked(url)
        try:
            answer = decoded(body)
        except ValueError:
            raise InboxError("INSTAGRAM_ERROR", f"Instagram answered with status {status}.", 3) from None
        data = answer.get("data") or {}
        # An answer can hold both what was asked and a complaint about one field of it.
        if not any(data.values()) and refused(answer):
            raise refused(answer)
        return data

    async def conversations(self, limit=PAGE) -> list[dict]:
        limit, found = page_size(limit), {}
        mailbox = (await self._ask(LIST)).get("get_slide_mailbox_for_iris_subscription") or {}
        lasting = mailbox.get("id")
        pages = [mailbox]
        while pages:
            page = pages.pop(0)
            size = len(found)
            for raw in parse.threads(page):
                self._remember(raw)
                item = parse.conversation(raw, self.owner)
                if item["id"]:
                    found.setdefault(item["id"], item)
            if len(found) >= limit or len(found) == size or not lasting:
                continue
            for professional, cursor in parse.following(page):
                where = {"ig_inbox_folder": "PRIMARY", "system_folder": "INBOX"} if professional else {"folder": "INBOX", "newer_than_timestamp_ms": None}
                older = await self._ask(OLDER_PROFESSIONAL if professional else OLDER, count=15, cursor=cursor, id=lasting, **where)
                pages.append(older.get("fetch__SlideMailbox") or {})
        return sorted(found.values(), key=lambda c: c["updated_at"] or "", reverse=True)[:limit]

    def _remember(self, thread: dict):
        """What older messages need: the conversation's node and its people, without its messages."""
        self._threads[str(thread.get("thread_key"))] = {k: thread.get(k) for k in ("id", "viewer", "users")}

    async def _thread(self, conversation: str, size=PAGE) -> dict:
        data = await self._ask(THREAD, thread_fbid=conversation_id(conversation), min_uq_seq_id=None, **self._size(size))
        thread = (data.get("get_slide_thread_nullable") or {}).get("as_ig_direct_thread")
        if not thread:
            raise InboxError("CONVERSATION_NOT_FOUND", "Instagram knows no such conversation in this account.", 3)
        self._remember(thread | {"thread_key": conversation})
        return thread

    @staticmethod
    def _size(size) -> dict:
        return {"__relay_internal__pv__IGDInitialMessagePageCountrelayprovider": size}

    async def messages(self, conversation: str, limit=PAGE, before: str | None = None) -> list[dict]:
        """Newest first."""
        size, moment = page_size(limit), before_time(before)
        if before is None:
            return parse.messages(await self._thread(conversation, size), self.owner)[:size]
        last = before.partition(".")[2]
        if not last:
            raise InboxError("INVALID_ARGUMENTS", "before must be a message id.")
        if conversation_id(conversation) not in self._threads:
            await self._thread(conversation)
        thread = self._threads[conversation]
        data = await self._ask(HISTORY, id=thread["id"], older_than_message_id=last, newer_than_message_id=None, after=None, before=None, first=size,
                               last=None, **self._size(size))
        older = (data.get("fetch__SlideThread") or {}).get("as_ig_direct_thread") or {}
        found = parse.messages(thread, self.owner, older.get("slide_messages") or {"edges": []})
        return [m for m in found if m["id"] != before and parse.number(m["id"].split(".", 1)[0]) <= moment][:size]

    async def send(self, conversation: str, text: str, before_send) -> dict | None:
        """Enter the text and click Send once. Without before_send everything but the click is checked."""
        if not parse.can_reply(await self._thread(conversation)):
            raise InboxError("CANNOT_REPLY", "Instagram takes no message in this conversation.", 3)
        await self.page.goto(f"{ORIGIN}/direct/t/{conversation}/", wait_until="domcontentloaded", timeout=self.timeout * 1000)
        editor = self.page.locator(EDITOR)
        try:
            await editor.first.wait_for(state="visible", timeout=self.timeout * 1000)
        except Exception:
            raise blocked(self.page.url) or InboxError("CANNOT_REPLY", "This conversation has no message field.", 3) from None
        await one(editor, "the message field")
        self._same(conversation)
        await self._uncover(editor)
        if await self._typed(editor):
            raise InboxError("DRAFT_PRESENT", "This conversation holds an unsent draft; send or delete it on Instagram first.", 3)
        try:
            await human.enter_message(self.page, editor, text)
            await self.page.wait_for_timeout(500)
            if await self._typed(editor) != " ".join(text.split()):
                raise InboxError("TEXT_MISMATCH", "The message field does not hold the requested text.", 3)
            # The button is there only while the field holds something to send.
            button = await one(self.page.locator('[role="button"][aria-label="Send"], [role="button"][aria-label="Отправить"]'), "the Send button")
            known = {item["id"] for item in await self.messages(conversation)} if before_send else set()
            self._same(conversation)
        except BaseException:
            await self._clear(editor)
            raise
        if before_send is None:
            await self._clear(editor)
            return None
        async with self.page.expect_response(lambda r: called(r.request) == SEND, timeout=self.timeout * 1000) as answer:
            clicked = int(time.time() * 1000)
            before_send()
            await button.click()
        response = await answer.value
        if response.status >= 400:
            raise InboxError("SEND_REJECTED", f"Instagram answered the send with status {response.status}; look at the conversation.", 4)
        try:
            payload = decoded((await asyncio.wait_for(response.body(), ANSWER_WITHIN)).decode())
        except Exception:
            payload = {}
        error = refused(payload, 4)
        if error:
            raise error if error.code == "RATE_LIMITED" else InboxError("SEND_REJECTED", f"{error} Look at the conversation.", 4)
        sent = (payload.get("data") or {}).get("xig_direct_text_send_with_slide_messaging_response") or {}
        moment, name = parse.number(sent.get("timestamp_ms")), sent.get("id") or sent.get("message_id")
        if moment and name:
            return {"id": f"{moment}.{name}", "created_at": parse.iso(moment)}
        # Accepted, but in an unknown form: the conversation itself names the message.
        return await accepted_message(self, conversation, text, clicked, known)

    def _same(self, conversation):
        if urlparse(self.page.url).path.rstrip("/") != f"/direct/t/{conversation}":
            raise InboxError("CONVERSATION_NOT_FOUND", "Instagram opened another conversation.", 3)

    async def _uncover(self, editor):
        """Instagram offers notifications in a dialog over the page. Nobody is here to answer, so: not now."""
        for _ in range(2):
            try:
                await editor.click(trial=True, timeout=4000)
                return
            except Exception:
                later = self.page.get_by_role("button", name=NOT_NOW)
                if await later.count() == 1:
                    await later.click()
        raise InboxError("UI_CHANGED", "A dialog covers the message field; run login again and close it in the window.", 3)

    async def _typed(self, editor) -> str:
        return " ".join((await editor.inner_text()).split())

    async def _clear(self, editor):
        try:
            await editor.press("ControlOrMeta+A")
            await editor.press("Backspace")
        except Exception:
            pass


async def signed_in(context) -> bool:
    return any(c["name"] == "sessionid" and c["value"] for c in await context.cookies(ORIGIN))


NETWORK = Network(id="instagram", title="Instagram", login_url=ORIGIN + "/accounts/login/", signed_in=signed_in, client=Instagram, port=8799, max_text=1000)
main = partial(run, NETWORK)
