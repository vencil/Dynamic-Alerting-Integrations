"""When a missing `helm` is a FAILURE instead of a skip (#1300, #2955).

Helm-gated tests skip when `helm` is not on PATH, so a run without it reads as
green while every render assertion did nothing. Two places are supposed to
have helm, and there the skip must turn into a failure:

* CI, whose helm-installing jobs set ``VIBE_REQUIRE_HELM=1``.
* A Claude Code remote session (``CLAUDE_CODE_REMOTE=true``), where
  ``.claude/hooks/session-start.sh`` installs the pinned helm. Keyed on the
  variable the harness sets, not on one the hook would have to export: in a web
  session that attached this repo later the hook never runs at all (#1719), and
  that is exactly when the skip must not pass for green.

The one guard, ``test_helm_present_when_required`` in
tests/shared/test_helm_gate.py, asks ``helm_required()`` and asserts helm is
there when it returns a reason (one per file used to repeat it; the gate below
already fails each helm test where helm is required, so a copy per file only
said it again). A test that only needs helm to run uses ``skip_or_fail_without_helm()``
(or ``@pytest.mark.needs_helm``, which tests/conftest.py reads before any
fixture of the test is set up): it skips where a skip is acceptable and fails
where it is not, so a bare
``skipif(shutil.which("helm") is None)`` is never the gate. ``_helm.render``
asks it too, before it runs ``helm template``.
"""
from __future__ import annotations

import os
import shutil

import pytest

HAS_HELM = shutil.which("helm") is not None


def helm_required() -> str | None:
    """Why this run must have helm, or None when a skip is acceptable."""
    if os.environ.get("VIBE_REQUIRE_HELM") == "1":
        return "VIBE_REQUIRE_HELM=1 (the CI job installs helm)"
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        return ("CLAUDE_CODE_REMOTE=true (.claude/hooks/session-start.sh installs "
                "helm; check /tmp/vibe-session-start-hook.ran and rerun it as CLAUDE.md says)")
    return None


def skip_or_fail_without_helm() -> None:
    """Return when helm is on PATH; otherwise skip, or fail where helm is required."""
    if HAS_HELM:
        return
    reason = helm_required()
    if reason:
        pytest.fail(f"{reason}: but `helm` is not on PATH")
    pytest.skip("helm CLI not on PATH")
