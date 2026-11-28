"""Forgeworks Claims pack runtime: frozen claim queues, tools, grader. Stdlib only.
CLI grade: python claims_runtime.py tasks.jsonl actions.jsonl   (lines: {"id": ..., "actions": [...]})"""
from __future__ import annotations
import datetime as dt, json, re, sys
D = dt.date.fromisoformat
def fmt(d): return d.isoformat()
PAGE, PROCS, OON_RATE, COINS = 10, {'99213': ('office visit', 120.0, False), '80053': ('metabolic panel', 45.0, False), '71046': ('chest x-ray', 95.0, False), '70553': ('brain MRI', 1450.0, True), '29881': ('knee arthroscopy', 4200.0, True), '93306': ('echocardiogram', 780.0, True), '97110': ('physical therapy', 85.0, False), '45378': ('colonoscopy', 1100.0, True)}, 0.5, 0.2


class LiteClaims:
    def __init__(self, t):
        self.id, self.seed, self.today, self.budget = t["id"], t["seed"], D(t["today"]), t["budget"]
        self.queue, self.posts = t["queue"], t["policy_posts"]
        self.members = {k: dict(v, start=D(v["start"]), end=D(v["end"]) if v["end"] else None) for k, v in t["members"].items()}
        self.providers = {k: dict(v, start=D(v["start"]), end=D(v["end"]) if v["end"] else None) for k, v in t["providers"].items()}
        self.auths = [dict(x, **{"from": D(x["from"]), "to": D(x["to"])}) for x in t["auths"]]
        self.history = [dict(h, served=D(h["served"])) for h in t["history"]]
        self.claims = [dict(c, served=D(c["served"])) for c in t["claims"]]
        self._gold = {("cl", k): tuple(v) for k, v in t["gold"].items()}
        self.actions = []
    def gold(self): return self._gold
    def claim(self, cid): return next(c for c in self.claims if c["id"] == cid)
    def score_actions(self, actions, gold=None):
        gold = gold or self.gold()
        per = {}
        for a in actions:
            per.setdefault(("cl", a.get("claim_id")), []).append(a)
        tot = 0
        for k, want in gold.items():
            got = per.get(k, [])
            if len(got) != 1:
                continue
            a = got[0]
            if want[0] == "pay":
                try:
                    tot += a["type"] == "pay" and abs(float(a.get("value")) - float(want[1])) < 0.005
                except (TypeError, ValueError):
                    pass
            else:
                tot += (a["type"], a.get("value")) == want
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


