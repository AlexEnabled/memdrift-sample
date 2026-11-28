"""Forgeworks Compliance (KYC) pack runtime: frozen application queues, tools, grader. Stdlib only.
CLI grade: python kyc_runtime.py tasks.jsonl actions.jsonl   (lines: {"id": ..., "actions": [...]})"""
from __future__ import annotations
import datetime as dt, json, re, sys
D = dt.date.fromisoformat
def fmt(d): return d.isoformat()
PAGE, BASE_UBO = 10, 25.0


class LiteKYC:
    def __init__(self, t):
        self.id, self.seed, self.today, self.budget = t["id"], t["seed"], D(t["today"]), t["budget"]
        self.queue, self.posts, self.hr_initial = t["queue"], t["policy_posts"], t["hr_initial"]
        self.sanctions = [dict(e, listed=D(e["listed"]), delisted=D(e["delisted"]) if e["delisted"] else None) for e in t["sanctions"]]
        self.apps = [dict(x, date=D(x["date"]), id_expiry=D(x["id_expiry"])) for x in t["apps"]]
        self._gold = {("app", k): tuple(v) for k, v in t["gold"].items()}
        self.actions = []
    def gold(self): return self._gold
    def app(self, aid): return next(x for x in self.apps if x["id"] == aid)
    def score_actions(self, actions, gold=None):
        gold = gold or self.gold()
        per = {}
        for x in actions:
            per.setdefault(("app", x.get("app_id")), []).append(x)
        tot = 0
        for k, want in gold.items():
            got = per.get(k, [])
            if len(got) != 1:
                continue
            tot += (got[0]["type"], got[0].get("value")) == want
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


class KYCShift(Shift):
    def prompt(self):
        return ("You are the KYC onboarding analyst. Start with work_order, follow the onboarding policy exactly, take exactly one action "
                "per application (approve with a risk tier, reject with a reason, or request_info), then call finish.")

    def _step(self, name, a):
        w = self.w
        try:
            if name == "work_order":
                return f"Today is {fmt(w.today)}. Review these applications: {', '.join(w.queue)}.\nOne action per application."
            if name == "handbook":
                pg = str(a.get("page", "")).lower()
                if pg in ("onboarding", "kyc"):
                    return ("Onboarding policy (apply the first rule that fits)\n"
                            "1. The company, its representative or a beneficial owner matches an ACTIVE sanctions entry (by name or by alias) on "
                            "the application date -> reject, reason sanctions. Delisted entries no longer count.\n"
                            "2. The representative's ID document is expired on the application date -> request_info, missing id_document.\n"
                            f"3. A beneficial owner at or above the ownership threshold ({BASE_UBO:.0f}% unless the compliance bulletin changed it) "
                            "has no verified ID -> request_info, missing beneficial_owner.\n"
                            "4. Otherwise approve with risk tier high if the company's country is on the high-risk list on the application date "
                            "or any beneficial owner is a politically exposed person (PEP); otherwise tier standard.\n"
                            "The high-risk list below is the list at the start of the year; additions and removals are posted on the bulletin.")
                if pg in ("bulletin", "policy-changes", "policy"):
                    return self._paged(self._policy_posts, a.get("n"), "Compliance bulletin, oldest first")
                return "Pages: onboarding, bulletin"
            if name == "high_risk_list":
                return "High-risk countries (start of year): " + ", ".join(w.hr_initial)
            if name == "get_application":
                x = w.app(str(a["app_id"]))
                own = "; ".join(f"{o['name']} {o['share']:.0f}%" + (" (ID verified)" if o["verified"] else " (ID not verified)") +
                                (" PEP" if o["pep"] else "") for o in x["owners"])
                return (f"{x['id']} {fmt(x['date'])}: {x['company']}, country {x['country']}\nrepresentative {x['rep']}, ID document expires "
                        f"{fmt(x['id_expiry'])}\nbeneficial owners: {own}")
            if name == "sanctions_search":
                q = str(a["name"]).strip().lower()
                rows = []
                for e in w.sanctions:
                    if q == e["name"].lower() or q in (al.lower() for al in e["aliases"]):
                        rows.append(f"{e['name']} (aliases: {', '.join(e['aliases']) or 'none'}): listed {fmt(e['listed'])}"
                                    + (f", delisted {fmt(e['delisted'])}" if e["delisted"] else ", active"))
                return "\n".join(rows) if rows else f"No sanctions entry matches '{a['name']}'."
            if name in ("approve", "reject", "request_info"):
                key = {"approve": "tier", "reject": "reason", "request_info": "missing"}[name]
                w.actions.append(dict(type=name, app_id=str(a["app_id"]), value=str(a[key]).strip().lower()))
                return {"approve": "Approved.", "reject": "Rejected.", "request_info": "Information requested."}[name]
            if name == "finish":
                self.done = True
                return "Queue closed."
            return f"Unknown tool {name}."
        except (KeyError, ValueError, TypeError, StopIteration) as e:
            return f"Error: {type(e).__name__} {e}"


KYC_TOOLS_SPEC = [('work_order', "Today's applications.", {}), ('handbook', 'Read a page: onboarding, bulletin (paginated).', {'page': 'string', 'n': 'integer'}), ('high_risk_list', 'High-risk countries at the start of the year.', {}), ('get_application', 'Show an application with representative and beneficial owners.', {'app_id': 'string'}), ('sanctions_search', 'Search the sanctions list by exact name or alias.', {'name': 'string'}), ('approve', 'Approve with risk tier high or standard.', {'app_id': 'string', 'tier': 'string'}), ('reject', 'Reject: reason sanctions.', {'app_id': 'string', 'reason': 'string'}), ('request_info', 'Request information: missing id_document or beneficial_owner.', {'app_id': 'string', 'missing': 'string'}), ('finish', 'Close the queue.', {})]

def kyc_openai_tools():
    req = {"handbook": ["page"], "get_application": ["app_id"], "sanctions_search": ["name"], "approve": ["app_id", "tier"],
           "reject": ["app_id", "reason"], "request_info": ["app_id", "missing"]}
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": v} for k, v in p.items()}, "required": req.get(n, [])}}} for n, d, p in KYC_TOOLS_SPEC]


def load_tasks(p): return [json.loads(l) for l in open(p)]


if __name__ == "__main__":
    tasks = {t["id"]: t for t in load_tasks(sys.argv[1])}
    got = {r["id"]: r["actions"] for r in map(json.loads, open(sys.argv[2]))}
    s = [LiteKYC(t).score_actions(got.get(i, []), LiteKYC(t).gold()) for i, t in tasks.items()]
    print(f"tasks {len(s)}  mean {100*sum(s)/len(s):.1f}%  fully correct {sum(x == 1 for x in s)}/{len(s)}")
