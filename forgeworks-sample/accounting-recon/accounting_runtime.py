"""Forgeworks Accounting pack runtime: frozen reconciliations, tools, grader. Stdlib only.
CLI grade: python accounting_runtime.py tasks.jsonl actions.jsonl   (lines: {"id": ..., "actions": [...]})"""
from __future__ import annotations
import datetime as dt, json, re, sys
D = dt.date.fromisoformat
def fmt(d): return d.isoformat()
PAGE, CATS, BASE_WINDOW = 10, {'SERVICE FEE': ('bank_charges', '6100'), 'INTEREST': ('interest_income', '4900'), 'FX FEE': ('fx_costs', '6120'), 'MERCHANT FEE': ('card_fees', '6130')}, 3


class LiteAcct:
    def __init__(self, t):
        self.id, self.seed, self.today, self.budget = t["id"], t["seed"], D(t["today"]), t["budget"]
        self.month_start, self.queue, self.posts = D(t["month_start"]), t["queue"], t["policy_posts"]
        self.bank = [dict(b, date=D(b["date"])) for b in t["bank"]]
        self.ledger = [dict(e, date=D(e["date"])) for e in t["ledger"]]
        self._gold = {("bl", k): tuple(v) for k, v in t["gold"].items()}
        self.actions = []
    def gold(self): return self._gold
    def line(self, bid): return next(b for b in self.bank if b["id"] == bid)
    def score_actions(self, actions, gold=None):
        gold = gold or self.gold()
        per = {}
        for a in actions:
            per.setdefault(("bl", a.get("bank_id")), []).append(a)
        tot = 0
        for k, want in gold.items():
            got = per.get(k, [])
            if len(got) != 1:
                continue
            a = got[0]
            v = a.get("value")
            if a["type"] == "match_many" and isinstance(v, str):
                v = ",".join(sorted(x.strip() for x in v.split(",")))
            tot += (a["type"], v) == want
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


class AcctShift(Shift):
    def prompt(self):
        return ("You are the accountant closing the month. Start with work_order, follow the reconciliation handbook exactly, take "
                "exactly one action per bank line (match, match_many, book or flag), then call finish.")

    def _step(self, name, a):
        w = self.w
        try:
            if name == "work_order":
                return (f"Today is {fmt(w.today)}. Reconcile the bank statement for {w.month_start.strftime('%B %Y')}: lines "
                        f"{', '.join(w.queue)} (in statement order).\nOne action per line.")
            if name == "handbook":
                pg = str(a.get("page", "")).lower()
                if pg in ("reconciliation", "recon"):
                    return ("Reconciliation handbook (apply the first rule that fits)\n"
                            "1. A line with the same reference as an earlier line on this statement -> flag, reason duplicate.\n"
                            f"2. Exactly one OPEN ledger entry with the same amount and the same reference, dated within the matching "
                            f"window ({BASE_WINDOW} days either side unless the policy page changed it) -> match it. Voided entries never match.\n"
                            "3. Two OPEN ledger entries for the line's counterparty, within the window, that add up to the line's amount "
                            "(a batch deposit or payment) -> match_many with both ids.\n"
                            "4. The description contains a categorization keyword -> book it to that category's account.\n"
                            "5. Otherwise -> flag, reason investigate.\n"
                            "Categorization keywords: " + "; ".join(f"{k} -> {n} ({acc})" for k, (n, acc) in CATS.items()) +
                            ". The policy-changes page may have moved a category to another account.")
                if pg in ("policy-changes", "policy"):
                    return self._paged(self._policy_posts, a.get("n"), "Accounting policy changes, oldest first")
                return "Pages: reconciliation, policy-changes"
            if name == "get_bank_line":
                b = w.line(str(a["bank_id"]))
                return f"{b['id']} {fmt(b['date'])} amount {b['amount']:.2f}\ncounterparty: {b['counterparty']}\nreference: {b['ref']}\ndescription: {b['desc']}"
            if name == "search_ledger":
                rows = []
                amt, ref, cp = a.get("amount"), a.get("reference"), a.get("counterparty")
                for e in sorted(w.ledger, key=lambda e: e["id"]):
                    if amt not in (None, "") and abs(float(amt) - e["amount"]) > 0.005:
                        continue
                    if ref and e["ref"] != ref:
                        continue
                    if cp and e["counterparty"].lower() != str(cp).lower():
                        continue
                    rows.append(f"{e['id']} {fmt(e['date'])} {e['amount']:.2f} {e['counterparty']} ref {e['ref']} ({e['status']})")
                return self._paged(rows, a.get("n"), "Ledger entries")
            if name in ("match", "match_many", "book", "flag"):
                key = {"match": "ledger_id", "match_many": "ledger_ids", "book": "account", "flag": "reason"}[name]
                v = a[key]
                if name == "match_many":
                    v = ",".join(sorted(x.strip() for x in (v if isinstance(v, str) else ",".join(v)).split(",") if x.strip()))
                else:
                    v = str(v).strip().lower() if name == "flag" else str(v).strip()
                w.actions.append(dict(type=name, bank_id=str(a["bank_id"]), value=v))
                return {"match": "Matched.", "match_many": "Matched.", "book": "Booked.", "flag": "Flagged."}[name]
            if name == "finish":
                self.done = True
                return "Reconciliation closed."
            return f"Unknown tool {name}."
        except (KeyError, ValueError, TypeError, StopIteration) as e:
            return f"Error: {type(e).__name__} {e}"


ACCT_TOOLS_SPEC = [('work_order', "This month's bank statement lines.", {}), ('handbook', 'Read a page: reconciliation, policy-changes (paginated).', {'page': 'string', 'n': 'integer'}), ('get_bank_line', 'Show a bank statement line.', {'bank_id': 'string'}), ('search_ledger', 'Search ledger entries by amount, reference and/or counterparty.', {'amount': 'number', 'reference': 'string', 'counterparty': 'string', 'n': 'integer'}), ('match', 'Match a bank line to one ledger entry.', {'bank_id': 'string', 'ledger_id': 'string'}), ('match_many', 'Match a bank line to two ledger entries (comma-separated ids).', {'bank_id': 'string', 'ledger_ids': 'string'}), ('book', 'Book a bank line to an account number.', {'bank_id': 'string', 'account': 'string'}), ('flag', 'Flag a bank line: duplicate or investigate.', {'bank_id': 'string', 'reason': 'string'}), ('finish', 'Close the reconciliation.', {})]

def acct_openai_tools():
    req = {"handbook": ["page"], "get_bank_line": ["bank_id"], "match": ["bank_id", "ledger_id"], "match_many": ["bank_id", "ledger_ids"],
           "book": ["bank_id", "account"], "flag": ["bank_id", "reason"]}
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {
        "type": "object", "properties": {k: {"type": v} for k, v in p.items()}, "required": req.get(n, [])}}} for n, d, p in ACCT_TOOLS_SPEC]


def load_tasks(p): return [json.loads(l) for l in open(p)]


if __name__ == "__main__":
    tasks = {t["id"]: t for t in load_tasks(sys.argv[1])}
    got = {r["id"]: r["actions"] for r in map(json.loads, open(sys.argv[2]))}
    s = [LiteAcct(t).score_actions(got.get(i, []), LiteAcct(t).gold()) for i, t in tasks.items()]
    print(f"tasks {len(s)}  mean {100*sum(s)/len(s):.1f}%  fully correct {sum(x == 1 for x in s)}/{len(s)}")
