"""What Instagram's addresses say about the session: the same for messages and posts."""

import re
from urllib.parse import urlparse

from inbox_automation import InboxError

ORIGIN = "https://www.instagram.com"
SIGNED_OUT = re.compile(r"^/accounts/(login/?$|logout|onetap|emailsignup|signup)")
CHALLENGE = re.compile(r"^/(challenge|checkpoint|auth_platform|consent)(/|$)|^/accounts/(login/two_|suspended|disabled)")
NOT_NOW = re.compile(r"^\s*(Not now|Не сейчас|Не зараз)\s*$", re.I)


def blocked(url: str) -> InboxError | None:
    path = urlparse(url).path or "/"
    if CHALLENGE.search(path):
        return InboxError("CHALLENGE", "Instagram asks for a verification; run login again and pass it in the window.")
    if SIGNED_OUT.search(path):
        return InboxError("SIGNED_OUT", "Instagram ended this session; run login again.")
    return None
