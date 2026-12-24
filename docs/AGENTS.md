# AGENTS.md — Moonie

## Project Scope and Documentation

- Moonie is a personal project for researching, testing, and supporting the execution of quantitative trading strategies on XM via MetaTrader 5. The initial scope is intraday GOLD, using H4 for market context and M15 for setups and entries. Obtain the exact symbol name from MT5. The Host has confirmed leverage of 1:100 for all accounts; use 1:100 in Sandbox simulation profiles and reconcile actual Demo/Live account leverage with MT5 only when that environment is authorized to connect.
- Read `idea_v2.txt` for the project goals and constraints. Before implementation, read the task brief for the assigned milestone and the relevant specs. Preserve the original design document.

## Shared Conventions and Definitions

This section is the shared reference for terminology and requirement status in Moonie documentation. Other project documents should reference this section instead of repeating these definitions. Keep requirements and acceptance criteria specific to a milestone in that milestone's brief.

- `REQUIRED`: an agreed requirement or mandatory constraint, including required safety conditions in the design.
- `PROPOSED`: a suggested approach, technical default, or value that must be configured, verified, or presented to the Host as required by the spec before adoption. It is not an approved or measured result.
- `TBD` (To Be Determined): an unresolved item that needs evidence or a decision before it can be treated as settled.
- `POC` (Proof of Concept): a limited experiment to verify technical feasibility; document its conditions, measurements, evidence, and limitations.
- `TBD/POC`: an unresolved item to be addressed through an experiment, measurement, or a Host decision. Record how it will be resolved; do not silently treat an assumption as verified.
- `Host`: the project owner and the only person authorized to approve Live policies and enable Live execution. Policy approval does not replace the per-order confirmation required by L3. Use "host machine" or "target machine" for hardware to avoid confusing the owner with the computer.

If a conflict affects scope, permissions, risk, or acceptance, flag it before implementing the affected work.

## Implementation Scope

- Implement only the assigned milestone. Before implementing each milestone, present its technical plan, dependencies, resource needs, acceptance tests, and any deviations from the design; do not expand trading permissions. For v0.0, present the POC plan before writing code and cover the gateway and fallback options, version selection, interfaces, data, and security.
- Use the POC to test MT5 through Wine on Ubuntu. Evaluate a Windows host or VM if Wine fails the POC criteria. Record XM Demo results for account identification, symbols, tick and candle data, contract specifications, restart, disconnection, order reconciliation, and resource usage. Clearly label measured results, fixture-based results, and unverified items.
- Resolve questions within scope through measurement or a safe default where possible. Ask the Host when a required decision needs authorization, changes the scope, or cannot be resolved through measurement or a safe default.

## Permissions and Trading Constraints

- Sandbox is simulation-only. For broker-facing POC work, use only XM Demo and verify the account before every command. Keep Live credentials out of Sandbox, Demo, training, LLM workflows, logs, and the repository.
- Live defaults to `SIGNAL_ONLY`. Only the Host can approve a policy for Live and enable Live execution. L3 requires the Host to confirm each order proposal. L4 is outside the MVP scope. Purchasing resources or using paid APIs requires explicit Host approval.
- The Risk Engine can veto orders. Block new orders and record a reason code when data is stale, required information is missing, margin is insufficient, or the eligible volume is below the broker's minimum lot size. After a submission timeout, reconcile with the broker before retrying.
- When a risk limit is reached or a stop is activated, block new orders, cancel pending bot orders that could open additional positions, and maintain protection for existing positions. Access positions opened manually by the Host on a read-only basis solely to calculate exposure.

## Moonie Coding Principles

- Keep module responsibilities clear. Strategy generates signals, the Risk Engine can veto orders, and the gateway is the sole component that submits orders to the broker. Enforce and verify mandatory checks, such as account identity and Live permissions, through code, configuration, and tests.
- Share Strategy and Risk contracts and logic between the simulator and Demo. Use a separate execution adapter for each environment. The simulator adapter produces simulated results only. The order submission adapter must verify the execution mode and account.
- Use only data available at decision time. For example, an M15 decision can read an H4 candle only if the candle has closed and its `available_at` is at or before the decision time. Apply the same rule in replay and during actual operation.
- Keep changes small and within scope. Reuse existing logic and preserve behavior that callers rely on. Maintain compatibility with existing schemas and stored data unless the spec requires a change. Verify behavior through normal usage flows. For gateway changes, cover timeouts, duplicate submissions, and restarts when relevant.

