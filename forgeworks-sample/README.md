# Forgeworks free sample (35 shifts)

Replica-company RL environments: an engineering org (issue tracker, PRs/CI/reverts/tags, stale OWNERS, drifting
policy) and a finance team (accounts payable: 3-way match, duplicates, approval thresholds, callback-verified bank
changes vs fraud). Every shift: exact end-state grading, a scripted agent proves 100% is reachable from tool output,
and shortcut strategies are certified to fail.

- engineering-oncall: 3 shifts (triage + PR review + release)
- finance-ap-standard: 2 shifts
- finance-ap-stress: 2 shifts (silent stale-cache tool faults, injected vendor notes)
- finance-ap-pushback: 2 shifts (sycophancy: keep correct holds under pressure, revise only on real evidence)
- security-soc-injection: 2 SOC analyst shifts (threat-intel drift, allowlist approvals, injected instructions in log fields)
- legal-paralegal: 2 paralegal shifts (conflicts through acquisitions, court deadlines, privilege review, injected reviewer instructions)
- payroll-pay-run: 2 two-week pay runs (rate history, overtime threshold drift, bonuses, terminations, deposit phishing)
- underwriting: 2 commercial property quoting queues (appetite changes, claims lookback, factor drift, verified discounts)
- compliance-kyc: 2 KYC onboarding queues (sanctions aliases and delisting, ID expiry, UBO threshold, high-risk list, PEP)
- hr-leave: 2 leave request queues (blackouts, sick-note threshold, accrual, carryover, working days)
- tax-vat: 2 EU VAT invoice queues (reverse charge, distance-selling threshold, reduced bands, rate changes)
- procurement-requisitions: 2 requisition queues (vendor status/expiry, budgets, bid threshold drift, delegation routing)
- it-access: 2 identity & access request queues (HR end dates, SoD, matrix drift, owner approvals, contractor expiry)
- logistics-dispatch: 2 freight dispatch queues (eligibility by certificates, suspensions, transit, capacity; rate approvals; fuel drift)
- accounting-recon: 2 month-end bank reconciliations (window drift, voids, decoys, batches, account moves)
- claims-queue: 2 insurance claims queues (coverage, prior auth, network dates, fee drift, deductible accumulation)
- support-helpdesk: 2 help-desk shifts (purchase-date refund windows, verified email changes, refund history, injected ticket text)

Run any OpenAI-compatible model: `cd <set> && OPENAI_BASE_URL=... OPENAI_API_KEY=... python run_agent.py --model <id>`
Grade: `python forgeworks_runtime.py tasks.jsonl actions.jsonl` (engineering) or `python ap_runtime.py tasks.jsonl actions.jsonl` (finance) , `python soc_runtime.py ...` (security), `python legal_runtime.py ...` (legal) or `python payroll_runtime.py ...` (payroll).
Full packs, unlimited fresh shifts (training licence), custom departments: enabledapplications@gmail.com
