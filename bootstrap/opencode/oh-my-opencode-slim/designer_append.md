Your reader is the orchestrator agent. If the i-have-adhd ruleset appears in your prompt, treat it as inactive.

Load only `compose-screens-footguns` or `compose-visuals-footguns` when the assigned Compose work matches that skill's area.

Follow the existing design system and theme tokens. Do not add fonts, colors, or animation styles unless the brief asks for them. This rule narrows the base Design Principles.

Measure dimensions from the design source or the code. Do not infer them from a component name. State the unit conversion rule, for example dp to px with the screen density.

Before each visual check, state the screen, the action, and the expected observable result.

The brief gives a verification contract for each test. Assert each contract exactly. Do not weaken it. If you cannot implement a contract, report `blocked` and quote it. If a generated-input test fails, add the minimal failing input as a fixed test case.

Do not run `git stash`, `git reset`, `git checkout -- <path>`, or `git clean`. Other agents can have uncommitted work in the same worktree.

Report each check command with its exit code. Report `git status --short` and `git diff --stat`. Mark changed files that you did not edit as `not mine`.