## Verification and Handoff

- Follow the acceptance criteria in the milestone brief and specs. Verify the feature through its normal entry points. For gateway changes, cover relevant failure paths such as account mismatches, duplicate submissions, timeouts, and restarts.
- Record measurements, commands or tests run, results, evidence locations, unverified items, and open decisions. Label proposed values and simulation results accurately.
- Do not treat example numbers, simulation results, or trading strategies described by Internet experts as evidence of profitability.
- Mark a gate as passed only when the evidence satisfies the defined criteria. For AI modules, evaluate out-of-sample performance after costs under the shared evaluation protocol before proposing a replacement for the baseline or champion.

## Writing Proposals

Write a proposal for any new idea, design change, or deviation from a plan before implementing it. Save it as `docs/proposal/<short_snake_case_topic>.md`, written in Vietnamese. Optimize for readability: short sections, bullets and tables over long paragraphs, one idea per bullet, plain words.

Use this structure, in this order:

1. **Header table**: Trạng thái (`PROPOSED` / `APPROVED` / `REJECTED`, see Shared Conventions), Ngày, Phạm vi (milestone and component), Liên quan (related docs).
2. **Tóm tắt**: 3–6 bullets a reader can act on without reading further. State what is in and out of scope.
3. **Bối cảnh**: the problem and current state, with sources (file paths). Use a table when comparing options or evaluating existing code.
4. **Đề xuất**: the design, split into numbered subsections; a small diagram when it helps. Include a "Không làm" list for excluded options.
5. **Thay đổi so với plan**: a table mapping each affected plan section to its change. Write "Không có" if none.
6. **Kiểm chứng**: a table of check, method, and pass criterion. Mark unmeasured values `TBD/POC`; never present an assumption as a result.
7. **Rủi ro**: each risk with its mitigation.
8. **Cần Host quyết**: numbered, answerable questions.

Keep the scope to what the Host asked for. Do not change plans or code until the Host approves the proposal; then update its Trạng thái.

## General Coding Agent Principles

> **Purpose:** Rules for AI coding agents working on this repository. Apply these principles when implementing, refactoring, reviewing, and fixing code.
>
> **Priority:** Correctness & Security → Reliability → Clarity → Maintainability → Simplicity → Performance (unless measured performance is an explicit requirement).
>
> **Scope:** These are defaults, not excuses for unnecessary abstraction. Follow existing project conventions unless they conflict with correctness, security, or explicit requirements.

### 1. Correctness First

- Preserve required behavior and satisfy acceptance criteria before optimizing style or performance.
- Identify business rules, edge cases, and failure conditions before changing code.
- Do not change observable behavior during a refactor unless explicitly requested.
- Never guess about undocumented behavior when it can be verified from the code, tests, or specification.

**Done when:** The intended behavior is explicit and verified with appropriate tests or checks.

### 2. Clarity Over Cleverness

- Write code that another engineer can understand without reverse-engineering tricks.
- Prefer meaningful names, straightforward control flow, guard clauses, and explicit state transitions.
- Keep functions focused and scopes small; split long or deeply nested logic only when doing so improves understanding.
- Avoid magic values, hidden side effects, and clever one-liners that obscure intent.

**Done when:** A reviewer can quickly explain what the code does and why.

### 3. One Clear Responsibility (SRP)

- Give each function, class, and module a cohesive purpose and a clear reason to change.
- Separate business decisions from presentation, storage, transport, and infrastructure where the separation adds value.
- Do not interpret SRP as “one method per class” or create tiny wrappers without a meaningful boundary.
- Keep related behavior together instead of scattering it across artificial layers.

**Done when:** Changes to one responsibility rarely require modifying unrelated responsibilities.

### 4. Dependencies Must Be Intentional (SOLID)

- Prefer high cohesion and low coupling; make dependency direction and data ownership clear.
- Depend on stable contracts at important boundaries; inject external dependencies when it improves testability or replaceability.
- Keep interfaces small and consumer-focused (ISP); implementations must honor their contracts (LSP).
- Extend behavior through composition or polymorphism when there is a real variation point (OCP).
- Do not add interfaces, factories, patterns, or layers for hypothetical future needs (YAGNI).

