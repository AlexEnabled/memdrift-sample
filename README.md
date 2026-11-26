# memdrift sample: does your agent remember what changed?

20 free tasks from **memdrift**, certified long-horizon memory environments for LLM agents.
Requirements are set, revised, scheduled for later, cancelled and contradicted by decoys across
hundreds of earlier chat sessions; the agent must act on what is in force **today**.

- **Proven solvable:** a scripted agent that sees only tool output reaches full reward within budget.
- **Certified:** five shortcut readers (stale, latest mention, ignore schedules, ignore
  cancellations, believe hypotheticals) each score at most 50% through the task's own grader.
- **Exact graders, no LLM judge.** One-file runner for any OpenAI-compatible model.

| folder | tasks | the agent must |
|---|---|---|
| support-queue | 5 | handle tickets under drifting refund, credit and routing policies (stale CRM) |
| contract-terms | 5 | report the contract terms in force after amendments and side letters |
| fpa-forecast | 5 | compute next quarter's forecast under the current planning assumptions |
| ledger-5e | 5 | D&D 5e campaign bookkeeping graded by a rules engine |

    export OPENAI_API_KEY=... OPENAI_BASE_URL=https://openrouter.ai/api/v1
    python run_eval.py support-queue --model anthropic/claude-haiku-5.5
    python support-queue/grader.py support-queue/tasks.jsonl support-queue/answers-anthropic_claude-haiku-5.5.jsonl

Reference: Claude Sonnet 5.5 fully solves 0/8 support queues; Haiku 5.5 gets 0/18 ledger characters fully right.

## More

- **Eval Pack 1:** 280 tasks across 10 sets, including coding with hidden tests and an issue-tracker
  format with seniority rules.
- **For labs and environment vendors:** private never-published packs, exclusive licences,
  compiling your own verifiable tasks into multi-session versions, a computer-use web app clone
  and reward-integrity audits: **enabledapplications@gmail.com**
- Free interactive demo on the Prime Intellect Environments Hub: `enabled/memdrift`

Sample tasks are CC-BY-4.0. The ledger-5e tasks include material from the SRD 5.1 by Wizards of the Coast LLC, CC-BY-4.0.
