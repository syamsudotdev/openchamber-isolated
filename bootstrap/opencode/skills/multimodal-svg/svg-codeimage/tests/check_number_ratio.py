"""Numbers in exponent form count by their value in the integer-number ratio and are not path commands.

Usage: uv run --no-project python -I check_number_ratio.py
Checks scripts/lint_codeimage.py and ../svg-codemedia-compose/scripts/structure_report.py on one
original fixture (a sign post). Expected values are derived by hand from the fixture:
  path 1  d="M1e3 10 L1.5e3 10 L1.25e3 90 Z"  1000 10 1500 10 1250 90   6 numbers, 6 integer
  path 2  d="M1E2 2.5e-1 L300 40 Z"            100 0.25 300 40           4 numbers, 3 integer
  path 3  d="M1e400 0 L10 10 Z"                10**400 0 10 10          4 numbers, 4 integer
  rect    x="5e1" y="0" width="1.0e1" height="7.5"   50 0 10 7.5        4 numbers, 3 integer
  integer ratio 16/18 = 0.889; commands M L L Z M L Z M L Z, all absolute: absolute ratio 1.0
Prints one line per check and a summary; exit 1 when a check fails.
"""
import json
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
S = HERE.parent.parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(S / "svg-codemedia-compose" / "scripts"))
import lint_codeimage  # noqa: E402
import structure_report  # noqa: E402

FIXTURE = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2000 100">
<g id="g-post" data-role="object" data-object-id="post">
<path id="g-post-arm" d="M1e3 10 L1.5e3 10 L1.25e3 90 Z" fill="#a0522d"/>
<path d="M1E2 2.5e-1 L300 40 Z" fill="#8b4513"/>
<path d="M1e400 0 L10 10 Z" fill="none" stroke="#000"/>
<rect x="5e1" y="0" width="1.0e1" height="7.5" fill="#deb887"/>
</g>
</svg>
"""
WANT_INT = round(16 / 18, 3)  # 0.889
WANT_ABS = 1.0


def main():
    results = []

    def check(name, ok, **detail):
        results.append(ok)
        print(json.dumps({"check": name, "pass": bool(ok), **detail}))

    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "sign-post.svg"
        path.write_text(FIXTURE, encoding="utf-8")
        lint = lint_codeimage.lint(path)
        check("lint_codeimage integer_ratio", lint["integer_ratio"] == WANT_INT, got=lint["integer_ratio"], want=WANT_INT)
        check("lint_codeimage absolute_ratio", lint["absolute_ratio"] == WANT_ABS, got=lint["absolute_ratio"], want=WANT_ABS)
        check("lint_codeimage no ratio errors", not lint["errors"], errors=lint["errors"])
        ranges = json.loads((S / "svg-codemedia-compose" / "tests" / "structure_ranges.json").read_text())
        rep = structure_report.report(path, ranges)
        info = rep["info"]
        check("structure_report integer_ratio", info["integer_ratio"] == WANT_INT, got=info["integer_ratio"], want=WANT_INT)
        check("structure_report absolute_ratio", info["absolute_ratio"] == WANT_ABS, got=info["absolute_ratio"], want=WANT_ABS)
        failed = [c for c in rep["checks"] if not c[1]]
        check("structure_report all checks pass", not failed, failed=failed)
    print(json.dumps({"passed": sum(results), "failed": len(results) - sum(results)}))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
