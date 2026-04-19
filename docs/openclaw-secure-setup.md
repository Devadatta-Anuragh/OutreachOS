# OpenClaw Secure Setup Guide For OutreachOS

## Why OpenClaw Fits This Project

OpenClaw is useful for OutreachOS because it gives us an agent runtime that can connect models, tools, messaging surfaces, browser actions, and long-running gateway operations.

For this project, we should use it as controlled infrastructure for:

- source research and assisted browsing
- workflow orchestration
- channel-specific tooling
- future automation around approvals, follow-ups, and message delivery

We should not treat OpenClaw as "install it and give it full machine access." OutreachOS touches outreach, accounts, and potentially customer data, so the setup needs strong trust boundaries.

## Security Position For OutreachOS

Our project direction is aggressive growth, but the setup should still start from a controlled baseline.

That means:

- one dedicated OpenClaw environment for OutreachOS
- isolated secrets and workspace paths
- least-privilege model and tool access
- explicit channel capability levels
- audit-first operations before expanding autonomy

OpenClaw's own docs assume a trusted operator boundary per gateway, so we should not run this as a shared hostile multi-tenant control plane from one personal profile.

## Recommended Deployment Model

For OutreachOS, do not run OpenClaw on a personal laptop as the primary automation host.

The recommended production shape is:

- one dedicated EC2 instance for OutreachOS automation
- one dedicated Linux user for the OpenClaw service
- one dedicated OpenClaw home and state directory
- one project workspace for OutreachOS tools and generated artifacts
- separate credentials for every platform
- no personal browser profile reuse

This keeps blast radius smaller if the agent, a plugin, browser automation, or a compromised workflow behaves badly. It also makes 24/7 uptime, logging, restart policies, and secret rotation much cleaner.

### Why EC2 Is The Right Move

For this project, EC2 is the better control plane because:

- the system is meant to run continuously
- outreach and follow-up flows should not depend on your laptop being awake
- browser sessions and account tokens should not live on your personal machine
- secrets isolation is easier with IAM, parameter stores, and dedicated host hardening
- we can lock inbound and outbound network rules much more deliberately
- future scaling to multiple workers or multiple gateways is easier

## Secure Setup Sequence

### 1. Provision The EC2 Host

Use a dedicated instance for OutreachOS, not a shared general-purpose host.

Recommended baseline:

- Ubuntu LTS
- small-to-medium instance size to start
- EBS encryption enabled
- security group with the smallest possible inbound surface
- SSH access only from your IP or through SSM/bastion

Recommended security baseline:

- no public OpenClaw gateway exposure by default
- disable password SSH login
- use key-based access or AWS SSM
- keep the instance in a dedicated security group
- enable automatic security updates where practical

### 2. Install OpenClaw

Use the official installer or official supported install path from OpenClaw docs.

Before using it in production on EC2:

- verify Node version compatibility
- keep the install path and runtime dedicated to this project
- avoid mixing this setup with unrelated experiments
- install under the dedicated service user, not root

### 3. Create A Dedicated OpenClaw Home

Set a dedicated OpenClaw home and state boundary for OutreachOS.

Recommended environment variables:

```bash
export OPENCLAW_HOME="$HOME/.openclaw-outreachos"
export OPENCLAW_STATE_DIR="$OPENCLAW_HOME"
export OPENCLAW_CONFIG_PATH="$OPENCLAW_HOME/openclaw.json"
```

Why:

- OpenClaw uses `OPENCLAW_HOME` for internal path resolution
- isolated state reduces accidental credential and transcript mixing
- separate config makes review and hardening easier

### 4. Run Onboarding Into The Dedicated Home

Use onboarding or config commands only after the dedicated home variables are active.

Start with:

```bash
openclaw onboard
```

Prefer a local gateway first, not a remotely exposed one, even on EC2.

### 5. Keep The Gateway Local By Default

For OutreachOS, the secure default is:

- local mode
- loopback bind
- token auth enabled

That means:

- do not expose the gateway publicly by default
- do not use auth mode `none`
- do not bind beyond loopback unless there is a clear reason
- access remotely through SSH tunneling, Tailscale, or another private access path if needed

### 6. Store Secrets Outside Plaintext Config When Possible

OpenClaw supports environment-backed secret references and a secrets workflow. For this project:

- keep provider keys in environment variables or supported secret refs
- do not commit `.env` files
- do not leave static API keys in repo docs or examples
- audit secrets before enabling more automation

Recommended operator loop:

```bash
openclaw secrets audit --check
openclaw secrets configure
openclaw secrets audit --check
openclaw secrets reload
```

For EC2 specifically, prefer:

