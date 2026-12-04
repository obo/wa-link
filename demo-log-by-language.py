#!/usr/bin/env python3
"""PreludeDemo log analyzer: prompts by language (langid) and the reactions collected for the responses.
Reads state/demo-log.jsonl (local only; nothing is sent anywhere) and prints a table: language | prompts | share | reactions on the responses to those prompts.
Commands (/status, \\sampling ...) and poll votes are not prompts. The language is that of the PROMPT; langid is unreliable for very short or non-text prompts.
Usage: venv-langid/bin/python demo-log-by-language.py [--wa]    (--wa: the table in a WhatsApp monospace block)"""
import argparse, collections, json
from pathlib import Path

import langid

NAMES = {"en": "English", "cs": "Czech", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian", "pt": "Portuguese", "nl": "Dutch", "pl": "Polish", "no": "Norwegian",
         "nb": "Norwegian", "nn": "Norwegian", "da": "Danish", "sv": "Swedish", "fi": "Finnish", "ru": "Russian", "uk": "Ukrainian", "ca": "Catalan", "ga": "Irish", "sk": "Slovak",
         "sl": "Slovene", "hr": "Croatian", "hu": "Hungarian", "ro": "Romanian", "el": "Greek", "tr": "Turkish", "eu": "Basque", "gl": "Galician", "mt": "Maltese", "et": "Estonian",
         "lv": "Latvian", "lt": "Lithuanian", "bg": "Bulgarian", "sr": "Serbian", "is": "Icelandic", "la": "Latin", "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "ar": "Arabic", "eo": "Esperanto", "az": "Azerbaijani", "af": "Afrikaans", "cy": "Welsh", "br": "Breton", "sq": "Albanian", "mk": "Macedonian", "be": "Belarusian", "hi": "Hindi", "he": "Hebrew", "fa": "Persian", "vi": "Vietnamese", "id": "Indonesian", "th": "Thai"}
MM_EMOJI = {"smiley": "\U0001F603", "grinning": "\U0001F600", "laughing": "\U0001F606", "sweat_smile": "\U0001F605", "rofl": "\U0001F923", "slightly_smiling_face": "\U0001F642",
            "wink": "\U0001F609", "open_mouth": "\U0001F62E", "scream": "\U0001F631", "skull": "\U0001F480", "smile": "\U0001F604", "joy": "\U0001F602", "heart": "\u2764\ufe0f",
            "raised_hands": "\U0001F64C", "fire": "\U0001F525", "rocket": "\U0001F680", "sob": "\U0001F62D", "face_palm": "\U0001F926", "clown_face": "\U0001F921"}
HERE = Path(__file__).resolve().parent
WA_LOG = HERE / "state" / "demo-log.jsonl"
MM_LOG = HERE.parent / "mattermost-link" / "state" / "listen-log.jsonl"


def analyze(path):
    """-> (table lines, note) for one log (WhatsApp demo-log.jsonl or Mattermost listen-log.jsonl: the same record kinds prompt / answer / reaction)"""
    recs = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    answers = {r["reply_to"]: r for r in recs if r["kind"] == "answer"}
    reactions = collections.defaultdict(list)
    for r in recs:
        if r["kind"] == "reaction":
            if (r.get("emoji") or "").startswith(":"):                     # an emoji of Mattermost without a symbol in the log: by its name
                r["emoji"] = MM_EMOJI.get(r.get("emoji_name"), r["emoji"])
            reactions[r["target_id"]].append(r)
    for tid, lst in list(reactions.items()):            # an empty emoji removes that person's earlier reaction
        keep = {}
        for r in lst:
            if r.get("emoji"): keep[(r["sender_id"], r["emoji"])] = r
            else:
                for k in [k for k in keep if k[0] == r["sender_id"]]: del keep[k]
        reactions[tid] = list(keep.values())
    rows = collections.defaultdict(lambda: {"n": 0, "react": collections.Counter(), "on_prompt": 0})
    n_cmd = 0
    for r in recs:
        if r["kind"] != "prompt":
            continue
        text = (r.get("text") or "").strip()
        if text[:1] in "/\\" and text.split()[0].lstrip("/\\").lower() in ("status", "sampling"):
            n_cmd += 1; continue
        code, _ = langid.classify(text)
        row = rows[code]
        row["n"] += 1
        for i in answers.get(r["msg_id"], {}).get("ids", []):
            for x in reactions.get(i, []): row["react"][x["emoji"]] += 1
        row["on_prompt"] += len(reactions.get(r["msg_id"], []))
    total = sum(r["n"] for r in rows.values())
    lines = [("Language", "Prompts", "Share", "Reactions on the responses")]
    for code, row in sorted(rows.items(), key=lambda kv: -kv[1]["n"]):
        lines.append((f"{NAMES.get(code, code)} ({code})", str(row["n"]), f"{100 * row['n'] / max(total, 1):.0f} %", " ".join(f"{e}{c}" for e, c in row["react"].most_common()) or "-"))
    tot_react = collections.Counter()
    for row in rows.values(): tot_react.update(row["react"])
    lines.append(("All", str(total), "100 %", " ".join(f"{e}{c}" for e, c in tot_react.most_common()) or "-"))
    note = f"{total} prompts ({n_cmd} commands excluded); reactions on the prompts themselves: {sum(r['on_prompt'] for r in rows.values())}"
    return lines, note


def text_table(lines):
    w = [max(len(l[i]) for l in lines) for i in range(4)]
    return "\n".join("  ".join(c.ljust(w[i]) if i != 1 else c.rjust(w[i]) for i, c in enumerate(l)).rstrip() for l in lines)


def html_table(title, lines, note):
    import html as H
    th = "".join(f"<th class={'r' if i in (1, 2) else 'l'}>{H.escape(c)}</th>" for i, c in enumerate(lines[0]))
    body = "".join("<tr" + (" class=all" if l is lines[-1] else "") + ">" + "".join(f"<td class={'r' if i in (1, 2) else 'l'}>{H.escape(c)}</td>" for i, c in enumerate(l)) + "</tr>" for l in lines[1:])
    return f"<div class=box><h2>{H.escape(title)}</h2><p>{H.escape(note)}</p><table><tr>{th}</tr>{body}</table></div>"


CSS = ("<meta charset=utf-8><style>body{margin:0;background:#fff;font-family:'DejaVu Sans',Arial,sans-serif}#t{display:inline-flex;gap:34px;padding:18px 22px;align-items:flex-start}h2{margin:0 0 4px;font-size:20px}"
       "p{margin:0 0 12px;color:#555;font-size:13px}table{border-collapse:collapse;font-size:16px}th,td{padding:6px 14px;border-bottom:1px solid #ddd}th{background:#1f3a5f;color:#fff}"
       ".r{text-align:right}.l{text-align:left}tr.all td{font-weight:bold;background:#eef2f7;border-top:2px solid #1f3a5f}tr:nth-child(even) td{background:#f7f9fb}tr.all:nth-child(even) td{background:#eef2f7}</style>")


def render_png(tables, path):
    from playwright.sync_api import sync_playwright
    page = CSS + "<div id=t>" + "".join(html_table(t, l, n) for t, l, n in tables) + "</div>"
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1800, "height": 700}, device_scale_factor=2)
        pg.set_content(page)
        pg.locator("#t").screenshot(path=path)
        b.close()


ap = argparse.ArgumentParser()
ap.add_argument("--wa", action="store_true", help="the (WhatsApp) table in a WhatsApp monospace block")
ap.add_argument("--png", metavar="FILE", help="render the table as a PNG (headless Chrome through Playwright; emoji need a colour emoji font)")
ap.add_argument("--both", action="store_true", help="analyze the WhatsApp AND the Mattermost log; with --png: both tables side by side in one image")
ap.add_argument("--log", default=str(WA_LOG))
args = ap.parse_args()
wa = analyze(args.log)
if args.both:
    tables = [("WhatsApp PreludeDemo: prompts by language (langid) and reactions", *wa), ("Mattermost preludedemo: prompts by language (langid) and reactions", *analyze(MM_LOG))]
else:
    tables = [("PreludeDemo: prompts by language (langid) and reactions", *wa)]
if args.png:
    render_png(tables, args.png); print("wrote", args.png)
else:
    for t, l, n in tables:
        print((f"*{t}*\n```" + text_table(l) + "```\n" + n) if args.wa else t + "\n" + text_table(l) + "\n" + n + "\n")
