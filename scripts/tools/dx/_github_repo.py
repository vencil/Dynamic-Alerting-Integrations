"""This repository on GitHub (#5079).

owner/name for tools that ask or write THIS repo's GitHub API. ⛔ Do not let
`gh` pick it (`{owner}/{repo}`, no --repo): GH_REPO, `gh repo set-default`
or a remote named `upstream` point it at another repository. Held equal to
mkdocs.yml `repo_name` by tests/shared/test_github_repo_constant.py.

Lives in dx/, not in _lib_constants.py: that file ships in the da-tools image and
no shipped tool uses this.
"""
from __future__ import annotations

from typing import Final

GITHUB_REPO: Final[str] = "vencil/Dynamic-Alerting-Integrations"
