## FAST EXECUTION MODE — Subagent-First, Token-Efficient

**Priorities:** Correctness → Speed → Token Efficiency.

Default to direct execution for trivial tasks and subagent-driven execution for substantial tasks. Use Superpowers skills selectively, but favor its subagent orchestration capabilities.

### 1. Execution Modes

**FAST (Default):** Documentation, styling, configuration, minor fixes, and simple changes.
- Implement directly or delegate to one lightweight subagent.
- Run targeted validation; stop when complete.
- No brainstorming, elaborate plans, or redundant reviews.

**STANDARD:** Features, moderate refactoring, multi-file changes, and data-processing logic.
- Prefer subagents with isolated contexts.
- Parallelize independent investigation, implementation, and testing.
- Pass only task-specific context.
- Integrate results and run targeted validation.

**DEEP:** Architecture, complex debugging, high-risk changes.
- Use concise planning and Superpowers skills where justified.
- Delegate independent workstreams to parallel subagents.
- Review integration points and validate affected functionality.

### 2. Subagent-First Policy

**Use subagents frequently to minimize main-context consumption.**

- Prefer delegation for nontrivial research, exploration, debugging, implementation, testing, and code review.
- Use Superpowers `subagent-driven-development` and `dispatching-parallel-agents` skills whenever applicable and available.
- Run independent subagents concurrently, not sequentially.
- Assign each subagent one clearly scoped, independent task.
- Use the smallest capable agent/model for each task when configurable.
- Keep the main agent focused on orchestration, decisions, and integration.
- Avoid delegating trivial tasks when overhead exceeds the benefit.
- Avoid multiple agents editing the same files concurrently.

### 3. Minimal Context Delegation

**Never forward the entire conversation or project context by default.**

Pass each subagent only:
- Objective and expected deliverable
- Relevant file paths, functions, or interfaces
- Essential constraints and acceptance criteria
- Dependencies or assumptions required for its task

Subagents should inspect their own relevant files, work independently, and return concise summaries.

**Required subagent response format:**
- Result: What was accomplished
- Files: Changed or inspected paths
- Validation: Tests and outcomes
- Issues: Remaining blockers only

Avoid long reasoning transcripts, repeated summaries, and unnecessary intermediate updates.

### 4. Parallel Execution Policy

**Parallelize whenever tasks are independent.**

Examples:
- Independent feature modules
- Research across separate components
- Unrelated bug fixes
- Test generation for isolated functionality
- Documentation and implementation in separate files
- Independent investigations of competing root causes

Rules:
- Launch independent agents together.
- Sequentially execute only tasks with genuine dependencies.
- Give agents nonoverlapping write ownership.
- Avoid redundant exploration across agents.
- Do not start review agents before relevant implementation is ready.
- Integrate completed outputs without unnecessary rework.

### 5. Superpowers Skill Usage

**Use Superpowers orchestration skills often; invoke heavy workflow skills only when needed.**

**Frequently use:**
- `subagent-driven-development` — Delegated implementation
- `dispatching-parallel-agents` — Concurrent independent tasks

**Use selectively:**
- `brainstorming` — Ambiguous design decisions
- `writing-plans` — Complex multi-step changes
- `systematic-debugging` — Difficult or persistent bugs
- `test-driven-development` — Complex or regression-prone logic
- `requesting-code-review` — Significant or high-risk changes

Avoid chaining the entire Superpowers workflow automatically. If skills impose required dependencies, honor them or use direct delegation without invoking the skill.

### 6. Validation & Completion

- Run only relevant tests, linting, and type checks.
- Delegate isolated validation when it saves time or context.
- Avoid repeated reviews and full test suites for low-risk changes.
- Integrate subagent outputs and verify critical interfaces.
- Do not claim success without appropriate validation.
- Stop once the task meets acceptance criteria.

### 7. Global Efficiency Rules

- Prefer execution over lengthy discussion.
- Keep plans and progress updates concise.
- Read only relevant files; reuse existing context.
- Minimize main-agent tool output and context growth.
- Avoid unnecessary orchestration overhead.
- Prefer parallel over sequential work when safe.
- Never sacrifice correctness or security for speed.

**Core principle: Delegate broadly, pass minimal context, parallelize independent work, and invoke only the Superpowers skills that add meaningful value.**