class ClaimsShift(Shift):
    def prompt(self):
        return ("You are the claims processor. Start with work_order, follow the claims manual exactly, process the queue IN ORDER, "
                "take exactly one action per claim (pay the exact plan amount, or deny with a reason), then call finish.")

    def _step(self, name, a):
        w = self.w
        try:
            if name == "work_order":
                return f"Today is {fmt(w.today)}. Process these claims in this order: {', '.join(w.queue)}.\nOne action per claim."
            if name == "handbook":
                pg = str(a.get("page", "")).lower()
                if pg in ("claims", "manual"):
                    return ("Claims manual (apply the first rule that fits)\n"
                            "1. Same member, provider, procedure and service date as a claim already paid -> deny, reason duplicate.\n"
                            "2. The member was not covered on the service date -> deny, reason not_eligible.\n"
                            "3. The procedure requires prior authorization and no APPROVED authorization covers the service date "
                            "-> deny, reason no_prior_auth. Pending or denied requests do not count.\n"
                            "4. Otherwise pay the plan's share, to the cent:\n"
                            "   - allowed amount = the fee schedule price on the service date (the policy-changes page may have changed it);\n"
                            f"   - provider out of network on the service date: the plan pays {int(OON_RATE * 100)}% of the allowed amount, no deductible;\n"
                            "   - in network: the member first pays what is left of the annual deductible, then "
                            f"{int(COINS * 100)}% coinsurance on the rest; the plan pays the remainder. The deductible used by earlier "
                            "claims in this queue counts, so process the queue in order.\n"
                            "Network status comes from the provider's participation dates, not from the printed directory.")
                if pg in ("policy-changes", "policy"):
                    return self._paged(self._policy_posts, a.get("n"), "Fee schedule changes, oldest first")
                return "Pages: claims, policy-changes"
            if name == "fee_schedule":
                rows = [f"{c}: {d} {p:.2f}" + (" (prior authorization required)" if pa else "") for c, (d, p, pa) in sorted(PROCS.items())]
                return "Base fee schedule\n" + "\n".join(rows)
            if name == "get_claim":
                c = w.claim(str(a["claim_id"]))
                return (f"{c['id']} member {c['member']} provider {c['provider']}\nprocedure {c['code']} on {fmt(c['served'])}\n"
                        f"billed {c['billed']:.2f}")
            if name == "get_member":
                m = w.members[str(a["member_id"])]
                return (f"{m['id']} {m['name']}\ncoverage from {fmt(m['start'])}" + (f" to {fmt(m['end'])}" if m["end"] else ", active") +
                        f"\nannual deductible {m['deductible']:.2f}, met before this queue {m['met']:.2f}")
            if name == "get_provider":
                p = w.providers[str(a["provider_id"])]
                return (f"{p['id']} {p['name']}\nprinted directory: {'in network' if p['listed'] else 'not listed'}\n"
                        f"network participation from {fmt(p['start'])}" + (f" to {fmt(p['end'])}" if p["end"] else ", ongoing"))
            if name == "prior_auths":
                mid = str(a["member_id"])
                rows = [f"{x['code']}: {x['status']}, valid {fmt(x['from'])} to {fmt(x['to'])}" for x in w.auths if x["member"] == mid]
                return f"Prior authorizations for {mid}\n" + ("\n".join(rows) if rows else "(none)")
            if name == "claim_history":
                mid = str(a["member_id"])
                rows = [f"{h['claim']}: provider {h['provider']} procedure {h['code']} on {fmt(h['served'])}, paid {h['paid']:.2f}"
                        for h in w.history if h["member"] == mid]
                return f"Paid claims for {mid}\n" + ("\n".join(rows) if rows else "(none)")
            if name in ("pay", "deny"):
                key = "amount" if name == "pay" else "reason"
                v = str(a[key]).strip()
                v = f"{float(v):.2f}" if name == "pay" else v.lower()
                w.actions.append(dict(type=name, claim_id=str(a["claim_id"]), value=v))
                return "Payment approved." if name == "pay" else "Claim denied."
            if name == "finish":
                self.done = True
                return "Queue closed."
            return f"Unknown tool {name}."
        except (KeyError, ValueError, TypeError, StopIteration) as e:
            return f"Error: {type(e).__name__} {e}"


CLAIMS_TOOLS_SPEC = [('work_order', "Today's claims queue, in processing order.", {}), ('handbook', 'Read a page: claims, policy-changes (paginated).', {'page': 'string', 'n': 'integer'}), ('fee_schedule', 'Base fee schedule and which procedures need prior authorization.', {}), ('get_claim', 'Show a claim.', {'claim_id': 'string'}), ('get_member', 'Member coverage and deductible.', {'member_id': 'string'}), ('get_provider', 'Provider directory listing and network participation dates.', {'provider_id': 'string'}), ('prior_auths', 'Prior authorizations for a member.', {'member_id': 'string'}), ('claim_history', 'Paid claims for a member.', {'member_id': 'string'}), ('pay', "Pay a claim: the plan's amount to the cent.", {'claim_id': 'string', 'amount': 'number'}), ('deny', 'Deny a claim: reason duplicate, not_eligible or no_prior_auth.', {'claim_id': 'string', 'reason': 'string'}), ('finish', 'Close the queue.', {})]

def claims_openai_tools():
    req = {"handbook": ["page"], "get_claim": ["claim_id"], "get_member": ["member_id"], "get_provider": ["provider_id"],
           "prior_auths": ["member_id"], "claim_history": ["member_id"], "pay": ["claim_id", "amount"], "deny": ["claim_id", "reason"]}
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": v} for k, v in p.items()}, "required": req.get(n, [])}}} for n, d, p in CLAIMS_TOOLS_SPEC]


def load_tasks(p): return [json.loads(l) for l in open(p)]


if __name__ == "__main__":
    tasks = {t["id"]: t for t in load_tasks(sys.argv[1])}
    got = {r["id"]: r["actions"] for r in map(json.loads, open(sys.argv[2]))}
    s = [LiteClaims(t).score_actions(got.get(i, []), LiteClaims(t).gold()) for i, t in tasks.items()]
    print(f"tasks {len(s)}  mean {100*sum(s)/len(s):.1f}%  fully correct {sum(x == 1 for x in s)}/{len(s)}")
