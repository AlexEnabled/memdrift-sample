"""Run any OpenAI-compatible model on a memdrift pack, then grade it. Standard library only.
  export OPENAI_API_KEY=... OPENAI_BASE_URL=https://api.openai.com/v1
  python run_eval.py support-queue --model gpt-5-mini --limit 10
  python support-queue/grader.py support-queue/tasks.jsonl support-queue/answers-gpt-5-mini.jsonl
"""
import argparse, json, os, re, sys, urllib.request

STOP = set("the a an i my to of and in on at is it for was we be with that this as so our their now".split())


def toks(t):
    out = set()
    for w in re.findall(r"[a-z0-9€]+", t.lower()):
        if w in STOP:
            continue
        for suf in ("ing", "ed", "es", "s"):
            if len(w) > len(suf) + 3 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        out.add(w)
    return out


class Env:
    def __init__(self, task):
        self.t, self.calls, self.done, self.answer = task, 0, False, None
        if "issues" in task:
            self.lines = [(c["n"], c["date"], c["text"], i["id"]) for i in task["issues"] for c in i["comments"]]
        else:
            self.lines = [(n + 1, s["date"], m["content"], None) for n, s in enumerate(task["sessions"]) for m in s["messages"] if m["role"] == "user"]

    def step(self, name, args):
        self.calls += 1
        if name == "submit":
            self.done, self.answer = True, args.get("answer")
            return "Submitted."
        if self.calls >= self.t["budget"]:
            self.done = True
            return "Tool budget exhausted."
        if name in ("search", "search_issues"):
            q = toks(str(args.get("query", "")))
            sc = sorted(((len(q & toks(t)), n, d, t, i) for n, d, t, i in self.lines), key=lambda x: (-x[0], -x[1]))
            page = max(1, int(args.get("page") or 1)); m = [x for x in sc if x[0] > 0]
            hits = [(f"[{i} c{n}, {d}] " if i else f"[session {n}, {d}] ") + t for _, n, d, t, i in m[8 * (page - 1): 8 * page]]
            more = len(m) - 8 * page
            out = "\n".join(hits) + (f"\n({more} more matches: page={page + 1})" if more > 0 else "") if hits else "No matches."
        elif name == "read_session":
            n = int(args.get("n", 0)); ss = self.t.get("sessions", [])
            out = (f"Session {n} ({ss[n-1]['date']})\n" + "\n".join(f"{m['role']}: {m['content']}" for m in ss[n-1]["messages"])) if 1 <= n <= len(ss) else "No such session."
        elif name == "read_issue":
            iss = {i["id"]: i for i in self.t.get("issues", [])}.get(str(args.get("id", "")).upper())
            out = (f"{iss['id']}: {iss['title']}\n" + "\n".join(f"[{iss['id']} c{c['n']}, {c['date']}] {c['text']}" for c in iss["comments"])) if iss else "No such issue."
        elif name == "list_issues":
            out = "\n".join(f"{i['id']}: {i['title']}" for i in self.t.get("issues", []))
        else:
            out = f"Unknown tool {name}"
        return f"{out}\n[{self.t['budget'] - self.calls} calls left; submit counts as a call]"


def chat(model, msgs, tools):
    body = json.dumps({"model": model, "messages": msgs, "tools": tools, "tool_choice": "auto", "max_tokens": 4000}).encode()
    req = urllib.request.Request(os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/") + "/chat/completions", body,
                                 {"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]})
    return json.load(urllib.request.urlopen(req, timeout=300))["choices"][0]["message"]


def run(task, model, tools):
    env = Env(task)
    msgs = [{"role": "system", "content": task["system"]}, {"role": "user", "content": task["prompt"]}]
    nudged = False
    while not env.done:
        m = chat(model, msgs, tools)
        calls = m.get("tool_calls") or []
        msgs.append({"role": "assistant", "content": m.get("content") or "", **({"tool_calls": calls} if calls else {}),
                     **({"reasoning_details": m["reasoning_details"]} if m.get("reasoning_details") else {})})
        if not calls:
            if nudged:
                break
            nudged = True; msgs.append({"role": "user", "content": "Please submit your answer with the submit tool."}); continue
        for c in calls:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": env.step(c["function"]["name"], args) if not env.done else "Episode over."})
    return env.answer if env.answer is not None else ""


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("pack"); ap.add_argument("--model", required=True); ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    tasks = [json.loads(l) for l in open(os.path.join(a.pack, "tasks.jsonl"))][: a.limit or None]
    tools = json.load(open(os.path.join(a.pack, "tools.json")))
    out = os.path.join(a.pack, f"answers-{a.model.replace('/', '_')}.jsonl")
    with open(out, "w") as fh:
        for i, t in enumerate(tasks):
            ans = run(t, a.model, tools)
            fh.write(json.dumps({"id": t["id"], "answer": ans}) + "\n"); fh.flush()
            print(f"{i + 1}/{len(tasks)} {t['id']}", flush=True)
    print(f"answers -> {out}\nnow run: python {a.pack}/grader.py {a.pack}/tasks.jsonl {out}")