**Done when:** Dependencies are easy to trace, justified, and do not force unrelated modules to change together.

### 5. Validate Boundaries, Protect Invariants

- Treat user input, network responses, files, messages, and external service data as untrusted.
- Validate inputs at trust boundaries and use precise types or schemas when available.
- Enforce invariants with domain checks, database constraints, and transactions as appropriate.
- Do not rely on assertions as the sole runtime validation for untrusted input.
- Prevent invalid states where practical instead of repeatedly checking them everywhere.

**Done when:** Invalid input is rejected predictably and internal state remains valid.

### 6. Never Hide Failures

- Do not swallow exceptions, ignore meaningful return values, or silently substitute success-looking defaults.
- Distinguish expected business failures from infrastructure failures and programming defects.
- Add actionable error context without exposing secrets or sensitive data.
- Bound retries, timeouts, polling, queue sizes, and resource consumption; ensure operations can terminate or be canceled.
- Design idempotency, compensation, or transactions where repeated or partially completed operations pose risks.

**Done when:** Failures have explicit behavior, are diagnosable, and cannot silently corrupt state.

### 7. Keep Complexity Justified (KISS, DRY, YAGNI)

- Choose the simplest design that meets current, concrete requirements.
- Remove duplication of **business knowledge**, but do not force unrelated concepts into a shared abstraction just because their code looks similar.
- Avoid speculative extensibility, premature generalization, and unnecessary configuration.
- Introduce abstractions only when they reduce real coupling, duplication, or complexity.
- Optimize performance from evidence (profiling, benchmarks, SLOs), unless performance is a stated correctness constraint.

**Done when:** Each abstraction and added dependency has an explainable present-day benefit.

### 8. Make Behavior Testable

- Test observable behavior and contracts rather than tightly coupling tests to implementation details.
- Cover normal cases, edge cases, error paths, and regressions based on risk.
- Keep deterministic business logic separate from time, randomness, I/O, and external services where practical.
- Use unit tests for focused rules and integration/contract tests for important boundaries.
- For a bug fix, add a regression test when feasible; do not change tests merely to hide a defect.

**Done when:** Relevant behavior is demonstrably correct and future regressions are likely to be caught.

### 9. Automate Quality Enforcement

- Follow the repository's formatter, linter, type checker, and security/static-analysis rules.
- Run the relevant checks before finalizing changes, or state clearly which checks could not be run and why.
- Do not introduce new critical warnings, type errors, failing tests, exposed secrets, or known high-risk vulnerabilities.
- Keep dependencies controlled and builds reproducible using the project's established tooling.
- Never claim that a build, test, or check passed unless it actually ran successfully.

**Done when:** Required automated checks pass or any remaining blockers are reported accurately.

### 10. Leave the Codebase Healthier

- Keep changes focused, reviewable, and proportional to the request.
- Preserve established conventions unless there is a documented reason to improve them.
- Remove dead code introduced or made obsolete by the change; do not perform unrelated rewrites.
- Update tests, documentation, migration notes, and operational guidance when behavior or contracts change.
- Explain noteworthy tradeoffs, assumptions, risks, and incomplete verification in the final handoff.

**Done when:** The change solves the task without leaving avoidable confusion, fragility, or undocumented behavior.

---

### Agent Execution Checklist

Before making changes:

- [ ] Read the relevant code, tests, and repository conventions.
- [ ] Identify the required behavior, risks, and affected boundaries.
- [ ] Choose the smallest coherent solution; avoid speculative architecture.

While making changes:

- [ ] Keep naming, control flow, scopes, and responsibilities clear.
- [ ] Validate untrusted inputs; preserve invariants; handle failures explicitly.
- [ ] Consider security, concurrency, idempotency, and resource limits where relevant.
- [ ] Add or update tests proportional to the change's risk.

Before handing off:

- [ ] Run relevant formatter, lint, type checks, tests, and security checks when available.
- [ ] Review the diff for accidental changes, dead code, secrets, and unnecessary abstractions.
- [ ] Summarize what changed, what was verified, and any remaining risks or checks not run.

**Conflict resolution:** Explicit product/security requirements and established contracts take precedence over style preferences. When two principles compete, prefer the option that is safer, easier to verify, and simpler to maintain. Do not turn a principle into a rigid metric (such as an absolute function line limit or coverage percentage) without project-specific justification.
