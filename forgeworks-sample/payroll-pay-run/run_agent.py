"""Run a model on this pack:  OPENAI_BASE_URL=... OPENAI_API_KEY=... python run_agent.py --model <id> [--limit N]
Writes actions.jsonl, then grade with: python forgeworks_runtime.py tasks.jsonl actions.jsonl"""
import argparse, json, os, urllib.request
from payroll_runtime import LitePayroll as LiteWorld, PayrollShift as Shift, load_tasks, payroll_openai_tools as openai_tools


def chat(body):
    req = urllib.request.Request(os.environ["OPENAI_BASE_URL"].rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": f"Bearer {os.environ.get('OPENAI_API_KEY', '')}"})
    return json.loads(urllib.request.urlopen(req, timeout=300).read())["choices"][0]["message"]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--model", required=True); ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--tasks", default="tasks.jsonl"); a = ap.parse_args()
    tasks = load_tasks(a.tasks)[: a.limit or None]
    with open("actions.jsonl", "w") as f:
        for t in tasks:
            w = LiteWorld(t); s = Shift(w, w.budget)
            msgs = [{"role": "system", "content": s.prompt()}, {"role": "user", "content": "Begin your shift."}]
            while not s.done:
                m = chat({"model": a.model, "temperature": 0, "messages": msgs, "tools": openai_tools(), "tool_choice": "auto"})
                calls = m.get("tool_calls") or []
                msgs.append({"role": "assistant", "content": m.get("content") or "", **({"tool_calls": calls} if calls else {})})
                if not calls:
                    break
                for c in calls:
                    try: args = json.loads(c["function"].get("arguments") or "{}")
                    except json.JSONDecodeError: args = {}
                    msgs.append({"role": "tool", "tool_call_id": c["id"], "content": s.step(c["function"]["name"], args)})
            f.write(json.dumps({"id": t["id"], "actions": w.actions}) + "\n"); f.flush()
            print(t["id"], round(s.score(), 3), flush=True)


if __name__ == "__main__":
    main()
