# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml==6.0.4"]
# ///
"""Checks which steps of .github/workflows/update-versions.yml run.

The expected step lists are literal, not read from the workflow:
  1. with changed=false only the checkout, the Node setup and the pin update run
  2. with changed=true every step runs, and the push is the last step
  3. every `if:` is one of the known expressions; an unknown one fails the test
Run from the repository root: uv run tests/update-versions-workflow.py
"""
import pathlib
import sys

import yaml

root = pathlib.Path(__file__).resolve().parent.parent
workflow = yaml.safe_load((root / ".github/workflows/update-versions.yml").read_text())
steps = workflow["jobs"]["update"]["steps"]

ALWAYS = ["checkout", "setup-node", "Update validated pins"]
CHANGED = ALWAYS + [
    "Free disk space",
    "Build with the latest tools",
    "Record installed versions",
    "Check installed pins",
    "Check the runtime",
    "Save the Compose and smolvm images",
    "Upload the image archive",
    "Commit and push only validated changes",
]
GATE = "steps.versions.outputs.changed == 'true'"


def label(step):
    if "name" in step:
        return step["name"]
    return step["uses"].split("@")[0].split("/")[-1]


def runs(step, changed):
    condition = step.get("if")
    if condition is None:
        return True
    if condition.strip() == GATE:
        return changed == "true"
    raise ValueError(f"unknown if: expression in step {label(step)!r}: {condition!r}")


failed = 0
for changed, expected in (("false", ALWAYS), ("true", CHANGED)):
    try:
        got = [label(step) for step in steps if runs(step, changed)]
    except ValueError as error:
        print(f"FAIL: changed={changed}: {error}")
        failed = 1
        continue
    if got == expected:
        print(f"PASS: changed={changed} runs {len(got)} steps: {', '.join(got)}")
    else:
        print(f"FAIL: changed={changed}: got {got}, want {expected}")
        failed = 1

job_if = workflow["jobs"]["update"].get("if")
if job_if == "github.ref == 'refs/heads/main'":
    print("PASS: the job runs only on main")
else:
    print(f"FAIL: job if: {job_if!r}")
    failed = 1

sys.exit(failed)
