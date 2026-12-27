"""components/da-tools/app/QUICKSTART.md shows what da-guard prints.

The page's one command runs here with the da-guard of this checkout in place
of the image's, and the report it shows has to be in the output.
"""
from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "components/da-tools/app"


def test_the_report_shown_is_the_report_printed(da_guard_binary):
    page = (APP / "QUICKSTART.md").read_text(encoding="utf-8")
    command = re.search(r"^```sh\n(docker run .*?)^```$", page, re.M | re.S).group(1)
    shown = re.search(r"^```markdown\n(.*?)^```$", page, re.M | re.S).group(1)

    argv = shlex.split(command.replace("\\\n", " "))
    args = argv[argv.index("defaults-impact") + 1:]  # `guard defaults-impact` is da-guard
    r = subprocess.run([da_guard_binary, *(a.replace("/work", str(APP / "examples")) for a in args)],
                       capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert shown.strip() in r.stdout, r.stdout + r.stderr
    assert r.returncode == 1  # the page's `echo $?`
