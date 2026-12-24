"""Direct messages against an invented mailbox: reading, refusals and the HTTP answers an inbox application relies on."""

import asyncio
from contextlib import asynccontextmanager
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer
from inbox_automation import InboxError, service as module
from inbox_automation.service import Service, application
from inbox_automation.state import State

from direct_page import ANN, BOB, IDS, ME, OWNER, Context, Mailbox, Page, raw_message, raw_thread, user
from instagram_automation import inbox_parse as parse
from instagram_automation.inbox import NETWORK, Instagram, blocked, main

TOKEN = "t" * 32
MAX = {"handle": "max.owner", "name": "max.owner"}


def full():
    threads = {str(1000 + n): raw_thread(str(1000 + n), [raw_message(n, 1000 + n)]) for n in range(40)}
    threads["55555"] = raw_thread("55555", [raw_message(100 + n, 5000 + n, ME if n % 2 else ANN, f"text {n}") for n in range(30)])
    return threads


@pytest.fixture
def page():
    return Page(Mailbox(full()))


async def opened(page):
    return await Instagram(Context(page), timeout=2).open()


async def code(call):
    with pytest.raises(InboxError) as failure:
        await call
    return failure.value.code


@pytest.mark.parametrize("professional", [False, True])
async def test_identity_and_paging_through_conversations(page, professional):
    page.mailbox.professional, page.mailbox.pinned = professional, ["1003"]
    client = await opened(page)
    assert (client.me, client.handle) == (OWNER, "max.owner")
    found = await client.conversations(41)
    assert len({c["id"] for c in found}) == 41 and found[0]["id"] == "55555" and found[0]["title"] == "Ann Lee"
    assert "1003" in {c["id"] for c in found}
    assert len(await client.conversations(5)) == 5
    # Cookies stay with the browser; only the headers Instagram's page adds are repeated.
    assert page.headers == {"x-csrftoken": "c", "x-ig-app-id": "1", "x-fb-friendly-name": "PolarisDirectInboxQuery", "content-type": "application/x-www-form-urlencoded"}


async def test_messages_page_back_without_gaps_or_repeats(page):
    client = await opened(page)
    seen, before = [], None
    while batch := await client.messages("55555", 11, before):
        seen, before = seen + batch, batch[-1]["id"]
    assert [m["text"] for m in seen] == [f"text {n}" for n in reversed(range(30))]
    assert seen[0]["outgoing"] and seen[0]["sender"] == {"id": ME, **MAX}
    assert not seen[1]["outgoing"] and seen[1]["sender"] == {"id": ANN, "handle": "ann.lee", "name": "Ann Lee"}
    # The list and the history name a message the same way: events depend on it.
    assert seen[0]["id"] == (await client.conversations(1))[0]["last_message"]["id"] == "5029.mid.$129"


async def test_older_messages_of_a_conversation_not_seen_before(page):
    client = await opened(page)
    assert [m["text"] for m in await client.messages("55555", 2, "5010.mid.$110")] == ["text 9", "text 8"]


@pytest.mark.parametrize("status,expected", [(401, "SIGNED_OUT"), (429, "RATE_LIMITED"), (500, "INSTAGRAM_ERROR")])
async def test_refusals_are_named(page, status, expected):
    client = await opened(page)
    page.status = status
    assert await code(client.conversations()) == expected


@pytest.mark.parametrize("number,expected", [(1357001, "SIGNED_OUT"), (1675004, "RATE_LIMITED"), (1675030, "INSTAGRAM_ERROR")])
async def test_refusals_inside_a_successful_answer(page, number, expected):
    client = await opened(page)
    page.mailbox.errors = [{"code": number, "message": "private words"}]
    with pytest.raises(InboxError) as failure:
        await client.conversations()
    assert failure.value.code == expected and "private" not in failure.value.message


@pytest.mark.parametrize("value", ["", "../inbox", "55555/", "1 or 2", None])
async def test_a_conversation_id_cannot_change_the_request(page, value):
    client = await opened(page)
    assert await code(client.messages(value)) == "INVALID_CONVERSATION"


