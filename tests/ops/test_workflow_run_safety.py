"""A `workflow_run` workflow never checks out the triggering run's code (#5052 B1).

`workflow_run` runs in the base repository's context with its token, whatever
PR (fork included) triggered the run it follows. Checking out
`github.event.workflow_run.head_sha` and executing a script from it hands that
token to the PR's code; `coverage-delta.yml` did exactly that. zizmor's
`dangerous-triggers` audit stays off (.github/zizmor.yml), so this is the gate.

Every `actions/checkout` step of a workflow with a `workflow_run` trigger:
no `ref:` / `repository:` reading `github.event.workflow_run.*`, and
`persist-credentials: false`. The triggering run's artifacts are data.
"""
from __future__ import annotations

from _workflow_steps import WORKFLOW_DIR, load_workflow


def unsafe_checkouts(doc: dict) -> list[str]:
    on = doc.get("on")
    if not (isinstance(on, dict) and "workflow_run" in on):
        return []
    bad = []
    for job_id, job in (doc.get("jobs") or {}).items():
        for index, step in enumerate((job or {}).get("steps") or []):
            if not str(step.get("uses", "")).startswith("actions/checkout"):
                continue
            w = step.get("with") or {}
            label = f"{job_id} · {step.get('name') or f'#{index}'}"
            for key in ("ref", "repository"):
                if "workflow_run" in str(w.get(key, "")):
                    bad.append(f"{label}: {key}: {w[key]}")
            if w.get("persist-credentials") is not False:
                bad.append(f"{label}: persist-credentials is not false")
    return bad


def test_workflow_run_workflows_check_out_only_the_default_branch() -> None:
    docs = {p.name: load_workflow(p) for p in sorted(WORKFLOW_DIR.glob("*.y*ml"))}
    triggered = [n for n, d in docs.items()
                 if isinstance(d.get("on"), dict) and "workflow_run" in d["on"]]
    assert "coverage-delta.yml" in triggered, "the walker lost its sites"
    bad = [f"{name}: {hit}" for name, doc in docs.items()
           for hit in unsafe_checkouts(doc)]
    assert not bad, "\n  ".join(["workflow_run checkouts:", *bad])


def test_the_predicate_catches_the_shapes_it_names() -> None:
    def doc(with_: dict) -> dict:
        return {"on": {"workflow_run": {"workflows": ["CI"]}},
                "jobs": {"j": {"steps": [{"uses": "actions/checkout@x", "with": with_}]}}}
    head = "${{ github.event.workflow_run.head_sha }}"
    assert unsafe_checkouts(doc({"ref": head, "persist-credentials": False}))
    assert unsafe_checkouts(doc({"ref": "${{ github.sha }}"}))
    assert not unsafe_checkouts(doc({"ref": "${{ github.sha }}",
                                     "persist-credentials": False}))
    pushed = doc({"ref": head})
    pushed["on"] = {"push": None}
    assert not unsafe_checkouts(pushed)
