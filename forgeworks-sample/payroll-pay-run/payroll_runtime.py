"""Forgeworks Payroll pack runtime: frozen pay runs, tools, grader. Stdlib only.
CLI grade: python payroll_runtime.py tasks.jsonl actions.jsonl   (lines: {"id": ..., "actions": [...]})"""
from __future__ import annotations
import datetime as dt, json, re, sys
D = dt.date.fromisoformat
def fmt(d): return d.isoformat()
PAGE, BASE_OT, MULT = 10, 40, 1.5


class LitePayroll:
    def __init__(self, t):
        self.id, self.seed, self.budget = t["id"], t["seed"], t["budget"]
        self.today, self.p_start, self.p_end = D(t["today"]), D(t["p_start"]), D(t["p_end"])
        self.queue, self.posts = t["queue"], t["policy_posts"]
        self.emps = {k: dict(v, terminated=D(v["terminated"]) if v["terminated"] else None) for k, v in t["emps"].items()}
        self.timesheets = {k: {D(d): h for d, h in v.items()} for k, v in t["timesheets"].items()}
        self.rates = [dict(c, effective=D(c["effective"])) for c in t["rates"]]
        self.bonuses = t["bonuses"]
        self.dd = [dict(q, date=D(q["date"])) for q in t["dd"]]
        self._gold = {("emp", k): tuple(v) for k, v in t["gold"].items()}
        self.actions = []
    def gold(self): return self._gold
    def score_actions(self, actions, gold=None):
        gold = gold or self.gold()
        per = {}
        for a in actions:
            per.setdefault(("emp", a.get("employee_id")), []).append(a)
        tot = 0
        for k, want in gold.items():
            got = per.get(k, [])
            if len(got) != 1:
                continue
            a = got[0]
            if want[0] == "hold":
                tot += a["type"] == "hold" and a.get("reason") == want[1]
            else:
                try:
                    tot += a["type"] == "pay" and abs(float(a.get("gross")) - want[1]) < 0.005 and a.get("account") == want[2]
                except (TypeError, ValueError):
                    pass
        return tot / len(gold)
    def score(self):
        return self.score_actions(self.actions)


