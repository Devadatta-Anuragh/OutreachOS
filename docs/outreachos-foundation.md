# OutreachOS Foundation

## Product Thesis

OutreachOS is an autonomous client-acquisition system for developers, founders, and agencies that want an AI operator doing outbound business development continuously.

The core promise is simple:

- find real buying signals before we manually search
- convert noisy internet activity into qualified leads
- generate personalized outreach based on actual context
- contact the lead on the best available channel
- track replies, follow-ups, and conversion state

This is not just lead scraping and it is not just a CRM. OutreachOS is an outbound operating system.

## What We Are Trying To Accomplish

We want to replace fragmented manual prospecting with a system that can:

- monitor public platforms for hiring or product-building intent
- understand whether a signal is worth acting on
- decide how good the opportunity is for our capabilities
- draft outreach that feels like it was written after genuine research
- send or prepare the message on the right channel
- keep a memory of every lead, action, and response
- compound learning over time

The business goal is not vanity metrics like "more scraped data." The real goal is getting qualified conversations and eventually paid work without depending fully on job boards, freelance platforms, or repetitive cold outreach.

## Product Direction

### Strategic Direction

OutreachOS should be designed as a SaaS-ready system from the beginning, even if the first operator is us.

That means the architecture and docs should assume:

- multi-workspace support later
- reusable source adapters
- reusable channel adapters
- configurable scoring and outreach policies
- strong audit history for every action

### Automation Direction

The long-term destination is full automation.

That means the product identity is not "approval software." Approval is a trust and safety stage, not the whole product.

Near term, we still phase trust carefully:

- discovery and scoring can be highly automated early
- message drafting should be automated early
- sending authority should expand channel by channel
- aggressive automation should remain explicit and configurable

## MVP Extent

The first build should prove the end-to-end loop works, not just isolated components.

The MVP should be able to:

1. ingest leads from multiple sources
2. normalize source data into one lead profile
3. score the lead using deterministic criteria plus AI context
4. generate channel-aware outreach drafts
5. allow review, edit, approve, and send or hand off
6. track delivery status, replies, and lead progression

### MVP Success

The milestone that proves the product is directionally working is:

- first real reply from a target lead

But implementation progress should not depend only on market luck. Internally, the MVP must also prove that:

- qualified leads are being surfaced consistently
- draft quality is good enough to send
- actions are traceable
- follow-up paths are possible

## Ideal Customer Profile

The system should optimize first for:

- SaaS founders showing build, launch, growth, or technical pain
- people actively hiring developers
- founders or operators posting part-time, contract, MVP, or feature work

This ICP is broader than just "startup founders" and tighter than "anyone who needs software."

## Core Workflow

The product workflow is:

`source signal -> normalized lead -> qualification -> outreach draft -> approval/send -> reply tracking -> follow-up -> conversion`

This should be the foundation of product docs, technical docs, and UI planning.

## Source Strategy

We are planning for multi-source discovery from day one.

Target sources include:

- Reddit
- LinkedIn
- X
- Product Hunt
- Indie Hackers
- other public communities where founder or hiring intent appears

The docs should explicitly acknowledge that not every source will have equal automation depth on day one. Some will support structured ingestion. Others may require browser automation or assisted/manual workflows.

## Channel Strategy

OutreachOS should be channel-agnostic.

The system should support any valid contact path we can responsibly use:

- email
- LinkedIn DM
- X DM or public reply path
- contact forms
- usernames and profile URLs for manual or assisted outreach
- future messaging channels

Every channel adapter should declare a capability level:

- automated send
- assisted send
- manual handoff

That prevents product confusion and keeps the system honest about what is actually operational.

## Qualification Principles

Lead quality should not be based on intuition alone. The docs should define a consistent rubric that scores:

- urgency
- budget confidence
- technical fit
- founder or buyer likelihood
- contactability
- channel suitability
- signal freshness

This gives us deterministic behavior before adding more adaptive AI reasoning.

## Key Gaps In The Current PRD

The PRD is strong on vision, but still leaves a few implementation-critical gaps:

- source feasibility is not separated from ideal feature scope
- contact acquisition rules are not defined clearly enough
- scoring criteria need tighter operational definitions
- channel capability levels are not documented
- approval flow granularity is not chosen yet
- safety posture needs to be translated into configurable policies
- success criteria need both external and internal definitions

These are not blockers. They are the next docs we should tighten before implementation gets deep.

## Product Principles

- Personalized outreach over bulk activity
- Provenance for every lead and message
- Channel-aware behavior instead of one generic template engine
- Automation with explicit controls, not hidden side effects
- SaaS-ready architecture without overbuilding v1
- Aggressive growth direction with visible policy boundaries

## Documentation Set We Should Maintain

We should keep documentation in layers, not one giant file.

### 1. Product Foundation

What the product is, who it serves, and why it matters.

### 2. MVP Scope

What the first implementation includes, excludes, and must prove.

### 3. System Design

Core services, data flow, adapters, event history, and AI responsibilities.

### 4. Operational Policies

Rate limits, trust stages, channel rules, auditing, and safety controls.

### 5. Engineering Build Spec

Concrete modules, APIs, schemas, queues, state transitions, and test scenarios.

## Acceptance Criteria For The First Build Phase

The first implementation phase should count as successful when:

- the system ingests live signals from more than one source
- noisy source data becomes normalized lead records
- a lead score is generated with explainable factors
- a personalized outreach draft is created for the selected channel
- the operator can approve, edit, or reject a draft
- the send action or manual handoff is recorded
- reply state is tracked cleanly
- the system produces at least one real reply from the market

## Final Framing

OutreachOS is the system we build when we stop thinking in terms of scraping tools and start thinking in terms of an autonomous revenue operator.

The first implementation should not try to solve every edge case. It should prove the loop, preserve trust, and create the foundation for increasingly autonomous outbound execution.
