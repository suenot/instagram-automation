"""Instagram's message answers as plain dictionaries. No network and no browser here."""

from datetime import datetime, timezone

# Checked in this order: a message type name holds one of these words.
KINDS = (("GIF", "gif"), ("ANIMATED", "gif"), ("STICKER", "image"), ("IMAGE", "image"), ("VIDEO", "video"), ("AUDIO", "audio"), ("FILES", "file"),
         ("LINK", "shared"), ("SHARE", "shared"), ("XMA", "shared"), ("MULTIMEDIA", "other"), ("RAVEN", "other"))
CONNECTIONS = {"threads_by_folder": False, "threads_by_system_folder_and_ig_inbox_folder": True}


def number(value) -> int:
    """Instagram writes times as strings in some answers and as numbers in others."""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def iso(milliseconds: int) -> str | None:
    if milliseconds <= 0:
        return None
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def nodes(connection) -> list[dict]:
    return [e["node"] for e in (connection or {}).get("edges") or [] if (e or {}).get("node")]


def threads(mailbox: dict) -> list[dict]:
    """Every conversation of a mailbox answer: the pinned ones come beside the list, not in it."""
    found = list(mailbox.get("pinned_threads_v2") or [])
    for name in CONNECTIONS:
        found += nodes(mailbox.get(name))
    return [t["as_ig_direct_thread"] for t in found if (t or {}).get("as_ig_direct_thread")]


def following(mailbox: dict) -> list[tuple[bool, str]]:
    """Where the lists go on: (list of a professional account, cursor)."""
    pages = [(professional, (mailbox.get(name) or {}).get("page_info") or {}) for name, professional in CONNECTIONS.items()]
    return [(professional, page["end_cursor"]) for professional, page in pages if page.get("has_next_page") and page.get("end_cursor")]


def viewer_id(thread: dict) -> str:
    """Messages know their sender by the messaging id, which is not the account's public id."""
    return str((thread.get("viewer") or {}).get("interop_messaging_user_fbid") or "")


def person(user: dict) -> dict:
    handle = user.get("username") or ""
    return {"id": str(user.get("interop_messaging_user_fbid") or user.get("id") or ""), "handle": handle, "name": user.get("full_name") or handle or "Instagram"}


def named(value, *keys) -> str | None:
    """The first text under one of these keys, at any depth: every kind of shared card nests its title differently."""
    queue = [value]
    while queue:
        item = queue.pop(0)
        if isinstance(item, dict):
            for key in keys:
                if isinstance(item.get(key), str) and item[key]:
                    return item[key]
            queue.extend(item.values())
        elif isinstance(item, list):
            queue.extend(item)
    return None


def admin(raw: dict) -> bool:
    return (raw.get("content") or {}).get("__typename") == "SlideMessageAdminText" or "ADMIN" in (raw.get("content_type") or "")


def attachments(raw: dict) -> list[dict]:
    content, found = raw.get("content") or {}, []
    if raw.get("igd_is_forwarded"):
        found.append({"kind": "forwarded", "name": None})
    if admin(raw):
        return found
    for name in (content.get("__typename") or "", raw.get("content_type") or ""):
        kind = next((kind for word, kind in KINDS if word in name.upper()), None)
        if kind:
            title = named(content, "filename") if kind == "file" else named(content, "title_text", "header_title_text") if kind == "shared" else None
            found.append({"kind": kind, "name": title})
            break
    return found


def text_of(raw: dict, attached: bool) -> str:
    content = raw.get("content") or {}
    written = raw.get("text_body") or content.get("text_body") or content.get("xma_text_body")
    if not written and content.get("text_fragments"):
        written = "".join(f.get("plaintext") or "" for f in content["text_fragments"] if f)
    # The snippet is Instagram's own line for the list, such as "Ann sent a photo": only for what has no other form here.
    return written or ("" if attached else raw.get("igd_snippet") or "")


def message(raw: dict, me: str, people: dict) -> dict:
    sent, sender, attached = number(raw.get("timestamp_ms")), str(raw.get("sender_fbid") or ""), attachments(raw)
    who = people.get(sender)
    if not who:  # someone who has left the group
        known = raw.get("sender") or {}
        user = known.get("user_dict") or {}
        who = {"id": sender, "handle": user.get("username") or "", "name": user.get("full_name") or known.get("name") or user.get("username") or "Instagram"}
    return {"id": f"{sent}.{raw.get('id') or raw.get('message_id') or ''}", "sender": who, "outgoing": bool(me) and sender == me,
            "text": text_of(raw, bool(attached)), "subject": None, "created_at": iso(sent), "edited": bool(raw.get("slide_edit_history")),
            "deleted": False, "attachments": attached}


def people(thread: dict, owner: dict) -> dict:
    """Everyone in the conversation by messaging id, the signed-in account included."""
    me = viewer_id(thread)
    return {p["id"]: p for p in map(person, filter(None, thread.get("users") or []))} | {me: {"id": me, **owner}}


def messages(thread: dict, owner: dict, connection=None) -> list[dict]:
    """Newest first."""
    me, everyone = viewer_id(thread), people(thread, owner)
    found = [message(raw, me, everyone) for raw in nodes(connection or thread.get("slide_messages")) if not (raw.get("content") or {}).get("is_reaction_action_log")]
    return sorted(found, key=lambda m: number(m["id"].split(".", 1)[0]), reverse=True)


def can_reply(thread: dict) -> bool:
    if thread.get("system_folder") in {"PENDING", "SPAM"} or thread.get("input_mode") not in {None, 0}:
        return False
    if (thread.get("reachability_status") or "").startswith("UNREACHABLE"):
        return False
    friendships = [] if thread.get("is_group") else [(u or {}).get("friendship_status") or {} for u in thread.get("users") or []]
    return not any(f.get("is_restricted") or f.get("blocking") for f in friendships)


def unread(thread: dict, me: str) -> int:
    recent = nodes(thread.get("slide_messages"))
    seen = [number(r.get("watermark_timestamp_ms")) for r in thread.get("slide_read_receipts") or [] if r and str(r.get("participant_fbid")) == me]
    # Whoever answered has read what came before, also when the answer was sent from here, where reading leaves no mark.
    seen += [number(m.get("timestamp_ms")) for m in recent if str(m.get("sender_fbid")) == me]
    if not thread.get("marked_as_unread") and max(seen, default=0) >= number(thread.get("last_activity_timestamp_ms")):
        return 0
    new = [m for m in recent if str(m.get("sender_fbid")) != me and not admin(m) and number(m.get("timestamp_ms")) > max(seen, default=0)]
    return max(1, len(new)) if seen else 1


def conversation(thread: dict, owner: dict) -> dict:
    me = viewer_id(thread)
    others = [p for p in map(person, filter(None, thread.get("users") or [])) if p["id"] != me]
    others = others or [{"id": me, **owner}]  # a chat with oneself
    # In the list Instagram does not say which admin line is a reaction, so none of them stands for the last message.
    written = [{"node": raw} for raw in nodes(thread.get("slide_messages")) if not admin(raw)]
    return {"id": str(thread.get("thread_key") or ""), "title": thread.get("thread_title") or ", ".join(p["name"] for p in others), "group": bool(thread.get("is_group")),
            "participants": others, "unread": unread(thread, me), "can_reply": can_reply(thread),
            "folder": {"PENDING": "requests", "SPAM": "spam"}.get(thread.get("system_folder"), "inbox"),
            "updated_at": iso(number(thread.get("last_activity_timestamp_ms"))), "last_message": next(iter(messages(thread, owner, {"edges": written})), None)}
