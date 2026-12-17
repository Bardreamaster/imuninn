#!/usr/bin/env python3
"""Decide which CI jobs a change needs (.github/workflows/ci.yml runs this first).

    tools/ci-changes.py BASE HEAD     # files changed between two commits
    tools/ci-changes.py --all         # every job (manual runs, or when the base commit is unknown)
    git diff --name-only … | tools/ci-changes.py -

Prints `job=true|false` lines, the format of $GITHUB_OUTPUT. RULES lists, per job, the paths its
result depends on: a pattern starting with `!` takes files back out, and the last matching pattern
wins. `*` stays inside one directory, `**` crosses directories. When a job starts to read a new
path (a test that opens a file elsewhere in the repository, an import across directories), add
the path here, otherwise CI will not notice changes to it.

Two kinds of edit are looked at by content (BASE HEAD mode only), because wording passes over
the docs make them all the time: a .proto whose comments alone changed, and a pyproject.toml
whose description / keywords / classifiers / urls alone changed. They need the jobs in COSMETIC
and not the tests.
"""
import re
import subprocess
import sys

# Any change to these runs everything.
ALWAYS = [".github/workflows/ci.yml", "tools/ci-changes.py"]

RULES = {
    # pytest. tests/test_frames.py compares the packaged frame data with protocol/frames,
    # tests/test_models.py reads the models published on the site.
    "python_test": [
        "host/python/src/**", "host/python/tests/**", "host/python/pyproject.toml",
        "protocol/imuninn.proto", "protocol/VERSION", "protocol/frames/*.json",
        "site/public/parameter-definition/models/**",
    ],
    # Wheel + sdist with the browser viewer inside, and the PyPI metadata check (README included).
    # The viewer imports the .proto, the design tokens and the Python package's profiles.
    "python_package": [
        "host/python/**", "!host/python/tests/**",
        "host/web/**", "!host/web/README.md",
        "tools/build-web.sh", "docs/design/tokens.css", "protocol/imuninn.proto",
    ],
    # Committed protobuf bindings and PROTOCOL_VERSION match protocol/.
    "generated_code": [
        "protocol/imuninn.proto", "protocol/VERSION",
        "host/python/src/imuninn/proto/**", "host/python/src/imuninn/__init__.py",
    ],
    # The pages tools/gen-docs.py writes are up to date.
    "generated_docs": [
        "host/python/src/**", "host/python/pyproject.toml", "protocol/imuninn.proto", "protocol/VERSION",
        "tools/gen-docs.py", "docs/python/07-cli.md", "docs/python/08-api.md", "docs/protocol/messages.md",
    ],
    # imuninn_ros builds against host/cpp, the .proto and the frame constants, and its Python
    # node runs on the Python client.
    "ros2": [
        "host/ros2/**", "!host/ros2/**/*.md",
        "host/cpp/**", "!host/cpp/**/*.md",
        "host/python/src/**", "host/python/pyproject.toml",
        "protocol/imuninn.proto", "protocol/frames/*.json",
    ],
}


# path pattern -> jobs still needed when only comments / metadata changed in that file.
COSMETIC = {
    # The packaged copy must still match, messages.md quotes the comments, the viewer embeds the text.
    "protocol/imuninn.proto": ["generated_code", "generated_docs", "python_package"],
    "host/python/src/imuninn/proto/imuninn.proto": ["generated_code", "python_package"],
    "host/python/pyproject.toml": ["python_package"],
}
PYPROJECT_METADATA = ["description", "keywords", "classifiers", "urls", "authors", "maintainers"]


def _proto_code(text: str) -> str:
    """The .proto without comments and whitespace (string literals kept as they are)."""
    code = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or " ", text, flags=re.S)
    return re.sub(r"\s+", "", code)


def _pyproject_core(text: str):
    import tomllib  # Python 3.11+
    data = tomllib.loads(text)
    for key in PYPROJECT_METADATA:
        data.get("project", {}).pop(key, None)
    return data


def cosmetic(path: str, base: str, head: str) -> bool:
    """True when `path` differs between the two commits in comments / metadata only."""
    try:
        old, new = (subprocess.run(["git", "show", f"{rev}:{path}"], capture_output=True, text=True, check=True).stdout
                    for rev in (base, head))
        if path.endswith(".proto"):
            return _proto_code(old) == _proto_code(new)
        return _pyproject_core(old) == _pyproject_core(new)
    except Exception:   # added / deleted file, old Python, unparsable: treat as a real change
        return False


def _regex(pattern: str) -> re.Pattern:
    out = ""
    for part in re.split(r"(\*\*/|\*\*|\*)", pattern):
        out += {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}.get(part, re.escape(part))
    return re.compile(out + r"\Z")


def matches(path: str, patterns: list[str]) -> bool:
    hit = False
    for p in patterns:
        if _regex(p.lstrip("!")).match(path):
            hit = not p.startswith("!")
    return hit


def jobs_for(path: str, revs: tuple[str, str] | None = None) -> list[str]:
    if matches(path, ALWAYS):
        return list(RULES)
    if revs and path in COSMETIC and cosmetic(path, *revs):
        return COSMETIC[path]
    return [job for job, pats in RULES.items() if matches(path, pats)]


def main(argv: list[str]) -> int:
    revs = None
    if argv == ["--all"]:
        files = None
    elif argv == ["-"]:
        files = sys.stdin.read().split("\n")
    elif len(argv) == 2:
        revs = (argv[0], argv[1])
        diff = subprocess.run(["git", "diff", "--name-only", "--no-renames", *revs], capture_output=True, text=True)
        if diff.returncode != 0:
            print(diff.stderr, file=sys.stderr)
            return diff.returncode
        files = diff.stdout.split("\n")
    else:
        print(__doc__, file=sys.stderr)
        return 2
    needed = set(RULES) if files is None else set()
    if files is not None:
        files = [f for f in files if f]
        print(f"{len(files)} changed file(s)", file=sys.stderr)
        for f in files:
            jobs = jobs_for(f, revs)
            needed.update(jobs)
            print(f"  {f}  ->  {', '.join(jobs) or '-'}", file=sys.stderr)
    for job in RULES:
        print(f"{job}={'true' if job in needed else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
