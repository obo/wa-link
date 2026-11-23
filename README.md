# wa-link: WhatsApp group ⇄ local Claude Code

`wa-link` signs in to WhatsApp as a **linked device**, the same way WhatsApp Web does. It watches the
groups you allow. When someone in one of them talks to Claude, the message goes to the local
`claude` CLI and Claude's answer is posted back to the group as a reply.

* WhatsApp side: [neonize](https://github.com/krypton-byte/neonize), a Python binding of the Go library
  *whatsmeow*. It needs no browser and no Node. Its native library lives inside `venv/`.
* Claude side: `claude -p --output-format json`, with one persistent session per group
  (`--resume`). Claude remembers earlier messages from the same group.
* All dependencies are in `./venv` and listed in `requirements.txt`.

## Install (already done here)

```sh
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

## 1. Choose the WhatsApp account the bridge uses

The bridge is a linked device of a normal WhatsApp account, so it acts as that account.

* **Recommended: a separate number for the bot** (a spare SIM, or a WhatsApp Business account on a
  second number). Claude then shows up in the group as its own participant.
* **Your own account.** This also works. Claude's answers will appear as messages from you, starting with 🤖.
  Start your request with `claude ...`. Your phone stays fully usable.

## 2. Pair (one time)

```sh
./wa-link --list-groups
```

A QR code appears in the terminal. It is also saved to `state/pairing-qr.png`. On the phone of the
bot account, open **WhatsApp → Settings → Linked devices → Link a device** and scan it.
If you can't scan a QR code, use `./wa-link --list-groups --pair-phone 420123456789` and enter the 8-character code
under **Link a device → Link with phone number instead**.

The login is saved in `state/whatsapp.sqlite3`. Keep this file private: anyone who has it can
use the WhatsApp account.

## 3. Invite the connector to the group

The connector is the bot account's phone number, so you invite it like any other person:

1. Save the bot's number as a contact on your phone. Name it "Claude", for example.
2. In the group, open **Group info → Add participants** and pick that contact. You can also use
   **Invite via link** and open the link on the bot's phone.
   (If the bridge uses your own account, skip this step. You are already in the group.)
3. Find the group's JID:
   ```sh
   ./wa-link --list-groups
   #   120363401234567890@g.us   My Team
   ```

## 4. Run

```sh
./wa-link --group 120363401234567890@g.us
```

To keep it running after logout, use `nohup ./wa-link --group … > wa-link.log 2>&1 &`, `tmux`, or a
systemd user unit.

Or put your settings into `wa-link.env` (copy `wa-link.env.example`; not versioned) and use
`./restart.sh [DELAY_S]`: it stops a running bridge and starts a new one in the background, logging to
`state/wa-link.log`. Claude can restart its own bridge with `setsid nohup ./restart.sh 45 >/dev/null 2>&1 &`
(the delay lets the current answer be posted first).

### Talking to Claude in the group

A message reaches Claude when it:

* starts with `claude` or `@claude` (e.g. `Claude, summarise the discussion above`). You can
  change the pattern with `--trigger REGEX`.
* @mentions the bot's account, or
* replies (swipe → reply) to one of Claude's 🤖 answers.

Use `--all` to make Claude answer every message.
Other group messages are not answered. The last 30 of them (`--context-messages`) are sent along
with the next request, so Claude knows what the group was discussing.

Files sent to a served group (audio and voice notes, images, videos, documents; not stickers, locations or contacts) from an allowed
sender are stored in `received-media/` inside that group's working directory (`~/sessions/received-media/` or
`~/personal-sessions/received-media/`), as `<time>-<sender>-<name>.<ext>` with a `.json` sidecar (description, MIME type, caption,
sender, message id). The bridge answers `Media <description> received. What should be done with it?`, e.g. `Media audio (voice note,
0:23, audio/ogg) received. What should be done with it?`; the path is added to the group context, so the next question to Claude
("transcribe it") knows the file. If the caption addresses Claude (trigger word or reply), the file is passed to Claude together with
its path instead of the generic question.

To delete one of the bot's messages for everyone, reply to it (swipe → reply) with just `unsend`. This works in every
served group; only allowed senders can do it.

Commands, typed after the trigger: `claude /reset` starts a new Claude session for the group,
and `claude /status` shows the session id and working directory.

To post into an allowed group from this machine (a script, cron job, or another Claude Code
session), use `./wa-link --send <GROUP_JID> "text"`, or `./wa-link --send-file <GROUP_JID> FILE [CAPTION]` for an image (sent as a photo), audio such as mp3 (playable audio message; `--voice` = voice note), video, or any other file (sent as a document). The message is queued in `state/outbox/` and the
running bridge posts it within a few seconds.

While Claude is working, the group sees "typing…". Long answers are split into several messages.
Answers are sent as a quote block (🤖 on the first line, then `> ` before every line, empty lines
filled with an invisible U+2800 so the quote bar continues); `--no-quote-style` gives the plain
`🤖 text` view. This applies to all messages, including `/status` and `/reset` replies.

## Google Docs link (optional): comments of the master account as requests

With three extra options the bridge also takes requests from **comments in Google Docs** that are shared with the agent's Google
service account. Nothing is polled unless all three are given *and* the master's Google ID has been verified (see below):

| Option | Meaning |
|---|---|
| `--google-api-username EMAIL` | the agent's service-account e-mail (checked against the key file) |
| `--google-api-key FILE` | the service account's JSON key |
| `--master-google-account EMAIL` | the **only** Google account whose comments are obeyed |
| `--google-api-poll-frequency S` | polling interval, default 180 s (minimum 30) |
| `--google-group JID` | group whose Claude session serves the requests and that gets the summary (default: the first `--group`) |

Do not put your accounts into the versioned `restart.sh`: copy `restart-with-personal-google-api.sh.sample` to
`restart-with-personal-google-api.sh` (not versioned), fill in your accounts and use it instead of `restart.sh`; `watcher.sh` uses it
automatically when it exists. Needed Google setup: a service account with the *Drive*, *Docs* and *Drive Activity* APIs enabled
in its project; document owners share their documents with the service account's e-mail address.

**Why authentication by ID.** The Drive API shows the author of a comment only by a display name, which anybody who may comment can set to
anything, and gives no e-mail or ID. Anyone able to comment could otherwise talk to the agent (prompt injection). The *Drive Activity API*,
however, names the acting user by a Google-asserted ID (`people/<number>`). The bridge learns the master's ID once and afterwards obeys a
comment only if Drive Activity reports exactly that ID as the actor at the moment the comment was created.

**One-time enrolment (verifying the master's ID).**

1. The master creates a Google Doc **himself** (so that he is its only owner) and shares it **only** with the agent's service account,
   with *edit* rights (the agent needs them to read the sharing list). No link sharing, no other people, no domain sharing.
2. Run `./restart-with-personal-google-api.sh --enroll <URL or id of that doc>` (the bridge must be running, to deliver the WhatsApp message).
   The agent refuses unless the sharing is exactly as described, posts a comment in the document that tags the master and sends a
   one-time password to the WhatsApp group.
3. The master writes the password as a **reply to that comment**. The agent resolves the comment, takes the ID of the replier from
   Drive Activity (it must be unambiguous and equal to the user the comment was assigned to), and stores it in
   `state/google-master.json` (mode 0600). The WhatsApp group is told.
4. Restart the bridge. Only now does it poll. Without the file the log says "Google Docs link NOT active" and nothing is polled.
   Changing `--master-google-account` or the agent account invalidates the stored ID: enrol again.

**What is polled.** Every `--google-api-poll-frequency` seconds: one Drive call listing the files shared with the agent and, for each file, one
Drive Activity query for comment actions since the last poll (a few seconds in total for a handful of files; this is why it is a timer and
not done per WhatsApp message). A new comment or reply is passed to Claude only if (a) Drive Activity lists the master's ID as the actor at the
time of the comment, with no other actor at that moment, and (b) it is addressed to the agent: it tags or is assigned to the agent, or it is a reply
in a thread the agent took part in (unless it tags somebody else but not the agent). Anything else is ignored and logged.
Requests run in their own Claude session (`google:<group>`) in the group's working directory. The prompt tells Claude to only *suggest* edits and
to add comments or replies, never to edit directly and never to delete comments with replies from others.

**Hourly summary.** If something was done, once an hour the group gets, per document that was handled, the number of suggestions and
comments/replies made by the agent (counted from Drive Activity, not from Claude's own report) and the link to the document.

Documents that are only *link-shared* (the agent can open them, but they are not in its "Shared with me" list) are NOT served: Drive Activity reports nothing for them to the agent, so the commenter cannot be verified, and the bridge correctly ignores them. Share such a document explicitly with the agent's e-mail address (the Share dialog), then it is polled.

A **folder** shared with the agent covers everything inside it, including documents created later: one Drive Activity query per shared folder (`ancestorName`) instead of one per file. Limits: only files and folders that are *shared with* the agent are seen; Drive Activity
reports a few seconds late; two actors acting in the same second make the comment unattributable, so it is skipped.

## Security: read this

Everyone in an allowed group can make Claude Code work **on this machine**, using your
Claude account.

* By default `claude -p` only runs tools that need no approval, such as reading files and searching.
  Shell commands and file edits are refused. Claude works in `./workspace`; change it with `--workdir`.
* To allow more, pass options on purpose, e.g. `--allowed-tools WebSearch WebFetch "Bash(git log:*)"`
  or `--permission-mode acceptEdits`. Use `--permission-mode bypassPermissions` only in a
  group where you trust every member.
* `--allow-sender 420123456789` (repeatable) limits which phone numbers Claude accepts requests from.
* Groups not passed with `--group` are ignored completely.
* `--group JID=WORKDIR` gives a group its own working directory (own files, Claude sessions and project memory),
  e.g. `--group 1203…@g.us=$HOME/personal-sessions`; all groups are served by the same bridge and number.

WhatsApp does not officially support unofficial clients like this one. Using one can, rarely, get the account banned.
Do not use it for bulk messaging. This is one more reason to use a separate number.

## All options

```
./wa-link --help
```

Most options can also be set through environment variables: `WA_GROUPS` (space-separated),
`WA_TRIGGER`, `WA_ALLOW_SENDERS`, `WA_WORKDIR`, `WA_PERMISSION_MODE`, `WA_ALLOWED_TOOLS`, `WA_MODEL`,
`CLAUDE_BIN`.

## Files

| Path | Purpose |
|---|---|
| `wa_link.py` | the bridge |
| `wa-link` | launcher that uses `./venv` |
| `restart.sh` | background (re)start with the settings from `wa-link.env` |
| `restart-with-personal-google-api.sh(.sample)` | same plus the Google Docs link options; the personal copy is not versioned |
| `google_link.py` | Google Docs link: enrolment, Drive Activity polling, summary |
| `state/google-master.json` | the verified Google ID of the master (**secret-ish**, mode 0600) |
| `watcher.sh` | cron watchdog: restarts the bridge if it is not running |
| `wa-link.env.example` | template for the local, unversioned `wa-link.env` |
| `state/whatsapp.sqlite3` | WhatsApp login and encryption keys (**secret**) |
| `state/sessions.json` | group JID → Claude Code session id |
| `workspace/` | Claude Code's working directory |

## Automatic restart after a reboot (watcher)

`./watcher.sh` is a very light check (one `pgrep`) meant for cron. If the bridge is not running it calls
`./restart.sh` and logs a line to `state/watcher.log`. It does nothing while `state/logged-out` exists
(WhatsApp unlinked the device; see re-linking below), so it never loops on a dead login. Crontab line
(`crontab -e`), every 10 minutes:

```
*/10 * * * * /lnet/work/AGENTS/home/bojar-agent/sessions/wa-link/watcher.sh
```

## Re-linking after a logout

1. Check on the bot phone under **Settings → Linked devices** whether the device was removed there.
2. Run `./restart.sh`. When the bridge has exited with "Logged out by WhatsApp", it leaves a marker
   `state/logged-out`. On the next start it **keeps** the old session as
   `state/whatsapp.sqlite3.logged-out-<timestamp>` (never deleted) and starts a fresh pairing.
3. Pair as in section 2: scan the QR code from the end of `state/wa-link.log` or `state/pairing-qr.png`
   (it expires after ~20 s; a stale picture will not work). If the phone (notably WhatsApp Business)
   stays on "Logging in", use the code instead: stop the bridge and start it by hand,
   `. ./wa-link.env; cd $WA_WORKDIR; /path/to/wa-link $WA_ARGS --pair-phone <bot-number>`, then enter
   the 8-character code under **Link a device → Link with phone number instead** (valid for only a
   couple of minutes).
4. After "Paired as ..." in the log, run `./restart.sh` once more if no "Connected to WhatsApp" line
   follows (the first connection after pairing may hang). Then check that the groups are listed as
   "Serving group".

## Troubleshooting

* **Bot silent; log ends with "Got device removed stream error ... Logged out by WhatsApp":**
  WhatsApp occasionally drops the linked device on its own (seen once after weeks of uptime; the
  cause is not visible from our side). The bridge then exits and stays down, so it must be re-linked
  by hand. See "Re-linking after a logout" below.
* **Nothing happens on a message:** run with `-v`. Check that the group JID is in `--group` and that
  the message matches the trigger. Messages older than 15 minutes (`--max-age`) are skipped. This
  avoids a flood of answers after downtime.
* **Python 3.10 note:** neonize 0.5 expects Python 3.11. `wa_link.py` fills in the one missing
  piece, `typing.Self`, from `typing_extensions`, so the library itself is not modified.
