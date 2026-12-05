# memdrift sample: does your agent remember what changed?

**Landing page:** https://alexenabled.github.io/memdrift-sample/

> **Also from here:** [long-horizon-agent-evals](https://github.com/AlexEnabled/long-horizon-agent-evals)
> — four environments where the agent runs a whole simulated work period. Claude Opus 5.5 passes 4 of
> 51 biobank week runs; Sonnet 5.5 passes 0 of 2 dispatch weeks through a briefing layer and 2 of 2
> without it. Free runnable samples, and `bash verify.sh` reproduces the fairness controls in under a
> minute. Results: <https://alexenabled.github.io/long-horizon-agent-evals/>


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

## Leaderboard (this sample, run with `run_eval.py`)

| model | support-queue | contract-terms | fpa-forecast | ledger-5e | fully solved |
|---|---|---|---|---|---|
| Claude Haiku 5.5 | 4/5 (85%) | 3/5 (75%) | 1/5 (20%) | 2/5 (53%) | **10/20** |

Small samples swing a lot: on larger runs Haiku 5.5 fully solved 1/6 support queues and 0/6
ledgers, and Sonnet 5.5 solved 0/8 support queues. Send your model's numbers and we'll add them.

## More

- **The measured results, and the packs we licence:**
  <https://alexenabled.github.io/long-horizon-agent-evals/>
- **For labs and environment vendors:** private never-published packs, exclusive licences,
  compiling your own verifiable tasks into multi-session versions, a computer-use web app clone
  and reward-integrity audits: **enabledapplications@gmail.com**
- Free interactive demo on the Prime Intellect Environments Hub:
  [`enabled/memdrift-memory-demo`](https://app.primeintellect.ai/dashboard/environments/enabled/memdrift-memory-demo)
  — these same 20 tasks as a `verifiers` environment: `prime env install enabled/memdrift-memory-demo`

Sample tasks are CC-BY-4.0. The ledger-5e tasks include material from the SRD 5.1 by Wizards of the Coast LLC, CC-BY-4.0.