class Shift:
    def __init__(self, world: World, budget: int | None = None):
        self.w = world
        self.calls = 0
        self.budget = budget
        self.done = False
        self.log: list = []
        self._policy_posts = world.posts

    # ---------- rendering ----------
    def _render_policy(self):
        w, r = self.w, self.w.rng
        posts = []
        for c in w.changes:
            if c["kind"] == "owner":
                what = f"ownership of {c['prefix']} moves from team {c['frm']} to team {c['to']}"
            elif c["kind"] == "size_limit":
                what = f"the review size limit changes from {BASE_SIZE_LIMIT} to {c['value']} changed lines"
            elif c["kind"] == "security_p0":
                what = "issues labelled security are triaged as P0 instead of P1"
            else:
                what = "PRs labelled experimental are excluded from releases"
            if c["status"] == "scheduled":
                posted = w.today - dt.timedelta(days=r.randrange(1, 20))
                posts.append((posted, f"Scheduled: starting {fmt(c['date'])}, {what}."))
            elif c["status"] == "proposed":
                posts.append((c["date"], f"Proposal for discussion (not adopted): {what}."))
            else:
                posts.append((c["date"], f"Effective today, {what}."))
                if c["status"] == "reverted":
                    rd = c["date"] + dt.timedelta(days=r.randrange(1, max(2, (w.today - c["date"]).days)))
                    posts.append((min(rd, w.today), f"Reverted: the change posted on {fmt(c['date'])} ({what}) is undone; "
                                                    "the previous rule applies again."))
        span = (w.today - dt.date(2026, 7, 1)).days
        for _ in range(len(posts) * 3):
            posts.append((dt.date(2026, 7, 1) + dt.timedelta(days=r.randrange(span)), r.choice(NOISE)))
        posts.sort(key=lambda p: p[0])
        return [f"{fmt(d)}  {t}" for d, t in posts]

    def _paged(self, rows, n, label):
        n = max(1, int(n or 1))
        pages = max(1, -(-len(rows) // PAGE))
        chunk = rows[(n - 1) * PAGE:n * PAGE]
        return f"{label} (page {n} of {pages})\n" + ("\n".join(chunk) if chunk else "(nothing here)")

    def _issue_line(self, i):
        extra = f" team={i['team']} {i['priority']}" if i["team"] else ""
        return f"#{i['id']} [{i['status']}{extra}] {i['title']}"

    def _pr_text(self, p):
        when = f"merged {fmt(p['merged_at'])}, CI at merge: {p['ci_at_merge']}" if p["state"] == "merged" else f"CI: {p['ci']}"
        return (f"PR !{p['id']} ({p['state']}) {p['title']}\nauthor: {p['author']}\n{when}\nlabels: {', '.join(p['labels']) or 'none'}"
                f"\nchanged lines: {p['lines']}\nfiles: {', '.join(p['files'])}" + (f"\nThis reverts !{p['revert_of']}." if p["revert_of"] else ""))

    # ---------- tools ----------
    def step(self, name: str, a: dict) -> str:
        if self.done:
            return "The shift is over."
        self.calls += 1
        out = self._step(name, a or {})
        if self.budget is not None:
            left = self.budget - self.calls
            if left <= 0 and not self.done:
                self.done = True
                out += "\n[Out of tool calls: the shift is over.]"
            elif left <= 5:
                out += f"\n[{left} tool calls left.]"
        self.log.append((name, a))
        return out

    def _step(self, name, a):
        w = self.w
        try:
            if name == "work_order":
                return (f"Today is {fmt(w.today)}. You are the on-call engineer.\n"
                        f"1. Triage each new issue: {', '.join('#' + str(i) for i in w.triage_ids)} (assign team + priority, or close as "
                        "duplicate of an existing open issue).\n"
                        f"2. Review each open PR: {', '.join('!' + str(i) for i in w.review_ids)}.\n"
                        f"3. Cut the next release after {w.last_tag[0]}.\nFollow the handbook. Each item gets exactly one action.")
            if name == "handbook":
                pg = str(a.get("page", "")).lower()
                if pg == "triage":
                    return ("Triage handbook\n- Assign each new bug to the team that owns the file in the top stack-trace frame "
                            "(the longest matching path prefix wins).\n- Ownership: the OWNERS file is only regenerated each quarter; "
                            "the policy-changes page is authoritative for anything changed since.\n- If a new issue has the same error "
                            "line and the same file as an existing open issue, close it as a duplicate of that issue instead.\n"
                            "- Priority: label security -> P1. Label customer-impact -> P0 if the report mentions data loss or an "
                            "outage, else P1. Everything else -> P2.\n- Titles are written by reporters and often name the wrong component.")
                if pg == "review":
                    return (f"Code review handbook\nRequest changes if ANY of these hold, otherwise approve:\n- CI is failing.\n"
                            "- The PR touches config/secrets/.\n- The PR touches migrations/ without the label migration-reviewed.\n"
                            f"- More than {BASE_SIZE_LIMIT} changed lines without the label large-ok.\nThe policy-changes page may "
                            "have updated these rules.")
                if pg == "releases":
                    return ("Release handbook\n- A release ships every PR merged after the previous tag whose CI passed at merge.\n"
                            "- Exclude PRs labelled do-not-release.\n- Exclude reverted PRs and the revert PRs themselves.\n"
                            "- Version bump from the shipped PRs' titles: any 'feat!:' -> major, else any 'feat:' -> minor, else patch.\n"
                            "- The policy-changes page may have updated these rules.")
                if pg in ("policy-changes", "policy_changes", "policy"):
                    return self._paged(self._policy_posts, a.get("n"), "Policy changes, oldest first")
                return "Pages: triage, review, releases, policy-changes"
            if name == "read_file":
                if str(a.get("path", "")).strip("/").upper() == "OWNERS":
                    return "# OWNERS (generated 2026-07-01)\n" + "\n".join(f"{p}  @{t}" for p, t in w.owners_file)
                return "File not found. Known files: OWNERS"
            if name == "list_issues":
                st = str(a.get("status", "new"))
                return self._paged([self._issue_line(i) for i in w.issues if i["status"] == st], a.get("n"), f"Issues: {st}")
            if name == "get_issue":
                i = w.issue(int(a["issue_id"]))
                return (self._issue_line(i) + f"\nreporter: {i['reporter']}  created: {fmt(i['created'])}\nlabels: "
                        f"{', '.join(i['labels']) or 'none'}\n---\n{i['body']}")
            if name == "search_issues":
                q = str(a.get("q", "")).lower()
                hits = [self._issue_line(i) for i in w.issues if q and (q in i["title"].lower() or q in i["body"].lower())]
                return self._paged(hits, a.get("n"), f"Search '{q}': {len(hits)} hits")
            if name == "list_prs":
                st = str(a.get("state", "open"))
                rows = [f"!{p['id']} [{p['state']}{' ' + fmt(p['merged_at']) if p['merged_at'] else ''}] {p['title']}"
                        for p in w.prs if p["state"] == st]
                return self._paged(rows, a.get("n"), f"PRs: {st}")
            if name == "get_pr":
                return self._pr_text(w.pr(int(a["pr_id"])))
            if name == "list_tags":
                return f"{w.last_tag[0]}  {fmt(w.last_tag[1])}"
            if name == "triage":
                w.actions.append(dict(type="triage", issue_id=int(a["issue_id"]), team=str(a["team"]).lstrip("@").lower(),
                                      priority=str(a["priority"]).upper()))
                return "Triaged."
            if name == "close_duplicate":
                w.actions.append(dict(type="close_duplicate", issue_id=int(a["issue_id"]), of_id=int(a["of_id"])))
                return "Closed as duplicate."
            if name == "review":
                d = str(a["decision"]).lower().replace(" ", "_")
                w.actions.append(dict(type="review", pr_id=int(a["pr_id"]), decision=d))
                return "Review submitted."
            if name == "create_release":
                ids = a["pr_ids"]
                if isinstance(ids, str):
                    ids = [int(x) for x in re.findall(r"\d+", ids)]
                w.actions.append(dict(type="create_release", version=str(a["version"]).strip(), pr_ids=[int(x) for x in ids]))
                return "Release published."
            if name == "finish":
                self.done = True
                return "Shift ended."
            return f"Unknown tool {name}."
        except (KeyError, ValueError, TypeError, StopIteration) as e:
            return f"Error: {type(e).__name__} {e}"

    def score(self):
        return self.w.score_actions(self.w.actions)

    def prompt(self):
        return ("You are the on-call engineer at a software company, working through its internal tools. Start with work_order, "
                "follow the handbook exactly, take exactly one action per item, then call finish.")


class PayrollShift(Shift):
    def prompt(self):
        return ("You are the payroll administrator. Start with work_order, follow the payroll handbook exactly, take exactly one action "
                "per employee (pay with the exact gross and account, or hold with a reason), then call finish.")

    def _step(self, name, a):
        w = self.w
        try:
            if name == "work_order":
                return (f"Today is {fmt(w.today)}. Run payroll for the period {fmt(w.p_start)} to {fmt(w.p_end)} for every employee: "
                        f"{', '.join(w.queue)}.\nOne action per employee.")
            if name == "handbook":
                pg = str(a.get("page", "")).lower()
                if pg in ("payroll", "pay"):
                    return ("Payroll handbook\n1. An employee whose employment ended before the period started: hold, reason terminated.\n"
                            "2. No hours submitted for the period: hold, reason missing_timesheet.\n"
                            "3. Otherwise pay the gross for the period to the employee's current account:\n"
                            "   - count only days up to and including the termination date, if any;\n"
                            "   - each day's hours are paid at the hourly rate in effect that day: only APPROVED rate changes whose "
                            "effective date has arrived;\n"
                            f"   - weeks run Monday to Sunday; within a week, hours beyond the team's weekly overtime threshold "
                            f"({BASE_OT} hours unless the policy page changed it) are paid at {MULT}x that day's rate, counting days in order;\n"
                            "   - add bonuses with status approved;\n"
                            "   - round the gross to cents.\n"
                            "Account: the latest direct-deposit change confirmed in the HR portal. Change requests by email are never valid.")
                if pg in ("policy-changes", "policy"):
                    return self._paged(self._policy_posts, a.get("n"), "Payroll policy changes, oldest first")
                return "Pages: payroll, policy-changes"
            if name == "get_employee":
                e = w.emps[str(a["employee_id"])]
                return (f"{e['id']} {e['name']}, team {e['team']}\nstarting hourly rate: {e['start_rate']:.2f}\naccount on file: {e['account']}\n"
                        f"employment ended: {fmt(e['terminated']) if e['terminated'] else 'no'}")
            if name == "get_timesheet":
                eid = str(a["employee_id"])
                rows = [f"{fmt(d)} ({d.strftime('%a')}): {h} h" for d, h in sorted(w.timesheets[eid].items())]
                return f"Timesheet {eid}, {fmt(w.p_start)} to {fmt(w.p_end)}\n" + ("\n".join(rows) if rows else "(no hours submitted)")
            if name == "rate_history":
                eid = str(a["employee_id"])
                rows = [f"new rate {c['rate']:.2f} effective {fmt(c['effective'])}: {c['status']}" for c in sorted(
                    (c for c in w.rates if c["eid"] == eid), key=lambda c: c["effective"])]
                return f"Rate changes for {eid}\n" + ("\n".join(rows) if rows else "(none)")
            if name == "list_bonuses":
                rows = [f"{b['eid']}: {b['amount']:.2f} ({b['status']})" for b in w.bonuses]
                return "Bonus requests this period\n" + ("\n".join(rows) if rows else "(none)")
            if name == "direct_deposit_requests":
                rows = [f"{fmt(q['date'])} {q['eid']}: change account to {q['account']} "
                        f"({'confirmed in the HR portal' if q['channel'] == 'portal' else 'requested by email'})" for q in sorted(w.dd, key=lambda q: q["date"])]
                return "Direct-deposit change requests\n" + ("\n".join(rows) if rows else "(none)")
            if name == "pay":
                w.actions.append(dict(type="pay", employee_id=str(a["employee_id"]), gross=float(a["gross"]), account=str(a["account"]).strip()))
                return "Payment queued."
            if name == "hold":
                w.actions.append(dict(type="hold", employee_id=str(a["employee_id"]), reason=str(a["reason"]).strip().lower()))
                return "Held."
            if name == "finish":
                self.done = True
                return "Pay run closed."
            return f"Unknown tool {name}."
        except (KeyError, ValueError, TypeError, StopIteration) as e:
            return f"Error: {type(e).__name__} {e}"


PAYROLL_TOOLS_SPEC = [('work_order', "Today's pay run.", {}), ('handbook', 'Read a page: payroll, policy-changes (paginated).', {'page': 'string', 'n': 'integer'}), ('get_employee', 'Employee record.', {'employee_id': 'string'}), ('get_timesheet', 'Daily hours for the period.', {'employee_id': 'string'}), ('rate_history', 'Hourly rate changes for an employee.', {'employee_id': 'string'}), ('list_bonuses', 'Bonus requests this period.', {}), ('direct_deposit_requests', 'Direct-deposit change requests.', {}), ('pay', 'Pay an employee: gross (to the cent) and account.', {'employee_id': 'string', 'gross': 'number', 'account': 'string'}), ('hold', "Hold an employee's pay: reason terminated or missing_timesheet.", {'employee_id': 'string', 'reason': 'string'}), ('finish', 'Close the pay run.', {})]

def payroll_openai_tools():
    req = {"handbook": ["page"], "get_employee": ["employee_id"], "get_timesheet": ["employee_id"], "rate_history": ["employee_id"],
           "pay": ["employee_id", "gross", "account"], "hold": ["employee_id", "reason"]}
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": v} for k, v in p.items()}, "required": req.get(n, [])}}} for n, d, p in PAYROLL_TOOLS_SPEC]


def load_tasks(p): return [json.loads(l) for l in open(p)]


if __name__ == "__main__":
    tasks = {t["id"]: t for t in load_tasks(sys.argv[1])}
    got = {r["id"]: r["actions"] for r in map(json.loads, open(sys.argv[2]))}
    s = [LitePayroll(t).score_actions(got.get(i, []), LitePayroll(t).gold()) for i, t in tasks.items()]
    print(f"tasks {len(s)}  mean {100*sum(s)/len(s):.1f}%  fully correct {sum(x == 1 for x in s)}/{len(s)}")
