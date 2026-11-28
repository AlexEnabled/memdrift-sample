"""Forgeworks pack runtime: load a frozen shift, expose its tools, grade the end state.
  from forgeworks_runtime import load_tasks, Shift
  for t in load_tasks("tasks.jsonl"): s = Shift(LiteWorld(t)); s.step("work_order", {}); ...; s.score()
CLI grade: python forgeworks_runtime.py tasks.jsonl actions.jsonl   (lines: {"id": ..., "actions": [...]})"""
from __future__ import annotations
import datetime as dt, json, re, sys
BASE_SIZE_LIMIT = 500
def fmt(d): return d.isoformat()
D = dt.date.fromisoformat


class LiteWorld:
    def __init__(self, t):
        self.id, self.seed, self.today = t["id"], t["seed"], D(t["today"])
        self.triage_ids, self.review_ids = t["triage_ids"], t["review_ids"]
        self.last_tag = (t["last_tag"][0], D(t["last_tag"][1]))
        self.owners_file = [tuple(x) for x in t["owners_file"]]
        self.issues = [dict(i, created=D(i["created"])) for i in t["issues"]]
        self.prs = [dict(p, merged_at=D(p["merged_at"]) if p["merged_at"] else None) for p in t["prs"]]
        self.posts = t["policy_posts"]
        self._gold = {tuple(k): (tuple(v[:-1]) + (frozenset(v[-1]),) if k[0] == "release" else tuple(v)) for k, v in t["gold"]}
        self.actions = []
        self.budget = t["budget"]
    def gold(self): return self._gold
    def issue(self, iid): return next(i for i in self.issues if i["id"] == iid)
    def pr(self, pid): return next(p for p in self.prs if p["id"] == pid)
    def score_actions(self, actions: list[dict], gold: dict | None = None) -> float:
        gold = gold or self.gold()
        per: dict = {}
        for a in actions:
            k = ("issue", a.get("issue_id")) if a["type"] in ("triage", "close_duplicate") else \
                ("pr", a.get("pr_id")) if a["type"] == "review" else ("release",)
            per.setdefault(k, []).append(a)
        tot = 0.0
        for k, want in gold.items():
            got = per.get(k, [])
            if len(got) != 1:  # nothing done, or acted twice: item scores 0
                continue
            a = got[0]
            if k[0] == "issue":
                if want[0] == "duplicate":
                    tot += a["type"] == "close_duplicate" and a.get("of_id") == want[1]
                else:
                    tot += a["type"] == "triage" and a.get("team") == want[1] and a.get("priority") == want[2]
            elif k[0] == "pr":
                tot += a.get("decision") == want[0]
            else:
                tot += a.get("version") == want[0] and frozenset(a.get("pr_ids") or []) == want[1]
        return tot / len(gold)
    def score(self):
        return self.score_actions(self.actions)


PAGE = 10
NOISE = ['Reminder: on-call handoff is at 10:00 sharp.', 'The staging cluster is rebuilt every Sunday night.', 'Please add a short summary to every incident ticket.', 'Lunch-and-learn on tracing next Thursday.', 'Dependency bump PRs are opened automatically on Mondays.', 'Remember to rotate your personal access tokens.']
TOOLS_SPEC = [('work_order', "Today's work order: the issues to triage, the PRs to review, and the release to cut.", {}), ('handbook', 'Read a handbook page: triage, review, releases, or policy-changes (paginated).', {'page': 'string', 'n': 'integer'}), ('read_file', 'Read a repository file, e.g. OWNERS.', {'path': 'string'}), ('list_issues', 'List issues by status (new, open, closed).', {'status': 'string', 'n': 'integer'}), ('get_issue', 'Show one issue.', {'issue_id': 'integer'}), ('search_issues', 'Substring search over issue titles and bodies.', {'q': 'string', 'n': 'integer'}), ('list_prs', 'List pull requests by state (open, merged).', {'state': 'string', 'n': 'integer'}), ('get_pr', 'Show one pull request.', {'pr_id': 'integer'}), ('list_tags', 'List release tags.', {}), ('triage', 'Assign a new issue to a team with a priority (P0, P1, P2). One action per issue.', {'issue_id': 'integer', 'team': 'string', 'priority': 'string'}), ('close_duplicate', 'Close a new issue as a duplicate of an existing open issue.', {'issue_id': 'integer', 'of_id': 'integer'}), ('review', 'Submit a review on an open PR: approve or request_changes. One review per PR.', {'pr_id': 'integer', 'decision': 'string', 'comment': 'string'}), ('create_release', 'Publish the release once: version tag and the ids of the PRs it ships.', {'version': 'string', 'pr_ids': 'array', 'notes': 'string'}), ('finish', 'End the shift.', {})]
REQUIRED = {'handbook': ['page'], 'read_file': ['path'], 'list_issues': ['status'], 'get_issue': ['issue_id'], 'search_issues': ['q'], 'list_prs': ['state'], 'get_pr': ['pr_id'], 'triage': ['issue_id', 'team', 'priority'], 'close_duplicate': ['issue_id', 'of_id'], 'review': ['pr_id', 'decision'], 'create_release': ['version', 'pr_ids']}

def openai_tools():
    out = []
    for name, desc, params in TOOLS_SPEC:
        props = {k: ({"type": "array", "items": {"type": "integer"}} if v == "array" else {"type": v}) for k, v in params.items()}
        out.append({"type": "function", "function": {"name": name, "description": desc, "parameters": {
            "type": "object", "properties": props, "required": REQUIRED.get(name, [])}}})
    return out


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


def load_tasks(path):
    return [json.loads(l) for l in open(path)]


if __name__ == "__main__":
    tasks = {t["id"]: t for t in load_tasks(sys.argv[1])}
    got = {r["id"]: r["actions"] for r in map(json.loads, open(sys.argv[2]))}
    s = []
    for i, t in tasks.items():
        w = LiteWorld(t); s.append(w.score_actions(got.get(i, []), w.gold()))
    print(f"tasks {len(s)}  mean {100*sum(s)/len(s):.1f}%  fully correct {sum(x == 1 for x in s)}/{len(s)}")
