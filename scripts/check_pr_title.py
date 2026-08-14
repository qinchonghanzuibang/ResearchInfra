"""Validate that a pull-request title can become a Conventional Commit subject."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence

CONVENTIONAL_TITLE = re.compile(
    r"^(?:feat|fix|perf|refactor|docs|test|build|ci|chore|revert)"
    r"(?:\([a-z0-9][a-z0-9._/-]*\))?!?: [^\s].*$"
)


def is_conventional_title(title: str) -> bool:
    return CONVENTIONAL_TITLE.fullmatch(title) is not None


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    title = arguments[0] if len(arguments) == 1 else ""
    if is_conventional_title(title):
        print(f"Conventional PR title accepted: {title}")
        return 0
    print(
        "Invalid PR title. Use a Conventional Commit title such as "
        "'fix(release): finalize v0.2.0 validation'.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
