# Changelog

All notable changes to this project are documented here. The format follows Keep a Changelog, and versions follow Semantic Versioning.

## [Unreleased]

## [0.4.0] - 2026-12-25

### Added

- Posts in `instagram-automation`: a photo, a carousel of 2 to 10 photos or a video, with a caption and Instagram's AI label, from the command line (`publish`, also with `--dry-run`) and through the local service (`GET /publishing`, `POST` and `GET /accounts/{account}/posts`). One click for each request ID; a request whose outcome is unknown is never sent again. A photo that Instagram would cut is refused, and nothing is shared to Facebook. At most 5 posts a day unless `INSTAGRAM_AUTOMATION_DAILY_POSTS` says otherwise.

### Fixed

- `igpub` did not find the control for a new post in Instagram's present menu, where it is called "Post", and stopped before the editor opened.
- `igpub` left on the switch that shares photos and carousels to Facebook as well, which Instagram turns on by itself. The editor no longer offers it.
- `igpub` published photos cut to a square. They keep their own shape now, and a photo that Instagram would still cut stops before Share.
- `igpub` could stop between two steps of the editor, when it looked for the Next button while the step was changing.

### Changed

- The shared core is inbox-automation 0.4.0.

## [0.3.3] - 2026-12-25

### Fixed

- One conversation that cannot be read no longer drops the events of all those after it. The service opens the mailbox again and repeats the read; if it fails again, only the newest message of that conversation is reported.
- Deleting one of the newest conversations no longer reports an old one as new.
- On a busy account, up to 100 conversations with news at one look are reported. Before, it was 20, and the rest went by without an event.
- When a message left and the journal could not be written after that (a full disk), `send` ends with exit code 4 (`SUBMISSION_UNCERTAIN`). Before, it was 3, which means that nothing was sent.

### Changed

- The shared core is inbox-automation 0.3.4. The README says that Linux also needs `xvfb`.

## [0.3.2] - 2026-12-24

### Fixed

- A reaction no longer looks like a message in the list of conversations. When somebody liked a message, the list showed Instagram's line about it, such as "Ann liked a message", as their last message, and an inbox application was told of a new message. The last real message is shown now.

### Changed

- The README says what was checked on a real inbox: listing the conversations and reading them page by page.

## [0.3.1] - 2026-12-24

### Fixed

- When Instagram accepts a direct message but does not name it in its answer, the id now comes from the conversation itself. Before, it was made up from the clock, so the same message could appear twice in an inbox application. If the conversation does not show the message either, the command ends with exit code 4.
- An answer from Instagram that stops halfway no longer holds the account: after 20 seconds it is given up. After a send the command then ends with exit code 4, unless the conversation shows the message.
- Ctrl+C during `send`: once the message may have left, the exit code is 4. Before, it was 3, which means that nothing was sent.
- The README says when a repeated `--request-id` is tried again, and its commands work as written after `uv sync`.

## [0.3.0] - 2026-12-24

### Added

- Direct messages. The new command `instagram-automation` signs in, lists conversations, reads and sends messages, and serves them to an inbox application over a local HTTP API with new-message events. It is built on [inbox-automation](https://github.com/suenot/inbox-automation), the core shared with linkedin-automation and x-automation, so the API is the same. Reading does not mark a conversation as read. Not yet checked with real conversations or a real send; see Limits in the README.
- `human.enter_message`: types a chat message key by key, with Shift+Enter between lines. Instagram's field doubles a text that arrives in one piece.
- `human` module for input that leaves the trace a person leaves: an eased approach to a control, a pause before pressing, typing with a varying interval, insertion for what a keyboard cannot produce, and a real clipboard paste. The paste is the default for text a person would not retype from memory (long, multi-line or outside ASCII), because nobody composes a caption in an upload form; short single-line ASCII is typed. `allow_clipboard=False` turns the paste off. The clipboard is global, so it is re-read immediately before the paste key and the paste is abandoned if it is no longer ours. Kept in step with the copies in the other publishers, which are standalone repositories sharing no package. The measurements behind it are in `docs-site/@docs/guides/what-a-page-sees-when-we-type.md`.
- Test that fails the build if any module in the package dispatches a browser event or puts text in without keystrokes through `execCommand`, `fill`, `insert_text` or `press_sequentially`.

### Fixed

- Type the caption at a pace a hand produces, in both editors. The Lexical path used `press_sequentially(delay=5)`, a metronome, and the plain path used `fill`, which hands the field its whole value with no keystroke behind it.

## [0.2.1] - 2026-10-08

### Fixed

- Wait for video sharing under the command deadline instead of closing after two minutes.
- Recover the new Reel URL from this Share's successful configure response only when one media object contains the exact author, caption, video type and shortcode. Keep private diagnostics limited to endpoint path, status and public result URLs.
- Verify a redirect to the new Reels viewer through the same shortcode's single-post view, rejecting changed shortcodes and unrelated recommendations.
- Read the observed nested author link beside the original caption without borrowing text from comments.

## [0.2.0] - 2026-10-07

### Added

- Site-scoped Firefox session import into an unused persistent Camoufox profile, with read-only in-memory cookies, exact account verification and cleanup after failed import.
- `accept-ui` for real pre-submit verification without a request journal entry or Share.
- Mandatory Public account checks before preparation and final submission.

### Fixed

- Recognize the live own-profile sidebar and Edit profile controls while excluding feed avatars.
- Wait for asynchronous editor steps, support the actual file chooser and acknowledge only the observed Reels information dialog.
- Reject a clipped or zoomed video even when its visible box retains 9:16.
- Verify exact cover bytes in the primary CSS preview and observed video/cover overlay slot; matching thumbnails and ambiguous equal-size media cannot prove cover selection.
- Preserve Lexical captions with native key events, exact paragraph reading and safe dismissal of hashtag suggestions.
- Verify the observed primary post author and adjacent caption structure, preserving line breaks, and reject redirects away from the exact post URL.

## [0.1.1] - 2026-10-06

### Fixed

- Pin metadata-automation `0.2.0` to accept complete schema `2.0.0` envelopes with ten platforms, including Pinterest, while preserving `1.0.0` support and exact Instagram captions.

## [0.1.0] - 2026-10-06

### Added

- Reusable `igpub` CLI for ordered Reel, photo, and carousel uploads, visible login, accounts list, status, and explicit manual reconciliation.
- Exact @caribbeanawesome / Caribbean Awesome binding, private persistent Camoufox profiles, stable fingerprints, and immediate profile locks.
- Durable SQLite request journal with media snapshots, strict metadata envelope validation, cached results, crash recovery, and one Share invocation.
- Bounded HTTPS downloads with public-IP validation, private diagnostics, and loopback debug form using the same publication handler.
- Pinned dependencies, uv.lock, caller examples, JSON/exit contract, and focused local verification. Live Camoufox UI and OS runtime gates remain pending.
- Explicit full-frame 9:16 Reel crop verification, optional cover snapshots and verified AI label state, included in request fingerprints.

### Fixed

- Preserve published/uncertain results when private upload cleanup fails after Share.
- Require the current Share result's personal post URL; concurrent profile posts with identical captions cannot establish publication identity.
- Bound DNS, all connection/TLS attempts, redirects and downloads to one total HTTPS deadline.
- Verify the author-owned caption field with exact whitespace and reject wrong post types, image counts, and carousel order during confirmation/reconciliation.