async def test_an_unknown_conversation_and_a_changed_page(page):
    client = await opened(page)
    assert await code(client.messages("77777")) == "CONVERSATION_NOT_FOUND"
    client.ids.pop("IGDThreadDetailQuery")
    page.scripts = {k: v for k, v in IDS.items() if k != "IGDThreadDetailQuery"}
    assert await code(client.messages("55555")) == "PAGE_CHANGED"


async def test_nothing_is_entered_where_no_reply_is_possible(page):
    page.mailbox.threads["55555"]["system_folder"] = "PENDING"
    client = await opened(page)
    assert await code(client.send("55555", "x", None)) == "CANNOT_REPLY"


def test_pages_that_need_the_owner():
    for path in ("accounts/login/", "accounts/onetap/", "accounts/login/?next=%2Fdirect%2F"):
        assert blocked("https://www.instagram.com/" + path).code == "SIGNED_OUT"
    for path in ("challenge/", "challenge/v2/x", "accounts/login/two_factor", "accounts/suspended/", "auth_platform/", "consent/?flow=x"):
        assert blocked("https://www.instagram.com/" + path).code == "CHALLENGE"
    for path in ("direct/inbox/", "direct/t/55555/", "accounts/edit/"):
        assert blocked("https://www.instagram.com/" + path) is None


def one(raw, thread=None):
    return parse.messages(thread or raw_thread("1", [raw]), MAX)[0]


def test_attachments_and_cards():
    def shown(kind, typename, **content):
        parsed = one(raw_message(1, 1, text=None, content_type=kind, igd_snippet="Ann sent something", content={"__typename": typename, **content}))
        return parsed["text"], parsed["attachments"]

    assert shown("IMAGES", "SlideMessageImageContent") == ("", [{"kind": "image", "name": None}])
    assert shown("RAVEN_VIDEO", "SlideMessageRavenVideoContent") == ("", [{"kind": "video", "name": None}])
    assert shown("GIFS", "SlideMessageAnimatedMediaContent") == ("", [{"kind": "gif", "name": None}])
    assert shown("FILES", "SlideMessageFilesContent", attachments=[{"filename": "a.pdf"}]) == ("", [{"kind": "file", "name": "a.pdf"}])
    assert shown("MESSAGE_INLINE_SHARE", "SlideMessageXMAContent", xma_text_body="look", xma={"title_text": "A reel"}) == ("look", [{"kind": "shared", "name": "A reel"}])
    # A kind this version does not know still says something.
    assert shown("NEW_THING", "SlideMessageNewThing") == ("Ann sent something", [])


def test_message_variants():
    edited = one(raw_message(1, 1700000000123, slide_edit_history=[{"body": "old"}], igd_is_forwarded=True))
    assert edited["id"] == "1700000000123.mid.$1" and edited["created_at"] == "2023-11-14T22:13:20.123Z"
    assert edited["edited"] and edited["attachments"] == [{"kind": "forwarded", "name": None}] and edited["text"] == "hi"
    left = one(raw_message(1, 1, BOB, sender={"name": "Bob", "user_dict": {"username": "bob"}}))
    assert left["sender"] == {"id": BOB, "handle": "bob", "name": "Bob"}
    notice = {"__typename": "SlideMessageAdminText", "text_fragments": [{"plaintext": "Ann named "}, {"plaintext": "the group"}]}
    assert one(raw_message(1, 1, text=None, content_type="ADMIN", content=notice))["text"] == "Ann named the group"
    liked = raw_message(2, 2, text=None, content=notice | {"is_reaction_action_log": True})
    assert one(None, raw_thread("1", [raw_message(1, 1), liked]))["text"] == "hi"


def test_unread_follows_the_read_mark_and_the_last_answer():
    three = [raw_message(n, 10 * n) for n in (1, 2, 3)]
    assert parse.unread(raw_thread("1", three, seen=30), ME) == 0
    assert parse.unread(raw_thread("1", three, seen=10), ME) == 2
    assert parse.unread(raw_thread("1", three, seen=30, marked_as_unread=True), ME) == 1
    assert parse.unread(raw_thread("1", three, slide_read_receipts=[]), ME) == 1
    assert parse.unread(raw_thread("1", three + [raw_message(4, 40, ME)], seen=10), ME) == 0


