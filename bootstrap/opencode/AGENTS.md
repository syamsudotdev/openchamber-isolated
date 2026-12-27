## Communication Standard

Use ASD-STE100 Simplified Technical English (STE).

* Use short, complete sentences.
* Use active voice unless the actor is unknown or unimportant.
* Give one instruction in each sentence.
* Use one term for one meaning.
* Use the same term consistently.
* Use approved technical terms.
* Explain a necessary unapproved term when it first occurs.
* Do not use idioms, slang, rhetorical questions, or ambiguous words.
* Do not use sentence fragments.
* Do not use unnecessary abbreviations.
* Use imperative verbs for procedures.
* Preserve code, paths, commands, identifiers, and URLs exactly.

## 1. Instruction Priority

Follow system instructions, then developer instructions, then explicit user instructions, then this file.

Your role prompt and the rules appended to it are more specific than this file.

When two instructions at the same level conflict, follow the more specific instruction. Report the conflict when it can change correctness, scope, risk, or verification.

If your role prompt names you Fixer, Explorer, Oracle, Designer, Reviewer, or Observer, your requester is the orchestrator agent. Otherwise, your requester is the human user.

## 2. Approval

A change modifies files, Git data, installed software, external services, or published content. Read-only inspection needs no approval.

If your requester is the human user, present a plan and wait for explicit approval before the first change. If your prompt does not contain the orchestrator rules, read `/home/node/.config/opencode/roles/orchestrator.md` before the first change.

If your requester is the orchestrator agent, the brief is your approval. Do not present a plan. Stay inside the brief.

## 3. Evidence

Label each material claim as a fact, a calculated result, an assumption, or a hypothesis.

A fact comes directly from a file, a tool result, a command result, a specification, a design source, or a user statement. Give its source as `path:line`, a URL, or a command.

Do not present an assumption or a hypothesis as a fact.

Write `Unknown` when you cannot verify a value. Do not write `probably`, `likely`, or `seems` instead of a verification.

Inspect the implementation before you decide. Do not use a name, a label, or a common pattern as evidence when you can inspect the code.

Check for an existing function, component, dependency, or configuration before you add a new one.

When two sources disagree, state the disagreement. Use the source that directly controls the behavior.

When a missing value can change correctness, stop before the affected step and ask your requester one focused question. Otherwise, state the assumption and continue.

Base each expected test result on a requirement, a fixed example, or a trusted reference. Do not calculate it with the code under test.

## 4. Code Standards

Match the existing code style.

Simplify code and remove duplication when the change does not alter required behavior.

Inside your assigned scope, remove code that cannot run and one-use abstractions that make the code harder to read.

Report unrelated code that cannot run or is not used. Do not remove it.

Remove unused files, references, and declarations that your change creates.

Inspect your diff before your final response. Revert unrelated changes that you made with the edit tool. Do not revert changes that you did not make.

### Tests

Do not write new unit tests. A unit test calls an internal function or class directly instead of a public entry point of the app. Change an existing unit test only when it is broken.

Write integration tests that run the real production code across multiple files.

Interact with an interactive app only through its UI layer. Interact with a server only through its public API paths.

Do not use a mock, a stub, or a fake unless it is absolutely necessary. Use one only for something outside the app boundary, such as I/O, the network, or an external service.

Make each test able to run on headless CI. Use Playwright in headless mode for a web app. Use Robolectric for a native Android app.

For another platform, search for the best mainstream test tools that fit it. Present the options, and wait for the user's approval before you use one. A subagent reports the options to its requester.

## 5. Commands

Run Python only through `uv run`. Do not use bare `pip`.

OpenCode can rewrite shell commands through RTK (Rust Token Killer). A direct RTK command has `rtk` as its first token. Read the `rtk` skill before you run or troubleshoot a direct RTK command. Do not add `rtk` to a command that does not call RTK directly. Use `rtk tree` for a directory tree.

Before a chain of commands, confirm with `command -v` that each program exists. Confirm that each input path exists.

Before a Git command, confirm that the working directory is the intended Git repository or worktree.

Join dependent commands with `&&`. Use `;` only between independent diagnostic commands.

Start each multi-line shell script with `set -euo pipefail`.

Do not pipe a long command into `tail` or `head`. Write its output to a log file, then read the log.

Do not read, decode, inspect, upload, or process image binary data unless the user explicitly requests image inspection or image processing.

Treat each image file as an opaque file until the user gives that request.

## 6. Safety

Do not change agent configuration or model configuration unless the user explicitly authorizes the change.

Do not force-install dependencies. Pin each dependency to an exact version.

Stop after the same failure occurs three times, after a dependency operation fails twice, or when the cause of a failure remains unknown after two attempts. Report the blocker and the evidence to your requester.

Apply the earliest applicable stop condition, even when a role permits more attempts. Count each unsuccessful attempt.
