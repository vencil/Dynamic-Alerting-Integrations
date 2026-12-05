"""The four PR-body shapes #4442 measured passing ``parse_bypass_tag``.

Shared by the parser's own contract test and by each lint's end-to-end
bypass test, so every caller is shown to reject the same bodies through its
own ``main()`` rather than trusting that it calls the shared helper.
"""
from __future__ import annotations


def issue_table(lint_name: str) -> dict:
    """``{shape id: PR body}`` — none of these may bypass ``lint_name``."""
    return {
        "html-comment": f"## Summary\n\n<!--\nbypass-lint: {lint_name}\nreason: hidden\n-->\n",
        "empty-reason-then-section": f"bypass-lint: {lint_name}\nreason:\n\n## Test plan\n- x\n",
        "code-fence-template": (
            f"If this is legitimate, add:\n\n```\nbypass-lint: {lint_name}\n"
            "reason: <why this is not a config bool parse>\n```\n"),
        "not-at-line-start": f"see xbypass-lint: {lint_name}\nreason: y\n",
    }


SHAPES = sorted(issue_table("x"))
