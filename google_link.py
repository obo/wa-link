"""google_link: let wa-link take requests from Google Docs comments of ONE verified Google account (the "master").

Why it is built this way: the Drive API gives a comment author only as a display name (no e-mail, no ID) and display names can be
copied by anybody who may comment, so a name cannot authenticate a request. The *Drive Activity API* names the acting user by a
Google-asserted ID (``people/<number>``). That ID is learned once, by an enrolment (see README.md, "Google Docs link"):

  * a Google Doc created ONLY by the master and shared ONLY with the agent account (no link sharing, nobody else),
  * the agent posts a comment tagging the master and sends a one-time password through WhatsApp,
  * the master types the password as a reply; the agent resolves the comment and stores the ID of the reply's actor.

Afterwards ``GoogleLink.poll()`` accepts a new comment/reply only if Drive Activity says that exactly this ID performed the action at
the time of the comment, and the comment is addressed to the agent. Everything else is ignored (and logged).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
import secrets
import time
from pathlib import Path

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

log = logging.getLogger("wa-link.google")

SCOPES = ["https://www.googleapis.com/auth/drive",
          "https://www.googleapis.com/auth/documents",
          "https://www.googleapis.com/auth/drive.activity.readonly"]
DRIVE = "https://www.googleapis.com/drive/v3"
ACTIVITY = "https://driveactivity.googleapis.com/v2/activity:query"
WORDS = ["jablko", "kamen", "slunce", "strom", "okno", "lampa", "most", "brusle", "louka", "mrak", "ryba", "zahrada"]
TOLERANCE = 2.0  # seconds between a comment's createdTime and the Drive Activity entry of the same action


def parse_time(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def doc_id_of(ref: str) -> str:
    m = re.search(r"/d/([A-Za-z0-9_-]+)", ref)
    return m.group(1) if m else ref.strip()


class GoogleLink:
    def __init__(self, key_file: str, username: str | None, master: str, state_dir: Path):
        creds = Credentials.from_service_account_file(key_file, scopes=SCOPES)
        if username and username.lower() != creds.service_account_email.lower():
            raise SystemExit(f"--google-api-username {username} does not match the key file ({creds.service_account_email})")
        self.agent = creds.service_account_email
        self.master = master.lower()
        self.http = AuthorizedSession(creds)
        self.state_file = state_dir / "google-master.json"
        self.seen_file = state_dir / "google-seen.json"

    # ---- stored master identity
    def identity(self) -> dict | None:
        """The verified master identity, or None if the enrolment has not been done for this master account."""
        try:
            d = json.loads(self.state_file.read_text())
        except (OSError, ValueError):
            return None
        if d.get("master_account", "").lower() != self.master or d.get("agent_account", "").lower() != self.agent.lower():
            return None
        return d if str(d.get("master_person", "")).startswith("people/") else None

    def _seen(self) -> dict:
        try:
            return json.loads(self.seen_file.read_text())
        except (OSError, ValueError):
            return {"ids": []}

    def _save_seen(self, d: dict) -> None:
        d["ids"] = d["ids"][-2000:]
        self.seen_file.write_text(json.dumps(d))

    # ---- API helpers
    def _get(self, url: str, **params):
        r = self.http.get(url, params=params, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"GET {url.split('?')[0]} -> {r.status_code} {r.text[:200]}")
        return r.json()

    def activities(self, file_id: str, since: float | None = None, folder: bool = False) -> list[dict]:
        flt = "detail.action_detail_case:COMMENT"
        if since:
            flt += f' AND time >= "{iso(since)}"'
        out, tok = [], None
        while True:
            body = {("ancestorName" if folder else "itemName"): "items/" + file_id, "pageSize": 100, "filter": flt}
            if tok:
                body["pageToken"] = tok
            r = self.http.post(ACTIVITY, json=body, timeout=60)
            if r.status_code != 200:
                raise RuntimeError(f"Drive Activity -> {r.status_code} {r.text[:200]}")
            j = r.json()
            out += j.get("activities", [])
            tok = j.get("nextPageToken")
            if not tok or len(out) > 1000:
                return out

    @staticmethod
    def actors(act: dict) -> list[tuple[str, bool]]:
        res = []
        for a in act.get("actors", []):
            kn = a.get("user", {}).get("knownUser")
            if kn:
                res.append((kn.get("personName", ""), bool(kn.get("isCurrentUser"))))
        return res

    @staticmethod
    def act_time(act: dict) -> float:
        return parse_time(act["timestamp"]) if "timestamp" in act else parse_time(act["timeRange"]["endTime"])

    # ---- enrolment
    def check_enrolment_doc(self, file_id: str) -> str:
        """The doc must be created (owned) only by the master and shared only with the agent. Returns the doc name."""
        f = self._get(f"{DRIVE}/files/{file_id}", fields="id,name,mimeType,owners(emailAddress),capabilities(canComment)",
                      supportsAllDrives="true")
        owners = [o.get("emailAddress", "").lower() for o in f.get("owners", [])]
        if owners != [self.master]:
            raise SystemExit(f"enrolment refused: the owner of '{f['name']}' is {owners}, it must be only {self.master}")
        try:
            perms = self._get(f"{DRIVE}/files/{file_id}/permissions", fields="permissions(id,type,role,emailAddress,deleted)",
                              supportsAllDrives="true")["permissions"]
        except RuntimeError as e:
            raise SystemExit("enrolment refused: cannot read the sharing list of the document (the agent account needs EDIT access to "
                             f"the enrolment document, so that it can check that nobody else has access): {e}")
        bad = []
        for p in perms:
            who = (p.get("emailAddress") or p.get("type") or "?").lower()
            if p.get("type") == "user" and who in (self.master, self.agent.lower()):
                continue
            bad.append(f"{p.get('type')}:{who}:{p.get('role')}")
        if bad:
            raise SystemExit("enrolment refused: the document is also shared with " + ", ".join(bad) +
                             f"; it must be shared ONLY with {self.agent} (owner {self.master})")
        if not any(p.get("emailAddress", "").lower() == self.agent.lower() for p in perms):
            raise SystemExit(f"enrolment refused: the document is not shared with {self.agent}")
        return f["name"]

    def post_enrolment_comment(self, file_id: str, text: str) -> str:
        """Comment anchored to the first text of the document (falls back to an unanchored Drive comment); returns its id."""
        mine_before = {c["id"] for c in self._get(f"{DRIVE}/files/{file_id}/comments", fields="comments(id)", pageSize=100).get("comments", [])}
        done = False
        try:
            d = self._get(f"https://docs.googleapis.com/v1/documents/{file_id}")
            for el in d["body"]["content"]:
                if "paragraph" in el:
                    t = "".join(pe.get("textRun", {}).get("content", "") for pe in el["paragraph"]["elements"])
                    if t.strip():
                        n = min(len(t.rstrip("\n")), 40)
                        n16 = len(t[:n].encode("utf-16-le")) // 2
                        r = self.http.post(f"https://docs.googleapis.com/v1/documents/{file_id}:batchUpdate", json={"requests": [
                            {"insertComment": {"content": text, "range": {"startIndex": el["startIndex"], "endIndex": el["startIndex"] + n16},
                                               "assigneeEmailAddress": self.master}}]}, timeout=60)
                        done = r.status_code == 200
                        break
        except Exception as e:  # noqa: BLE001
            log.info("anchored comment failed (%s), using an unanchored one", e)
        if not done:
            r = self.http.post(f"{DRIVE}/files/{file_id}/comments", params={"fields": "id"}, json={"content": text}, timeout=60)
            r.raise_for_status()
        time.sleep(3)
        cs = self._get(f"{DRIVE}/files/{file_id}/comments", fields="comments(id,content,createdTime,author(me))", pageSize=100)["comments"]
        mine = [c for c in cs if c["author"].get("me") and c["id"] not in mine_before]
        if not mine:
            raise RuntimeError("cannot find the comment I just posted")
        return max(mine, key=lambda c: c["createdTime"])["id"]

    def enroll(self, doc_ref: str, send_wa, timeout: int = 3600) -> str:
        """Run the whole enrolment; send_wa(text) posts a WhatsApp message to the group. Returns the master's ID."""
        file_id = doc_id_of(doc_ref)
        name = self.check_enrolment_doc(file_id)
        pw = secrets.choice(WORDS) + "-" + str(secrets.randbelow(900) + 100)
        text = (f"@{self.master} Test ověření identity: prosím odpovězte na tento komentář jednorázovým heslem, které jsem Vám poslal "
                "na WhatsApp. Po správné odpovědi komentář označím jako vyřešený.")
        cid = self.post_enrolment_comment(file_id, text)
        send_wa(f"One-time password for the Google identity check: {pw}  (reply with exactly this word to my comment in '{name}')")
        log.info("enrolment comment %s posted in %s; waiting for the password reply (up to %d s)", cid, name, timeout)
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(15)
            c = self._get(f"{DRIVE}/files/{file_id}/comments/{cid}", fields="id,createdTime,replies(id,content,createdTime,author(me))")
            for rp in c.get("replies", []):
                if rp["author"].get("me") or rp.get("content", "").strip().lower() != pw.lower():
                    continue
                self.http.post(f"{DRIVE}/files/{file_id}/comments/{cid}/replies", params={"fields": "id"},
                               json={"action": "resolve", "content": "Heslo správné, ověření úspěšné."}, timeout=60)
                time.sleep(5)
                person = self._identify(file_id, parse_time(rp["createdTime"]), parse_time(c["createdTime"]))
                self.state_file.write_text(json.dumps({"master_account": self.master, "master_person": person, "agent_account": self.agent,
                                                       "verified": iso(time.time()), "doc": file_id}, indent=1))
                self.state_file.chmod(0o600)
                send_wa(f"Identity verified: {self.master} = {person}. The Google Docs link is now active.")
                log.info("master %s verified as %s", self.master, person)
                return person
        send_wa("Google identity check: no correct password reply within the time limit; nothing stored.")
        raise SystemExit("enrolment timed out")

    def _identify(self, file_id: str, reply_ts: float, comment_ts: float) -> str:
        acts = self.activities(file_id, since=comment_ts - 60)
        ids = set()
        for a in acts:
            if abs(self.act_time(a) - reply_ts) <= TOLERANCE:
                ids |= {p for p, me in self.actors(a) if not me}
        if len(ids) != 1:
            raise SystemExit(f"cannot determine the replier's ID unambiguously: {sorted(ids)}")
        person = ids.pop()
        # cross-check: the assignment of my comment to the master names the same person (when Drive Activity reports it)
        assigned = set()
        for a in acts:
            asg = a.get("primaryActionDetail", {}).get("comment", {}).get("assignment", {})
            kn = asg.get("assignedUser", {}).get("knownUser", {})
            if asg.get("subtype") == "ADDED" and kn.get("personName") and abs(self.act_time(a) - comment_ts) <= TOLERANCE + 3:
                assigned.add(kn["personName"])
        if assigned and person not in assigned:
            raise SystemExit(f"the replier {person} is not the person the comment was assigned to {sorted(assigned)}; not storing")
        return person

    # ---- polling
    def poll(self, since: float) -> list[dict]:
        """New comments/replies of the verified master that are addressed to the agent. Everything is checked against Drive Activity."""
        ident = self.identity()
        if not ident:
            return []
        master_id = ident["master_person"]
        seen = self._seen()
        seen.setdefault("auth", [])
        seen.setdefault("handled", {})       # key -> [modifiedTime, hash of the content that was handled]
        found = []

        shared = self._get(f"{DRIVE}/files", q="sharedWithMe=true and trashed=false", fields="files(id,name,mimeType)", pageSize=100,
                           supportsAllDrives="true", includeItemsFromAllDrives="true").get("files", [])
        work = []                                   # [(file, its comment activities since `since`)]
        for f in shared:
            if f["mimeType"] == "application/vnd.google-apps.folder":
                # a shared folder: ONE query for the activity of everything below it (documents created in it later are covered too)
                by_file: dict[str, list] = {}
                for a in self.activities(f["id"], since=since, folder=True):
                    for tg in a.get("targets", []):
                        item = tg.get("fileComment", {}).get("parent") or tg.get("driveItem", {})
                        if item.get("name", "").startswith("items/") and "driveFile" in item:
                            by_file.setdefault(item["name"][6:], []).append((item.get("title", "?"), a))
                for fid, lst in by_file.items():
                    work.append(({"id": fid, "name": lst[0][0]}, [a for _t, a in lst]))
            else:
                work.append((f, self.activities(f["id"], since=since)))
        for f, acts in work:
            if not acts:
                continue
            master_acts = [(self.act_time(a), a) for a in acts if (master_id, False) in self.actors(a)]
            other_times = [self.act_time(a) for a in acts if any(p != master_id and not me for p, me in self.actors(a))]
            if not master_acts:
                continue
            comments = self._get(f"{DRIVE}/files/{f['id']}/comments", pageSize=100, startModifiedTime=iso(since),
                                 fields="comments(id,content,createdTime,modifiedTime,resolved,deleted,quotedFileContent,author(me,displayName),"
                                        "replies(id,content,createdTime,modifiedTime,deleted,author(me,displayName)))").get("comments", [])
            for c in comments:
                if c.get("resolved") or c.get("deleted"):
                    continue
                thread_mine = c["author"].get("me") or any(r["author"].get("me") for r in c.get("replies", []))
                items = [(c["id"], c, None)] + [(r["id"], c, r) for r in c.get("replies", [])]
                for key, root, reply in items:
                    obj = reply or root
                    if obj["author"].get("me") or obj.get("deleted") or not obj.get("content"):
                        continue
                    if reply is None and thread_mine and key not in seen["ids"]:
                        # backfill rule: a thread that already holds a reply of the agent was answered (earlier, possibly by hand): do not run it again
                        seen["ids"].append(key)
                        continue
                    mod = parse_time(obj.get("modifiedTime") or obj["createdTime"])
                    chash = hashlib.sha1(obj["content"].encode()).hexdigest()[:12]
                    prev = seen["handled"].get(key)
                    edited_after = False
                    if key in seen["ids"]:
                        # already handled (or ignored) once: only run again if the master EDITED it afterwards, with different content
                        if not (prev and mod > parse_time(prev[0]) + 1 and chash != prev[1]):
                            continue
                        edited_after = True
                    t = parse_time(obj["createdTime"])
                    # no age limit: comments never handled so far (not in seen["ids"]) are handled even if they are old
                    # (the first poll after a start looks back GOOGLE_BACKFILL_DAYS, see wa_link.google_loop)
                    by_master = [a for ts, a in master_acts if abs(ts - t) <= TOLERANCE]
                    by_other = [x for x in other_times if abs(x - t) <= TOLERANCE]
                    if edited_after and not by_master and key in seen["auth"] and not by_other:
                        by_master = [None]         # only the author can edit a comment, and the author of this one was verified at its creation
                    if not by_master or by_other:
                        if not by_master:
                            log.info("ignoring %s in %s: author '%s' is not verified as the master (no matching Drive Activity entry)",
                                     key, f["name"], obj["author"].get("displayName"))
                        else:
                            log.warning("ignoring %s in %s: another actor acted at the same moment, cannot attribute it", key, f["name"])
                        seen["ids"].append(key)
                        continue
                    assigned_to_me = any(a.get("primaryActionDetail", {}).get("comment", {}).get("assignment", {})
                                         .get("assignedUser", {}).get("knownUser", {}).get("isCurrentUser") for a in by_master if a)
                    mentioned = [m for a in by_master if a for m in a.get("primaryActionDetail", {}).get("comment", {}).get("mentionedUsers", [])]
                    mentions_me = any(m.get("knownUser", {}).get("isCurrentUser") for m in mentioned)
                    mentions_others = any(not m.get("knownUser", {}).get("isCurrentUser") for m in mentioned)
                    # a reply in a thread I took part in counts as addressed to me, unless it tags somebody else and not me
                    addressed = (self.agent.lower() in obj["content"].lower() or assigned_to_me or mentions_me
                                 or (reply is not None and thread_mine and not mentions_others))
                    if key not in seen["auth"]:
                        seen["auth"].append(key); seen["auth"] = seen["auth"][-2000:]
                    if edited_after and prev:
                        addressed = True           # it was addressed to me when it was first handled
                    if not addressed:
                        seen["ids"].append(key) if key not in seen["ids"] else None
                        log.info("master's comment %s in %s is not addressed to the agent, ignored", key, f["name"])
                        continue
                    # ALWAYS run the LAST version: re-read the comment right before use (no waiting for edits to settle)
                    try:
                        fresh = self._get(f"{DRIVE}/files/{f['id']}/comments/{c['id']}", includeDeleted="false",
                                          fields="content,modifiedTime,deleted,resolved,replies(id,content,modifiedTime,deleted)")
                        fobj = fresh if reply is None else next((r for r in fresh.get("replies", []) if r["id"] == reply["id"]), None)
                    except RuntimeError:
                        fobj, fresh = None, {}
                    if fobj is None or fobj.get("deleted") or fresh.get("resolved"):
                        seen["ids"].append(key)
                        continue
                    if fobj["content"] != obj["content"]:
                        log.info("comment %s in %s was edited while polling: using the newest version", key, f["name"])
                        obj = dict(obj, content=fobj["content"], modifiedTime=fobj.get("modifiedTime") or obj.get("modifiedTime"))
                        chash = hashlib.sha1(obj["content"].encode()).hexdigest()[:12]
                    if key not in seen["ids"]:
                        seen["ids"].append(key)
                    seen["handled"][key] = [obj.get("modifiedTime") or obj["createdTime"], chash]
                    if edited_after:
                        obj = dict(obj, content="[NOTE: this request was EDITED after it was handled once. Read the thread replies and the document to see what was "
                                                "already done and do only what the final version still needs.] " + obj["content"])
                    found.append({"file_id": f["id"], "file_name": f["name"], "url": f"https://docs.google.com/document/d/{f['id']}/edit",
                                  "comment_id": c["id"], "reply_id": reply["id"] if reply else None, "content": obj["content"],
                                  "quote": (root.get("quotedFileContent") or {}).get("value", ""),
                                  "thread": [root["content"]] + [r["content"] for r in root.get("replies", []) if r["id"] != (reply or {}).get("id")]})
        seen["handled"] = dict(list(seen["handled"].items())[-2000:])
        self._save_seen(seen)
        return found

    # ---- hourly summary of what the agent did
    def work_summary(self, file_ids: set[str], since: float) -> list[tuple[str, str, int, int]]:
        """[(file_id, name, suggestions, comments_or_replies)] for the agent's own actions since `since`, only non-zero ones."""
        out = []
        for fid in sorted(file_ids):
            sug, com = 0, []
            for a in self.activities(fid, since=since):
                if any(me for _p, me in self.actors(a)):
                    d = a.get("primaryActionDetail", {}).get("comment", {})
                    if d.get("suggestion", {}).get("subtype") == "ADDED":
                        sug += 1
                    elif d.get("post", {}).get("subtype") in ("ADDED", "REPLY_ADDED", "RESOLVED") or d.get("assignment", {}).get("subtype") in ("ADDED", "REPLY_ADDED"):
                        com.append(self.act_time(a))
            n, last = 0, None
            for ts in sorted(com):          # a comment with an assignment is reported as several entries within seconds: count it once
                if last is None or ts - last > 3:
                    n += 1
                last = ts
            if sug or n:
                name = self._get(f"{DRIVE}/files/{fid}", fields="name", supportsAllDrives="true")["name"]
                out.append((fid, name, sug, n))
        return out
