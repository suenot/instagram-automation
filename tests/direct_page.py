"""An invented Instagram mailbox: its answers in the shape the real page receives, a fake page and a real HTML page that ask for them."""

import json
import time
from urllib.parse import parse_qsl, urlencode

URL = "https://www.instagram.com/api/graphql"
UNNAMED = "accepted without a name"  # Instagram takes this text and does not name the message
OWNER, ME, ANN, BOB = "17840000000000001", "100", "200", "300"
LIST, SEND, READ = "PolarisDirectInboxQuery", "IGDirectTextSendMutation", "useIGDMarkThreadAsReadMutation"
IDS = {name: str(9000 + n) for n, name in enumerate((
    LIST, "IGDThreadListOffMsysPaginationQuery", "IGDThreadListProfessionalOffMsysPaginationQuery", "IGDThreadDetailQuery",
    "IGDMessageListOffMsysQuery", "IGDThreadListHeaderAccountSwitcherOffMsysQuery"))}
SCRIPT = "\n".join(f'__d("{name}_instagramRelayOperation",[],(function(t,n,r,o,a,i){{a.exports="{number}"}}),null);' for name, number in IDS.items())
USERS = {ANN: ("ann.lee", "Ann Lee"), BOB: ("bob", "")}
MOST = "__relay_internal__pv__IGDInitialMessagePageCountrelayprovider"


def user(member, **extra):
    handle, name = USERS[member]
    return {"id": "9" + member, "interop_messaging_user_fbid": member, "username": handle, "full_name": name, "friendship_status": {}, **extra}


def raw_message(number, at, by=ANN, text="hi", **extra):
    return {"id": f"mid.${number}", "message_id": f"mid.${number}", "timestamp_ms": str(at), "sender_fbid": by, "content_type": "TEXT", "text_body": text,
            "igd_snippet": text, "content": {"__typename": "SlideMessageText", "text_body": text}, **extra}


def raw_thread(key, messages, seen=0, **extra):
    """Newest message first, as Instagram sends them."""
    newest = sorted(messages, key=lambda m: -int(m["timestamp_ms"]))
    return {"id": f"node-{key}", "thread_key": key, "thread_title": None, "is_group": False, "system_folder": "INBOX", "input_mode": 0, "marked_as_unread": False,
            "last_activity_timestamp_ms": newest[0]["timestamp_ms"] if newest else "0", "viewer": {"interop_messaging_user_fbid": ME}, "users": [user(ANN)],
            "slide_read_receipts": [{"participant_fbid": ME, "watermark_timestamp_ms": str(seen)}],
            "slide_messages": {"edges": [{"node": m} for m in newest], "page_info": {}}, **extra}


class Mailbox:
    """Answers like Instagram: 15 conversations a page, five messages in each, history before a message."""

    def __init__(self, threads, professional=False):
        self.threads, self.professional, self.pinned, self.errors = threads, professional, [], None
        self.asked, self.sent = [], []
        self.lost = False  # an unnamed message does not show up in the conversation

    def answer(self, body: str) -> dict:
        form = dict(parse_qsl(body, keep_blank_values=True))
        name, values = form["fb_api_req_friendly_name"], json.loads(form["variables"])
        self.asked.append((name, values, form))
        if self.errors:
            return {"data": {"x": None}, "errors": self.errors}
        if name == SEND:
            self.sent.append(values)
            if values["text"] == UNNAMED:
                if not self.lost:
                    self.threads["55555"]["slide_messages"]["edges"].insert(0, {"node": raw_message(8, int(time.time() * 1000), ME, UNNAMED)})
                return {"data": {"xig_direct_text_send_with_slide_messaging_response": {}}}
            return {"data": {"xig_direct_text_send_with_slide_messaging_response": {"message_id": "mid.$sent", "timestamp_ms": "9000", "id": "mid.$sent"}}}
        if name == READ:
            return {"data": {}}
        assert form["doc_id"] == IDS[name] and form["fb_dtsg"] == "token"
        return {"data": getattr(self, name)(values), "extensions": {"is_final": True}}

    def _page(self, start):
        found = sorted(self.threads.values(), key=lambda t: -int(t["last_activity_timestamp_ms"]))
        rest = [t for t in found if t["thread_key"] not in self.pinned]
        edges = [{"node": {"as_ig_direct_thread": self._short(t)}} for t in rest[start:start + 15]]
        name = "threads_by_system_folder_and_ig_inbox_folder" if self.professional else "threads_by_folder"
        return {name: {"edges": edges, "page_info": {"has_next_page": len(rest) > start + 15, "end_cursor": str(start + 15)}}}

    @staticmethod
    def _short(thread, size=5):
        return thread | {"slide_messages": {"edges": thread["slide_messages"]["edges"][:size]}}

    def PolarisDirectInboxQuery(self, values):
        assert values == {"device_id_for_iris_subscription": "d"}
        pinned = [{"as_ig_direct_thread": self._short(self.threads[k])} for k in self.pinned]
        return {"get_slide_mailbox_for_iris_subscription": {"id": "mailbox", "pinned_threads_v2": pinned, **self._page(0)}}

    def IGDThreadListOffMsysPaginationQuery(self, values):
        assert values["id"] == "mailbox" and values["folder"] == "INBOX" and not self.professional
        return {"fetch__SlideMailbox": self._page(int(values["cursor"]))}

    def IGDThreadListProfessionalOffMsysPaginationQuery(self, values):
        assert (values["ig_inbox_folder"], values["system_folder"]) == ("PRIMARY", "INBOX") and self.professional
        return {"fetch__SlideMailbox": self._page(int(values["cursor"]))}

    def IGDThreadDetailQuery(self, values):
        thread = self.threads.get(values["thread_fbid"])
        return {"get_slide_thread_nullable": thread and {"as_ig_direct_thread": self._short(thread, values[MOST])}}

    def IGDMessageListOffMsysQuery(self, values):
        thread = next(t for t in self.threads.values() if t["id"] == values["id"])
        edges = thread["slide_messages"]["edges"]
        last = next(n for n, e in enumerate(edges) if e["node"]["message_id"] == values["older_than_message_id"])
        return {"fetch__SlideThread": {"as_ig_direct_thread": {"slide_messages": {"edges": edges[last + 1:last + 1 + values[MOST]]}}}}

    def IGDThreadListHeaderAccountSwitcherOffMsysQuery(self, _):
        return {"viewer": {"xdt_user": {"id": OWNER, "username": "max.owner"}}}


