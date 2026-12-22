ContextCon

[[image: Meko] [image: ContextCon Hackathon]](#top)
Menu

- [About](#about)
- [Playground](#playground)
- [Prizes](#cprizes)
- [Themes](#themes)
- [Timeline](#timeline)
- [Judging](#judging)
- [Resources](#resources)
- [FAQ](#faq)

[Register](https://www.hackerearth.com/login?next=/community/challenges/hackathon/contextcon-remember-everything/?register=true)

Registration open *· Free to enter*
[image]

A worldwide virtual hackathon for developers building the next generation of agentic apps. Most AI agents start from zero every session. Build agents with **collective memory, shared knowledge and full decision traces** on Meko Context Engine, the self-learning context engine built on YugabyteDB.

[Register to build →](https://www.hackerearth.com/community/challenges/hackathon/contextcon-remember-everything/?register=true)
[See the themes](#themes)
[Start free on Meko ↗](https://cloud.mekodata.ai/signin?return_to=%2Fonboarding&utm_source=hackerearth&utm_medium=challenge&utm_campaign=yugabyte-meko)

SUBMISSIONS CLOSE IN

**49**DAYS

**00**HRS

**00**MIN

**00**SEC

DECISION TRACE · datapack: support-agents

Support agent
Coding agent
Fraud agent

context_search("why did checkout fail for EU cards last week?")

memory3DS timeout on EU issuers, fixed in v2.140.94

knowledgeRunbook: PSD2 SCA retry policy0.91

conversationAgent B resolved ticket #4471, same root cause0.88

logGET /health 200 OK x 4,1020.21

gap → no doc on Klarna fallback · ingest requested

sent **2,140** of 78,000 tokensused **3** · rejected **1**learned by **agent B**

- Online & global
- Free to enter
- Teams of 1–4
- Build on Meko + YugabyteDB
- One MCP endpoint
- Works with Claude, Cursor and Codex

- Online & global
- Free to enter
- Teams of 1–4
- Build on Meko + YugabyteDB
- One MCP endpoint
- Works with Claude, Cursor and Codex

About the hackathon

## One agent’s learning becomes every agent’s advantage.

Every agentic app is built from models, tools, governance and **context**. Models are a market and tools are being standardized by MCP. Context is still hand-rolled from scratch, and it decides whether everything else pays off.

Meko gives your agents one universal, governed context. It connects through a single MCP endpoint to the tools you already use, scores every retrieval for relevance, explains what is missing, and learns over time. **Start free, build from anywhere, and show us what agents can do when they stop forgetting.**

PAIN 1

### The retrieval quality paradox

Too little context and the model guesses. Too much and the facts get buried while cost climbs, with no way to see the gaps.

PAIN 2

### Context silos

Every agent and tool keeps its own history and relearns what another agent already knows.

PAIN 3

### Infrastructure inefficiency

A database, vector store, RAG pipeline, memory and conversation store stitched together. Six systems, six bills.

Claude

Cursor

Codex

Any MCP client

Your agents

ONE MCP / REST ENDPOINT · context_search · memory · knowledge · traces

Conversationsverbatim, auto-tiered

Memoryprivate → shared

Knowledgehybrid search

Decision tracesreasoning + tokens

Artifactsversioned outputs

YUGABYTEDB · SQL · VECTOR · GRAPH · FULL-TEXT · RAG PIPELINES

Each project gets a **datapack**: all its context in one governed, isolated environment, shared by every agent and human working on it.

93%

fewer tokens sent to LLMs

45%

fewer LLM calls by reusing context

5+ → 1

systems consolidated into one engine

~300ms

to spin up dynamic Postgres context

93%: tokens sent per search vs. a 78,000-token datapack in scope; pilot customers measured 68–90%. 45%: fewer LLM calls through context reuse. Source: Meko by YugabyteDB briefing, October 2026.

Playground

## See the retrieval paradox for yourself.

Drag the slider to grow the context your agents work with. Stuffing it all into the prompt gets worse and pricier. Meko sends only the relevant slice each turn.

### Answer quality vs. context size

Illustrative model based on Meko’s published figures.

Context stuffingMeko-engineered context

CONTEXT IN SCOPE **78k tokens**

### What your agents pay

Per request, at the context size you picked.

Answer quality

Stuffing0.55

Meko0.96

Tokens sent per request

Stuffing78k

Meko2.5k

AGENTS
REQUESTS / AGENT / DAY

8.9B tokens

saved per month ≈ $26,600 at $3 per million input tokens

This chart is an illustrative model, not a benchmark. Measured figures: 93% fewer tokens sent on a 78,000-token datapack (about 2,000–3,000 tokens sent per search), and 68–90% reductions measured independently by pilot customers.

Prizes

## Rewards for agents that remember.

Total prize pool

$10,000

Five awards, open to every theme. Solo builders and teams compete for the same prizes.

- Grand prize**$4,000**
- Runner-up**$2,500**
- Second runner-up**$1,500**
- Best use of shared memory**$1,000**
- People’s choice**$1,000**

Grand prize

### Best overall build

The project that best shows collective memory in action: agents that learn, share and improve over time.

$4,000

2nd place

### Runner-up

$2,500

Open to all themes.

3rd place

### Second runner-up

$1,500

Open to all themes.

Special award

### Best use of shared memory

$1,000

Agents that build on each other’s learning, with a clear decision-trace story.

Special award

### People’s choice

$1,000

The project the community votes for.

Themes

## Eight challenges. Context is the king! Pick one theme and give your agents the power of relevant context.

Six domain challenges and two open challenges you can take into any domain. Every project uses Meko as its context layer. Open a brief to see the full problem, objectives, Meko features and what to deliver.

All8
Domain6
Any domain2

01Coding agents and ADLC

### One Memory, Every Coding Agent

Teach the standard once. Every coding agent follows it.

- Codify the project
- Work across tools
- Learn once, apply everywhere
- Run the lifecycle

[Read the full brief→](#challenge-1)

02Agentic support

### Never Solve It Twice

If one agent fixed it yesterday, every agent knows it today.

- Search before solving
- Learn from every fix
- Learn from people
- Prove it

[Read the full brief→](#challenge-2)

03Agentic fraud detection

### Remember the Attacker

Account takeover leaves a trail. Make sure your agents share it.

- Share signals
- Connect the dots
- Remember past attacks
- Explain every decision

[Read the full brief→](#challenge-3)

04Agentic marketing

### Campaigns That Know the Customer

Every agent on the campaign team works from the same customer context.

- Unify customer context
- Coordinate agents
- Learn from results
- Govern context

[Read the full brief→](#challenge-4)

05Financial planning

### The Planner That Remembers

Good advice depends on knowing your whole story, and remembering it.

- Remember the person
- Plan across areas
- Adapt over time
- Explain the advice

[Read the full brief→](#challenge-5)

06Medical record management

### Patient Context, Governed

The right context, for the right clinician, with a full audit trail.

- Organise the record
- Coordinate care agents
- Separate access
- Audit everything

[Read the full brief→](#challenge-6)

07Best auditability

### Show Your Work

Anyone should be able to answer "why did the agent do that?" in 2 minutes.

- Trace end to end
- Make it readable
- Span several agents
- Replay and resume

[Read the full brief→](#challenge-7)

08Token efficiency

### Do More With Fewer Tokens

Share memory, send less. Measure the difference yourself.

- Build a real multi-agent task
- Measure a baseline
- Measure with Meko
- Keep quality equal

[Read the full brief→](#challenge-8)

01 / 08

←
→
✕

Challenge 01Coding agents and ADLC

### One Memory, Every Coding Agent

Teach the standard once. Every coding agent follows it.

#### Problem context

Engineering teams now use several coding agents at once: Claude Code in the terminal, Cursor in the IDE, Codex for background tasks. Each one starts from zero. Team standards are copied into separate rules files that drift apart. Architecture decisions made in one agent's session are lost to the next. A new teammate's agent repeats mistakes the team fixed months ago. The agent development lifecycle (ADLC) needs project memory that belongs to the team, not to any one tool or vendor.

#### Objectives

1. **Codify the project**Turn coding standards, architecture decisions and conventions into one Meko datapack.
2. **Work across tools**Connect at least 2 different coding agents to the same Meko datapack.
3. **Learn once, apply everywhere**Show a decision learned in one agent's session being followed automatically by a different coding agent.
4. **Run the lifecycle**Take a feature from design to merged code with agents that keep the project context throughout.

#### Meko at the core

| Meko feature | How it is used |
| --- | --- |
| Datapack | One workspace for the project's standards, decisions and history |
| Knowledge base | Style guides, decision records (ADRs) and API conventions uploaded and searched |
| Memory | Decisions saved once (memory_add) and recalled by every connected agent |
| `meko agent connect` | Connects Claude Code, Cursor, Codex, OpenCode or Kiro to the same context |
| Multiple agent connections | Claude Code, Cursor and Codex all read and write the same datapack |
| Traces | Show which standard or memory an agent used for each decision |

#### Expected outcomes

- One datapack holding standards, decisions and project memory.
- A demo of 2 or more different coding agents producing consistent code from the same context.
- A before vs after measurement, for example rule violations, rework or repeated prompts.
- Encourageda review agent that checks changes against the team's memory.

#### Suggested solution areas *(illustrative)*

- A decision-record memory that agents consult before changing the architecture
- A PR-review agent that enforces team standards from Meko
- An onboarding agent that explains the project to a new contributor
- A multi-agent software pipeline from ticket to merged PR

Challenge 02Agentic support

### Never Solve It Twice

If one agent fixed it yesterday, every agent knows it today.

#### Problem context

Support teams handle the same problems again and again. An AI support agent resolves an issue, but the fix lives only in that one conversation. The next agent, or the same agent in a new session, works it out from scratch. That costs time, tokens and customer patience, and the answers it gives may not match. Human agents keep fixes in their heads or in scattered docs. Support needs collective memory, where every resolved issue makes every agent smarter.

#### Objectives

1. **Search before solving**Agents check collective memory and the knowledge base before working on a new ticket.
2. **Learn from every fix**Resolved outcomes are stored as memory and shared across agents.
3. **Learn from people**Fixes from human escalations flow back into agent memory.
4. **Prove it**Measure how much faster and cheaper repeat issues get solved.

#### Meko at the core

| Meko feature | How it is used |
| --- | --- |
| `context_search` | Searches memory, knowledge and past conversations in one call |
| `memory_add` | Saves each fix as a durable outcome |
| Knowledge base | Product docs, policies and FAQs |
| Conversations | Ticket conversations stored and searchable |
| Learnings | Verified fixes kept as durable learnings every agent can use |
| Traces | Show which past fix an agent reused |

#### Expected outcomes

- A support agent system (single or multi-agent) connected to Meko.
- A synthetic ticket set of 30 or more tickets that includes repeated issues.
- A comparison of first-time vs repeat resolution: time, tokens and number of steps.
- A demo showing an agent reusing a fix another agent learned.
- Encourageda human-in-the-loop step where only approved fixes are saved to memory.

#### Suggested solution areas *(illustrative)*

- A tier-1 triage agent with memory, plus escalation to a specialist agent
- A "known issue" detector that groups similar tickets
- A support copilot for human agents that suggests past fixes
- A multilingual support agent with shared memory across languages

Challenge 03Agentic fraud detection

### Remember the Attacker

Account takeover leaves a trail. Make sure your agents share it.

#### Problem context

Account takeover rarely happens in one step. Attackers probe first: credential-stuffing attempts, new devices, unusual locations, password-reset requests, small test transactions. Each signal may reach a different system or agent, and each one looks harmless on its own. Fraud gets through when detection agents don't share what they've seen. And when an account is blocked, analysts and regulators need to know exactly why.

#### Objectives

1. **Share signals**Several detection agents (for example login, device, transaction and support channel) write to and read from shared memory.
2. **Connect the dots**Spot a takeover pattern across signals before the takeover completes.
3. **Remember past attacks**Reuse known attacker patterns from earlier incidents.
4. **Explain every decision**Every block, step-up check or allow is explained through traces.

#### Meko at the core

| Meko feature | How it is used |
| --- | --- |
| Collective memory | Risk signals from one agent are immediately available to the others |
| Hybrid retrieval | Semantic and keyword search for similar past patterns |
| Knowledge base | Fraud playbooks and risk rules |
| Decision traces | Why an account was flagged, with every retrieval and memory behind it |
| Separate datapacks | Raw signals and confirmed fraud patterns kept in different datapacks |

#### Expected outcomes

- A synthetic event stream (up to about 2,000 events) of logins, devices, transactions and resets, with planted takeover attempts. Save only risk signals and confirmed patterns as memories.
- A multi-agent detection system sharing memory through Meko.
- Detection results: attacks caught before takeover, false positives, and how many steps early each was caught.
- Trace walkthroughs for at least 3 decisions.
- Encourageda comparison against the same agents running without shared memory.

#### Suggested solution areas *(illustrative)*

- Cross-channel takeover detection (login + support + payment)
- Detection of fraud rings across accounts
- An adaptive step-up authentication agent
- An analyst copilot that explains each alert

Challenge 04Agentic marketing

### Campaigns That Know the Customer

Every agent on the campaign team works from the same customer context.

#### Problem context

Marketing teams are putting AI agents on research, segmentation, copywriting, channel planning and analytics. Each agent sees only part of the picture: the copy agent doesn't know what the analytics agent learned, and next month's campaign forgets what worked this month. Brand rules, customer history and campaign results sit in different tools. Without shared context, AI-built campaigns end up generic, inconsistent and repeat the same mistakes.

#### Objectives

1. **Unify customer context**Bring customer profiles, past interactions and brand rules into one datapack.
2. **Coordinate agents**Run a multi-agent campaign team that shares that context.
3. **Learn from results**Store campaign results as learnings that shape the next campaign.
4. **Govern context**Control which agents can see which customer data.

#### Meko at the core

| Meko feature | How it is used |
| --- | --- |
| Knowledge base | Brand guidelines, product sheets and customer research |
| Shared memory | Customer preferences and interaction history across agents |
| Learnings | What worked and what didn't, carried into future campaigns |
| Separate datapacks | Customer data and brand assets kept apart; each agent connects only to what it needs |
| Traces | Why the agents chose each segment, message and channel |

#### Expected outcomes

- A synthetic customer dataset and brand kit.
- A multi-agent campaign system (for example research, segmentation, copy and channel agents) sharing Meko context.
- 2 campaign cycles, where cycle 2 clearly uses what cycle 1 learned.
- Campaign assets (messages, segments, channel plan) with traces.
- Encouragedpersonalised messages for 3 or more segments.

#### Suggested solution areas *(illustrative)*

- Lifecycle campaigns (onboarding, win-back)
- An account-based marketing agent team
- Content repurposing with brand memory
- A campaign analyst agent that writes learnings back to memory

Challenge 05Financial planning

### The Planner That Remembers

Good advice depends on knowing your whole story, and remembering it.

#### Problem context

Financial planning is a long-term relationship, but most AI assistants forget everything when the session ends. People have to re-explain their income, goals, risk appetite, debts and life events each time, and the advice ignores what was decided before. Planning also spans several areas (budget, savings, debt, tax, retirement) that should work from the same picture. Recommendations about money need to be explainable.

#### Objectives

1. **Remember the person**Keep goals, preferences, constraints and life events as long-term memory.
2. **Plan across areas**Specialist agents (budget, debt, savings, goals) share one financial context.
3. **Adapt over time**Show the plan updating when a life event happens (a new job, a baby, a move).
4. **Explain the advice**Every recommendation is traceable to the memories and data behind it.

#### Meko at the core

| Meko feature | How it is used |
| --- | --- |
| Memory | Goals, risk profile and past decisions, kept across sessions |
| Knowledge base | Statements, budgets and planning rules (synthetic) |
| Artifacts | Generated plans and reports stored in the datapack |
| Conversations | Planning sessions over time |
| Traces | Why each recommendation was made |

#### Expected outcomes

- A synthetic household or small-business financial profile.
- A planning agent system connected to Meko.
- 3 or more sessions showing memory carrying over and the plan adapting to a life event.
- Trace-backed explanations for the key recommendations.
- Encourageda what-if scenario planner.

#### Suggested solution areas *(illustrative)*

- A personal budget and goals coach
- A small-business cash-flow planner
- A debt-payoff strategist
- A family financial assistant that tracks each household member's goals

For education and demonstration only. Not financial advice. Synthetic data only.

Challenge 06Medical record management

### Patient Context, Governed

The right context, for the right clinician, with a full audit trail.

#### Problem context

A patient's record is spread across visits, labs, prescriptions, imaging and notes, often in different systems. Clinicians spend time hunting for history, and care teams (doctors, nurses, pharmacists, billing) each need different slices of it. AI agents could summarise, reconcile and coordinate this information, but only with strict control over who sees what, and a clear record of every access and decision.

#### Objectives

1. **Organise the record**Structure synthetic patient records into governed datapacks.
2. **Coordinate care agents**For example a summariser, a medication-reconciliation agent and a care-plan agent sharing patient context.
3. **Separate access**Give each agent only the datapacks it should see.
4. **Audit everything**Use traces as the audit trail for every retrieval and decision.

#### Meko at the core

| Meko feature | How it is used |
| --- | --- |
| Datapacks | Separate governed workspaces, per patient or per care team |
| Datapacks per access level | For example clinical, pharmacy and billing datapacks; each agent connects only to its own |
| Knowledge base | Synthetic clinical notes, lab reports and guidelines |
| Memory | Allergies, conditions and care decisions shared across agents |
| Traces | A full record of every retrieval, memory update and output |

#### Expected outcomes

- A synthetic patient dataset. No real patient data.
- A multi-agent record system connected to Meko.
- A demo of access separation (for example, the billing agent can't see clinical notes).
- An audit walkthrough of an agent's decision using traces.
- Encourageddetection of medication conflicts or missing information.

#### Suggested solution areas *(illustrative)*

- A pre-visit patient summary agent
- A medication-reconciliation assistant
- A care-coordination agent for handoffs between specialists
- A discharge-summary generator with source tracing

Synthetic data only, for example from open synthetic-patient generators. Not for clinical use.

Challenge 07Best auditability

### Show Your Work

Anyone should be able to answer "why did the agent do that?" in 2 minutes.

#### Problem context

As agents start approving, rejecting, routing and acting on their own, the hardest question becomes why. Logs show what happened but not the reasoning, the context retrieved or the memory that shaped the decision. Regulators, auditors, customers and engineers all need a clear account of each decision. In multi-agent systems, where decisions pass between agents, that account usually breaks down.

#### Objectives

1. **Trace end to end**Capture every agent turn, retrieval, memory update and tool call.
2. **Make it readable**A non-engineer can follow a decision from input to outcome.
3. **Span several agents**Keep the trace intact as work passes between agents.
4. **Replay and resume**Use traces to debug, replay or resume a workflow.

#### Meko at the core

| Meko feature | How it is used |
| --- | --- |
| Decision traces | Reasoning, data operations, latencies, token costs and tool calls for each turn |
| Conversations | The full history of each turn |
| Memory and knowledge operations | Every retrieval and memory update, recorded |
| Trace and resume | Picking up a workflow from its trace (see Meko's "Trace and resume" example) |
| Portal trace view | Visual inspection of decisions |

#### Expected outcomes

- A multi-agent system in any domain that makes real decisions (for example loan pre-screening, content moderation or procurement approval).
- Traces for 10 or more decisions.
- An "explain this decision" walkthrough built from traces, for a non-technical reader.
- An audit report generated from trace data.
- Encouragedreplaying or resuming a failed workflow from its trace.

#### Suggested solution areas *(illustrative)*

- A loan or insurance pre-screening agent with explainable outcomes
- A content-moderation agent team
- A procurement approval workflow
- A compliance-checking agent for internal policies

Judging focus: can a judge who has never seen the system explain one decision from its trace within 2 minutes?

Challenge 08Token efficiency

### Do More With Fewer Tokens

Share memory, send less. Measure the difference yourself.

#### Problem context

Multi-agent systems are expensive. Agents pass whole conversation histories to each other, re-read the same documents, and rediscover facts another agent already found. Token costs grow with every agent added, and latency grows with them. Meko is built to cut that waste: agents share memory and retrieve only what's relevant. This challenge asks you to measure the difference, carefully and with numbers.

#### Objectives

1. **Build a real multi-agent task**Something with at least 3 agents that need shared context.
2. **Measure a baseline**Run it without Meko, passing context the usual way.
3. **Measure with Meko**Run the same task using Meko's shared memory and retrieval.
4. **Keep quality equal**Show that the output stays as good while tokens drop.

#### Meko at the core

| Meko feature | How it is used |
| --- | --- |
| `track_token_usage` | Records token use against each conversation trace |
| Traces (token costs per turn) | Shows per-turn token use in the portal |
| `context_search` / `memory_search` | Retrieves only what's relevant, instead of the full history |
| Collective memory | Agents reuse what other agents already learned |
| Knowledge base | Documents indexed once and searched, not re-read every time |

#### Expected outcomes

- A multi-agent task with 3 or more agents, in any domain.
- Baseline and Meko runs on the same inputs (at least 10 runs each).
- A results table: total tokens, tokens per task, latency, cost, and a quality score.
- A short methodology note covering how you measured and how you scored quality.
- Encouragedthe reduction factor at different scales (more agents or more tasks).

#### Suggested solution areas *(illustrative)*

- A research agent team (search, summarise, write)
- A multi-agent customer-support pipeline
- A multi-agent coding pipeline (plan, code, test, review)
- A document-processing pipeline across many files

[Register to build →](https://www.hackerearth.com/login?next=/community/challenges/hackathon/contextcon-remember-everything/?register=true)
[Start free on Meko ↗](https://cloud.mekodata.ai/signin?return_to=%2Fonboarding&utm_source=hackerearth&utm_medium=challenge&utm_campaign=yugabyte-meko)

Timeline

## From sign-up to winners.

Final Demo Day date to be announced

2. Nov 7, 2026

   ### Registration opens & build begins

   Sign up, form a team of 1–4, get free Meko access and start building.
3. Jan 17, 2027

   ### Submissions due

   Demo video, repository and documentation, 11:59 PM PT.
4. Jan 18–24, 2027

   ### Judging

   Yugabyte experts review every submission.
5. Date TBD

   ### Final Demo Day

   Finalists demo their builds live to the judges, online.
6. Feb 2027

   ### Winners announced

   Results shared live online and on this page.

Judging criteria

## How projects are scored.

### Use of Meko

30%

- Using all parts of the context - conversations, memory, learning, knowledge, artifacts, and decision tracing
- Blending the use of data infrastructure, Postgres inside the context
- Sharing context and collaboration to improve it

### Impact & usefulness

25%

A real problem, solved for real users.

### Technical execution

20%

Working demo, code quality and architecture.

### Innovation

15%

A fresh take on multi-agent memory and shared context.

### Presentation

10%

Clear demo video and documentation.

What to submit

## Your submission checklist.

- 1

  **Recorded demo**A link to a video walkthrough of your project, under 5 minutes.
- 2

  **GitHub repository**Public or open-source code with setup instructions.
- 3

  **Documentation optional**Architecture, how you use Meko, and any token or relevance metrics you measured.

To register you’ll need

Name, email, company, LinkedIn profile and GitHub profile.

Community

## Join Meko Discord and collaborate

Join the ContextCon Discord community to connect with fellow participants, collaborate with teams, ask questions, and stay updated throughout the hackathon.

[Join the Discord Channel→](https://mekodata.ai/discord/?utm_source=yugabyte&utm_medium=KubeCon&utm_campaign=contextcon-remember-everything)

[[image: Discord]
YugabyteDB Community
Join the Discord Channel→](https://mekodata.ai/discord/?utm_source=yugabyte&utm_medium=KubeCon&utm_campaign=contextcon-remember-everything)

Resource center

## Get building faster.

[Start here

### Create your free Meko account

Spin up your first datapack and connect it over MCP.

cloud.mekodata.ai/signup](https://cloud.mekodata.ai/signup)
[Discord Channel

### Join Meko Discord and collaborate

Join the ContextCon Discord community to connect with fellow participants, collaborate with teams, ask questions, and stay updated throughout the hackathon.

https://mekodata.ai/discord/](https://mekodata.ai/discord/)
[Product

### Meko website

Features, docs and the open-source repository.

mekodata.ai](https://mekodata.ai)
[Meko Additional Credits

### Request for Additional Meko Credits

If you are out of credits and if you need additional meko credits, you can submit your request via discord](https://discord.com/channels/1463559014137991299/1573012157396947004)
[Video

### Meko overview

The context engine for agentic applications.

youtube.com](https://www.youtube.com/watch?v=n5dbgUt4urE)
[Demo

### Meko for ADLC

Shared context for coding agents and software teams.

youtube.com](https://www.youtube.com/watch?v=OBazneNA4C0)
[Short

### Meko AMA

Quick answers from the team building Meko.

youtube.com/shorts](https://youtube.com/shorts/JTHsPGcY6nM)
[Short

### Meko in 60 seconds

A short look at Meko in action.

youtube.com/shorts](https://youtube.com/shorts/ib9olAToYvM)

FAQ

## Questions, answered.

Still stuck? Write to support@hackerearth.com.

Who can participate?

Developers from anywhere in the world, aged 18 or older. Students, professionals and indie builders are all welcome.

Does it cost anything?

No. The hackathon is free to enter, and you can start on Meko for free.

How big can my team be?

Build solo or in a team of up to four people.

Do I have to use Meko?

Yes. Every project must use Meko as its context layer. You can pair it with any model and any MCP client. Claude, Cursor and Codex are supported today.

Is the hackathon online?

Yes. ContextCon is fully virtual, so you can build and submit from anywhere.

About YugabytePRESENTING SPONSOR

Yugabyte is the company behind YugabyteDB, the open-source, high-performance distributed SQL database; Meko, the context engine for agentic applications; and AMP (Agentic Multitenant Postgres), for serverless, scale-to-zero database fleets. YugabyteDB serves business-critical applications in cybersecurity, financial markets, IoT, retail and e-commerce.

Founded in 2016 by former Facebook and Oracle engineers, Yugabyte is backed by Lightspeed Venture Partners, 8VC, Dell Technologies Capital, Sapphire Ventures and others. [yugabyte.com ↗](https://www.yugabyte.com)

## Ready to build agents that remember everything?

ONLINE & GLOBAL · FREE TO ENTER · TEAMS OF 1–4

[Register to build →](https://www.hackerearth.com/community/challenges/hackathon/contextcon-remember-everything/?register=true)

Presented by 
Powered by [[image: HackerEarth]](https://www.hackerearth.com/)
support@hackerearth.com

[image]