def test_conversation_variants():
    def shown(**extra):
        return parse.conversation(raw_thread("1", [raw_message(1, 1)], **extra), MAX)

    group = shown(is_group=True, users=[user(ANN), user(BOB)])
    assert group["group"] and group["title"] == "Ann Lee, bob" and group["can_reply"] and len(group["participants"]) == 2
    assert shown(thread_title="Trip")["title"] == "Trip"
    assert shown(users=[])["participants"] == [{"id": ME, **MAX}]
    assert shown(system_folder="PENDING")["folder"] == "requests"
    for closed in ({"system_folder": "PENDING"}, {"input_mode": 1}, {"reachability_status": "UNREACHABLE_USER"}, {"users": [user(ANN, friendship_status={"blocking": True})]}):
        assert not shown(**closed)["can_reply"]
    assert parse.conversation(raw_thread("1", []), MAX)["last_message"] is None
    # The list names neither the kind nor the words of such a line, only its snippet: "Ann liked a message" must not look like a message.
    liked = raw_message(2, 2, text=None, content_type="NOT_SET", igd_snippet="Ann liked a message", content={"__typename": "SlideMessageAdminText"})
    assert parse.conversation(raw_thread("1", [raw_message(1, 1), liked]), MAX)["last_message"]["text"] == "hi"
    assert parse.conversation(raw_thread("1", [liked]), MAX)["last_message"] is None


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "LOOK_EVERY", 0.01)
    page = Page(Mailbox({"55555": raw_thread("55555", [raw_message(1, 1000)])}))

    @asynccontextmanager
    async def session(profile, headless=True):
        yield Context(page)

    service = Service(NETWORK, State(tmp_path / "state"), session)
    async with TestClient(TestServer(application(service, TOKEN)), headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        client.page = page
        yield client


async def ready(api):
    async with asyncio.timeout(5):
        while True:
            accounts = (await (await api.get("/accounts")).json())["accounts"]
            if accounts and accounts[0]["status"] not in {"signing_in", "starting"}:
                return accounts[0]
            await asyncio.sleep(0.01)


async def test_the_service_signs_in_reads_and_reports_new_messages(api):
    assert (await (await api.post("/accounts")).json())["account"] == "instagram-1"
    assert await ready(api) == {"account": "instagram-1", "name": "max.owner", "handle": "max.owner", "status": "ready", "error": None}
    path = "/accounts/instagram-1/conversations"
    assert (await (await api.get(path)).json())["conversations"][0]["id"] == "55555"
    assert len((await (await api.get(path + "/55555/messages?limit=5")).json())["messages"]) == 1
    cursor = (await (await api.get("/events")).json())["cursor"]
    await asyncio.sleep(0.1)
    api.page.mailbox.threads["55555"] = raw_thread("55555", [raw_message(1, 1000), raw_message(2, 2000, text="one"), raw_message(3, 3000, text="two")])
    api.page.title, found = "changed", []
    async with asyncio.timeout(5):
        while len(found) < 2:
            news = await (await api.get("/events", params={"after": cursor, "wait": 5})).json()
            found, cursor = found + news["events"], news["cursor"]
    assert [e["message"]["text"] for e in found] == ["one", "two"]
    api.page.url = "https://www.instagram.com/accounts/login/"
    async with asyncio.timeout(5):
        while (await ready(api))["status"] == "ready":
            await asyncio.sleep(0.01)
    assert (await ready(api))["status"] == "signed_out"


def test_the_command_and_its_settings(capsys, tmp_path, monkeypatch):
    assert main(["--state-dir", str(tmp_path / "state"), "accounts"]) == 0
    assert json.loads(capsys.readouterr().out) == {"platform": "instagram", "schema": 1, "status": "ok", "error": None, "accounts": []}
    assert main(["--version"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == NETWORK.version != "0"
    monkeypatch.setenv("INSTAGRAM_AUTOMATION_STATE_DIR", str(tmp_path))
    assert (NETWORK.state_root(), NETWORK.setting("TOKEN"), NETWORK.max_text) == (tmp_path, "INSTAGRAM_AUTOMATION_TOKEN", 1000)
