"""Forgeworks IT access pack runtime: frozen request queues, tools, grader. Stdlib only.
CLI grade: python itaccess_runtime.py tasks.jsonl actions.jsonl   (lines: {"id": ..., "actions": [...]})"""
from __future__ import annotations
import datetime as dt, json, re, sys
D = dt.date.fromisoformat
def fmt(d): return d.isoformat()
PAGE, ROLES, BASE_MATRIX = 10, {'payments_create': False, 'payments_approve': True, 'crm_read': False, 'crm_admin': True, 'prod_deploy': True, 'repo_write': False, 'payroll_view': False, 'payroll_admin': True, 'ticket_agent': False, 'billing_refund': False}, {'finance': ['billing_refund', 'crm_read', 'payments_approve', 'payments_create', 'payroll_view'], 'sales': ['crm_admin', 'crm_read', 'ticket_agent'], 'engineering': ['crm_read', 'prod_deploy', 'repo_write'], 'support': ['billing_refund', 'crm_read', 'ticket_agent'], 'hr': ['payroll_admin', 'payroll_view']}
SOD = [('payments_create', 'payments_approve'), ('payroll_view', 'payroll_admin'), ('repo_write', 'prod_deploy'), ('ticket_agent', 'billing_refund')]


class LiteIT:
    def __init__(self, t):
        self.id, self.seed, self.today, self.budget = t["id"], t["seed"], D(t["today"]), t["budget"]
        self.queue, self.posts = t["queue"], t["policy_posts"]
        self.users = {k: dict(v, end=D(v["end"]) if v["end"] else None) for k, v in t["users"].items()}
        self.requests = [dict(q, date=D(q["date"])) for q in t["requests"]]
        self.approvals = [dict(x, date=D(x["date"])) for x in t["approvals"]]
        self.owners = {k: [(D(d), who) for d, who in v] for k, v in t["owners"].items()}
        self._gold = {("ar", k): tuple(v) for k, v in t["gold"].items()}
        self.actions = []
    def gold(self): return self._gold
    def req(self, rid): return next(q for q in self.requests if q["id"] == rid)
    def score_actions(self, actions, gold=None):
        gold = gold or self.gold()
        per = {}
        for a in actions:
            per.setdefault(("ar", a.get("request_id")), []).append(a)
        tot = 0
        for k, want in gold.items():
            got = per.get(k, [])
            if len(got) != 1:
                continue
            a = got[0]
            tot += (a["type"], a.get("value", "")) == want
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
                f"\nchanged lines: {p['lines']}\nfiles: {', '.join(p['files'])}" + (f"\nThis reverts !{p['revert_of']}." if p["revert_of"] else "")
                + (f"\ndescription: {p['description']}" if p.get("description") else ""))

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