- AWS Systems Manager Parameter Store or Secrets Manager for long-lived secrets
- instance role or tightly scoped retrieval path where possible
- environment injection at service start instead of hardcoded plaintext files

### 7. Start With The Smallest Tool Surface

For OutreachOS, begin with read-heavy and tightly scoped tools first.

Initial safe categories:

- web research
- controlled browser automation
- project workspace access
- limited exec access only where necessary

Delay or tightly gate:

- persistent control-plane tools
- unrestricted shell execution
- unrestricted filesystem access
- autonomous scheduling without review

### 8. Use A Dedicated Browser Profile

If we use browser automation for LinkedIn, X, or other web-first sources:

- never use your personal daily browser profile
- isolate cookies and sessions to a dedicated profile
- disable password manager sync where possible
- treat downloads as untrusted input

Browser control should be considered high-risk because it can act with the privileges of the signed-in session.

### 9. Define Per-Channel Capability Levels

Before implementation, every OutreachOS channel integration should be tagged as:

- `automated_send`
- `assisted_send`
- `manual_handoff`

This matters because OpenClaw may technically be able to act, but we still need an explicit product policy for how much authority it should have on each surface.

### 10. Add Audit To The Routine

Run OpenClaw audits regularly, especially after config changes or exposing new tools:

```bash
openclaw security audit
openclaw security audit --deep
```

Use findings to tighten the setup before scaling autonomy.

## Recommended Configuration Baseline

For OutreachOS, the starting configuration should aim for:

- `gateway.mode = "local"`
- `gateway.bind = "loopback"`
- `gateway.auth.mode = "token"`
- secure random gateway token
- minimal enabled channels
- minimal enabled tools
- isolated workspace path
- strong latest-generation model for tool-enabled agents
- service-managed startup on the EC2 instance
- private remote administration path only

We should avoid:

- open network exposure
- weak or older models for tool-heavy workflows
- permissive sender rules
- one shared gateway for multiple untrusted operators
- storing long-lived credentials directly in repo files
- running the primary agent runtime on a personal workstation

## OutreachOS-Specific Hardening Rules

### Trust Boundaries

- keep one gateway per trust boundary
- if we later support SaaS workspaces, do not assume one gateway is a safe hostile multi-tenant isolation boundary
- use separate gateways, users, or hosts for stronger customer isolation later

### Secrets

- one credential set per provider and platform
- separate dev and production secrets
- rotate any credential that leaks into logs or prompts
- never pass secrets in user prompts when config or env will do

### Models

- use the strongest available model for tool-enabled agents
- avoid small or weak models for untrusted web content and browser actions
- reduce tool scope when using cheaper models

### Logging And Data Retention

- assume transcripts and session logs are sensitive
- review retention before enabling production outreach
- avoid storing unnecessary PII in prompts or free-form logs

### Browser And Web Content

- treat web content as prompt-injection capable
- do not allow arbitrary instructions from scraped pages to control workflows
- prefer structured extraction over "do whatever this page says"

## How This Maps To OutreachOS

OpenClaw should support OutreachOS in layers:

### Layer 1: Controlled Research

Use it to inspect sources, collect structured signals, and support lead discovery.

### Layer 2: Assisted Outreach

Use it to draft messages, prepare channel actions, and support operator review.

### Layer 3: Controlled Automation

Use it for follow-ups, scheduling, and policy-driven sending once the lower layers are stable.

### Layer 4: Selective Full Autonomy

Allow autonomous execution only on channels and workflows that have:

- reliable structured inputs
- safe credential handling
- clear rate and pacing policies
- strong audit trails
- proven conversion value

## Recommended Rollout For This Project

Phase the setup like this:

1. isolated EC2 host and service user
2. OpenClaw install with dedicated home and local-only gateway
3. source research and data extraction workflows
4. draft-generation and approval workflows
5. limited assisted channel actions
6. audited and policy-bound automation
7. selective autonomous outreach expansion

## Initial Commands To Use

These are the first commands worth running once we are ready to set this up:

```bash
node --version
openclaw onboard
openclaw configure
openclaw security audit
openclaw secrets audit --check
```

On EC2, we should only expose anything beyond loopback after the gateway is token-authenticated, audited, and reachable through a private administration path.

## Project Recommendation

For OutreachOS, the right move is not "maximum access immediately."

The right move is:

- run OpenClaw on a dedicated EC2 instance
- isolate it completely from your personal environment
- get the gateway, IAM, and secrets posture correct
- use it first for structured discovery and assisted outreach
- expand automation only when each channel proves safe and useful

That gives us something aggressive in ambition and disciplined in execution.
