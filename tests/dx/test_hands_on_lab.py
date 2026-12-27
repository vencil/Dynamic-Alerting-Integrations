"""docs/getting-started/hands-on-lab{,.en}.md does what it says (#5165's method).

The lab is a page of commands with the output each prints. Here the commands
of the page run in order, in one working directory, against the da-tools of
this checkout, and each output block (a ``.quote`` of
``tests/fixtures/hands-on-lab/expected/``, held to its file by
``doc-quote-check``) is held to what the command before it printed. Two steps
need the network or a container and are replaced: the download of the example
``conf.d`` is a copy of it, and the exporter's output is held by
``components/threshold-exporter/app/hands_on_lab_test.go``.

After a tool's output changes on purpose:
``HANDS_ON_LAB_UPDATE=1 python3 -m pytest tests/dx/test_hands_on_lab.py`` rewrites
the expected files; then bring the quotes in both pages in line.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
LAB = REPO / "tests/fixtures/hands-on-lab"
PAGES = [REPO / "docs/getting-started" / n for n in ("hands-on-lab.md", "hands-on-lab.en.md")]
ENTRYPOINT = REPO / "components/da-tools/app/entrypoint.py"
_FENCE = re.compile(r"^```(\w+)([^\n]*)\n(.*?)^```$", re.M | re.S)
_EXPECTED = re.compile(r'src="tests/fixtures/hands-on-lab/expected/([^"]+)"')
#: What differs from run to run.
_RENDERED_AT = re.compile(r"(?<=Rendered at: `)[^`]+")

_BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(sys.platform == "win32" or _BASH is None, reason="needs bash")


def steps(page: Path) -> list[tuple[str, str | None]]:
    """[(commands, expected file or None), ...] in page order."""
    out: list[tuple[str, str | None]] = []
    for lang, info, body in _FENCE.findall(page.read_text(encoding="utf-8")):
        if lang == "bash":
            out.append((body, None))
        elif (m := _EXPECTED.search(info)):
            out[-1] = (out[-1][0], m.group(1))
    return out


def run(commands: str, cwd: Path) -> str:
    script = f'da-tools() {{ "{sys.executable}" "{ENTRYPOINT}" "$@"; }}\n{commands}'
    # A CI step's `da-tools init` finds no git remote or CI variable here.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "CI"))}
    # Unbuffered: stdout and stderr interleave as they do in a terminal.
    env.update(LC_ALL="C", LANG="C", DA_LANG="en", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    r = subprocess.run([_BASH, "-c", script], cwd=cwd, env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True, encoding="utf-8", timeout=180,
                       check=False)
    return _RENDERED_AT.sub("…", r.stdout)


@pytest.fixture(scope="module")
def lab(tmp_path_factory) -> tuple[Path, dict[str, str]]:
    """The working directory after every step, and each output by file name."""
    for tool in ("da-guard", "da-read"):
        env = tool.upper().replace("-", "_") + "_BINARY"
        if not (os.environ.get(env) or shutil.which(tool)):
            pytest.skip(f"needs {tool} (${env})")
    cwd = tmp_path_factory.mktemp("lab")
    outputs: dict[str, str] = {}
    for commands, expected in steps(PAGES[0]):
        if "docker run" in commands or "docker stop" in commands or "rm -rf ~" in commands:
            continue  # the function definition, the exporter, the clean-up
        if commands.startswith("curl "):
            # What `init` wrote there and the example leaves alone: the
            # exporter's step (the Go test) reads it with the example.
            outputs["_defaults.yaml"] = (cwd / "conf.d/_defaults.yaml").read_text(encoding="utf-8")
            shutil.copytree(LAB / "conf.d", cwd / "conf.d", dirs_exist_ok=True)
            continue
        output = run(commands, cwd)
        if expected:
            outputs[expected] = output
        else:
            assert "Traceback" not in output and "ERROR" not in output, f"{commands}\n{output}"
    return cwd, outputs


def test_both_pages_run_the_same_commands():
    zh, en = (steps(p) for p in PAGES)
    assert zh == en
    assert sum(1 for _c, e in zh if e) == 7


def test_the_download_step_unpacks_the_example_tree():
    [curl] = [c for c, _e in steps(PAGES[0]) if c.startswith("curl ")]
    member = re.search(r"--strip-components=(\d+) Dynamic-Alerting-Integrations-main/(\S+)", curl)
    assert member, curl
    assert REPO / member.group(2) == LAB / "conf.d"
    # What is stripped is everything above conf.d, so it lands in ./conf.d.
    assert int(member.group(1)) == len(Path(member.group(2)).parts)


@pytest.mark.parametrize("name", ["_defaults.yaml", *sorted(
    e for _c, e in steps(PAGES[0]) if e and e != "metrics.txt")])
def test_each_command_prints_what_the_page_shows(lab, name):
    path = LAB / "expected" / name
    if os.environ.get("HANDS_ON_LAB_UPDATE") == "1":
        path.write_text(lab[1][name], encoding="utf-8", newline="\n")
    assert lab[1][name] == path.read_text(encoding="utf-8"), (
        f"rerun with HANDS_ON_LAB_UPDATE=1 and update the quotes in {', '.join(p.name for p in PAGES)}")


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_the_routes_table_is_what_was_generated(lab, page):
    config = yaml.safe_load((lab[0] / "alertmanager.yml").read_text(encoding="utf-8"))
    channel = {r["name"]: next((k.removesuffix("_configs") for k in r if k.endswith("_configs")), None)
               for r in config["receivers"]}
    want = {}
    for route in config["route"]["routes"]:
        name = route.get("receiver", "")
        if name.startswith("tenant-") and "group_wait" in route:
            want[name.removeprefix("tenant-")] = [channel[name], route["group_wait"], route["repeat_interval"]]
    rows = re.findall(r"^\| ([a-z]+-[a-z]+) \| (\w+) \| (\w+) \| (\w+) \| .+ \|$",
                      page.read_text(encoding="utf-8"), re.M)
    assert {t: rest for t, *rest in rows} == want and len(want) == 5