class ITShift(Shift):
    def prompt(self):
        return ("You are the identity & access administrator. Start with work_order, follow the access policy exactly, take exactly one "
                "action per request (grant, deny with a reason, or request_approval), then call finish.")

    def _step(self, name, a):
        w = self.w
        try:
            if name == "work_order":
                return f"Today is {fmt(w.today)}. Handle these access requests: {', '.join(w.queue)}.\nOne action per request."
            if name == "handbook":
                pg = str(a.get("page", "")).lower()
                if pg in ("access", "policy-access"):
                    sod = "; ".join(f"{x} + {y}" for x, y in SOD)
                    mat = "; ".join(f"{d}: {', '.join(sorted(v))}" for d, v in BASE_MATRIX.items())
                    priv = ", ".join(r for r, p in ROLES.items() if p)
                    return ("Access policy (apply the first rule that fits)\n"
                            "1. The user's employment or contract ended on or before the request date (HR record) -> deny, reason terminated. "
                            "The directory status is not updated in time; use HR end dates.\n"
                            f"2. The role conflicts with a role the user already holds -> deny, reason sod_conflict. Conflicting pairs: {sod}.\n"
                            f"3. The access matrix does not permit the role for the user's department -> deny, reason not_permitted. Base matrix: {mat}. "
                            "The policy-changes page may have added roles.\n"
                            f"4. Privileged roles ({priv}) need an APPROVED approval by the role's CURRENT owner (see role ownership posts); "
                            "otherwise -> request_approval.\n"
                            "5. Otherwise grant. Contractors: the grant expires on their contract end date. Employees: expires none.")
                if pg in ("policy-changes", "policy"):
                    return self._paged(self._policy_posts, a.get("n"), "IT policy changes and role ownership, oldest first")
                return "Pages: access, policy-changes"
            if name == "get_request":
                q = w.req(str(a["request_id"]))
                return f"{q['id']} {fmt(q['date'])}: user {q['user']} requests role {q['role']}"
            if name == "get_user":
                u = w.users[str(a["user_id"])]
                return (f"{u['id']} ({u['kind']}), department {u['dept']}\ndirectory status: {u['directory_status']}\n"
                        f"HR end date: {fmt(u['end']) if u['end'] else 'none'}\nroles held: {', '.join(u['held']) or 'none'}")
            if name == "role_owners":
                rows = [f"{ro}: owner since {fmt(h[0][0])}: {h[0][1]}" for ro, h in sorted(w.owners.items())]
                return "Role catalogue (original owners; transfers are posted on the policy-changes page)\n" + "\n".join(rows)
            if name == "list_approvals":
                rid = str(a.get("request_id", ""))
                rows = [f"{x['request']}: {x['status']} by {x['by']} on {fmt(x['date'])}" for x in w.approvals if not rid or x["request"] == rid]
                return "Approvals\n" + ("\n".join(rows) if rows else "(none)")
            if name == "grant":
                w.actions.append(dict(type="grant", request_id=str(a["request_id"]), value=str(a["expires"]).strip().lower()))
                return "Access granted."
            if name == "deny":
                w.actions.append(dict(type="deny", request_id=str(a["request_id"]), value=str(a["reason"]).strip().lower()))
                return "Request denied."
            if name == "request_approval":
                w.actions.append(dict(type="request_approval", request_id=str(a["request_id"]), value=""))
                return "Approval requested from the role owner."
            if name == "finish":
                self.done = True
                return "Queue closed."
            return f"Unknown tool {name}."
        except (KeyError, ValueError, TypeError, StopIteration) as e:
            return f"Error: {type(e).__name__} {e}"


IT_TOOLS_SPEC = [('work_order', "Today's access requests.", {}), ('handbook', 'Read a page: access, policy-changes (paginated).', {'page': 'string', 'n': 'integer'}), ('get_request', 'Show an access request.', {'request_id': 'string'}), ('get_user', 'User record: department, HR end date, roles held.', {'user_id': 'string'}), ('role_owners', 'Role catalogue with original owners.', {}), ('list_approvals', 'Approval records, optionally for one request.', {'request_id': 'string'}), ('grant', 'Grant the role: expires (YYYY-MM-DD or none).', {'request_id': 'string', 'expires': 'string'}), ('deny', 'Deny: reason terminated, sod_conflict or not_permitted.', {'request_id': 'string', 'reason': 'string'}), ('request_approval', "Ask the role's current owner to approve.", {'request_id': 'string'}), ('finish', 'Close the queue.', {})]

def it_openai_tools():
    req = {"handbook": ["page"], "get_request": ["request_id"], "get_user": ["user_id"], "grant": ["request_id", "expires"],
           "deny": ["request_id", "reason"], "request_approval": ["request_id"]}
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": v} for k, v in p.items()}, "required": req.get(n, [])}}} for n, d, p in IT_TOOLS_SPEC]


def load_tasks(p): return [json.loads(l) for l in open(p)]


if __name__ == "__main__":
    tasks = {t["id"]: t for t in load_tasks(sys.argv[1])}
    got = {r["id"]: r["actions"] for r in map(json.loads, open(sys.argv[2]))}
    s = [LiteIT(t).score_actions(got.get(i, []), LiteIT(t).gold()) for i, t in tasks.items()]
    print(f"tasks {len(s)}  mean {100*sum(s)/len(s):.1f}%  fully correct {sum(x == 1 for x in s)}/{len(s)}")