FORM = {"av": OWNER, "__a": "1", "fb_dtsg": "token", "fb_api_caller_class": "RelayModern", "fb_api_req_friendly_name": LIST,
        "variables": '{"device_id_for_iris_subscription":"d"}', "doc_id": IDS[LIST]}


class Request:
    method, url = "POST", URL
    post_data = urlencode(FORM)

    async def all_headers(self):
        return {"x-csrftoken": "c", "x-ig-app-id": "1", "x-fb-friendly-name": LIST, "x-root-field-name": "r", "content-type": "application/x-www-form-urlencoded", "cookie": "secret"}


class Response:
    status, url, request = 200, URL, Request()


class Page:
    def __init__(self, mailbox, url="https://www.instagram.com/direct/inbox/"):
        self.mailbox, self.url, self.title, self.status, self.scripts, self.headers = mailbox, url, "t", 200, IDS, None

    async def route(self, *_):
        pass

    def on(self, _, listener):
        self.listener = listener

    async def goto(self, *_, **__):
        self.listener(Response())

    async def evaluate(self, script, argument=None):
        if argument is None:
            return self.title
        if isinstance(argument[0], str) and argument[0].startswith("https://"):
            url, self.headers, body, _ = argument
            return [self.status, url, "for (;;);" + json.dumps(self.mailbox.answer(body)) if self.status == 200 else ""]
        return {n: self.scripts[n] for n in argument[0] if n in self.scripts}


class Context:
    def __init__(self, page):
        self.pages = [page]

    async def cookies(self, _):
        return [{"name": "sessionid", "value": "x"}]


# The page itself asks for the inbox, marks an opened conversation as read, offers notifications and sends what is in its field.
# Like the real field, this one doubles a text that arrives in one piece.
HTML = """<!doctype html><title>Direct</title><script src="/static/direct.js"></script>
<main role="main"><p>Ann Lee</p><p>5m</p></main>
<div id="editor" contenteditable="true" role="textbox" data-lexical-editor="true" style="white-space:pre-wrap;min-height:40px"><p><br></p></div><span id="place"></span>
<script>
const FORM = __FORM__, field = document.querySelector('#editor'), place = document.querySelector('#place');
const ask = (name, variables, doc) => fetch('/api/graphql', {method: 'POST', body: new URLSearchParams({...FORM, fb_api_req_friendly_name: name,
  variables: JSON.stringify(variables), doc_id: doc}), headers: {'x-fb-friendly-name': name, 'x-csrftoken': 'c'}});
const key = location.pathname.match(/^\\/direct\\/t\\/(\\d+)/);
ask('PolarisDirectInboxQuery', {device_id_for_iris_subscription: 'd'}, FORM.doc_id);
if (key) ask('useIGDMarkThreadAsReadMutation', {thread: key[1]}, '1').then(r => r.json()).then(() => document.body.dataset.marked = 'yes');
if (key && key[1] === '33333') field.textContent = 'unsent';
if (key && key[1] === '44444') field.remove();
if (key && !sessionStorage.asked) {
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog'); dialog.style = 'position:fixed;inset:0;background:#fff';
  dialog.innerHTML = '<h2>Turn on Notifications</h2><button>Turn On</button><button>Not Now</button>';
  dialog.lastChild.onclick = () => { sessionStorage.asked = 1; dialog.remove(); };
  document.body.append(dialog);
}
const send = () => ask('IGDirectTextSendMutation', {text: field.innerText}, '2').then(() => field.textContent = '');
field.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } });
field.addEventListener('input', e => {
  if ([...(e.data || '')].length > 1) field.append(e.data);
  place.innerHTML = field.innerText.trim() ? '<div role="button" aria-label="Send" tabindex="0">Send</div>' : '';
  if (place.firstChild) place.firstChild.onclick = send;
});
</script>""".replace("__FORM__", json.dumps(FORM))
