#!/usr/bin/env python3
"""Summary of state/demo-log.jsonl (prompts, answers and reactions of the demo group): python3 demo-log-summary.py [--all]
Per prompt: who asked, the prompt, the answer (shortened) and the reactions to the answer or to the prompt; at the end the reaction counts."""
import collections, json, sys
from pathlib import Path

f = Path(__file__).resolve().parent / "state" / "demo-log.jsonl"
recs = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()] if f.exists() else []
answers = {r["reply_to"]: r for r in recs if r["kind"] == "answer"}
by_target = collections.defaultdict(list)
for r in recs:
    if r["kind"] == "reaction" and r.get("emoji"):
        by_target[r["target_id"]].append(r)
for r in recs:       # a later empty emoji removes the earlier reaction of the same person
    if r["kind"] == "reaction" and not r.get("emoji"):
        by_target[r["target_id"]] = [x for x in by_target[r["target_id"]] if x["sender_id"] != r["sender_id"]]
n = 0
tot = collections.Counter()
for r in recs:
    if r["kind"] != "prompt":
        continue
    a = answers.get(r["msg_id"], {})
    reacts = list(by_target.get(r["msg_id"], []))
    for i in a.get("ids", []):
        reacts += by_target.get(i, [])
    for x in reacts:
        tot[x["emoji"]] += 1
    n += 1
    print(f"{r['ts']}  {r['sender']}: {r['text'][:110]}\n    -> {' / '.join(a.get('texts', ['(no answer logged)']))[:160].replace(chr(10), ' ')}"
          + (f"\n    reactions: {' '.join(x['emoji'] + ' ' + x['sender'] for x in reacts)}" if reacts else ""))
print(f"\n{n} prompts; reactions: " + (", ".join(f"{e} {c}" for e, c in tot.most_common()) or "none"))
