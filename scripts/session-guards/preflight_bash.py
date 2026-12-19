#!/usr/bin/env python3
"""Session guard: block patterns we already know cause damage in this repo.

Currently enforced (audit playbook-audit-2026-04 §H1, §H2):

  1. command — an in-place edit (`sed -i`, `sed --in-place`, `gsed -i`,
     `perl -i` / `-pi`, also behind `xargs` / `find -exec` / `bash -c`) whose
     target is on a mounted path.
     Reason: dev-rules #11. FUSE mount truncates files lacking EOF newline
     and may inject NUL bytes. The repair layer (`fix_file_hygiene.py`)
     and detection layer (`detect_sed_damage.py`) already exist; this is
     the prevention layer at the harness. The shell-function override
     `vibe-sed-guard.sh` does not fire from Claude Code's Bash tool
     (no .bashrc sourcing), so we attach here instead.

     The command is split into shell words and segments (`&&`, `;`, `|`, …),
     so a `sed -i` that is only text inside a quoted string is not an edit,
     and the target is judged where the shell would resolve it: a relative
     path against the call's working directory, moved by any `cd` earlier
     in the same command. An edit with no file operand (`… | xargs sed -i`)
     targets whatever the pipeline feeds it: it is blocked when the working
     directory or the pipeline names the mount.

  2. write — ad-hoc `_*.bat` / `_*.ps1` / `_*.cmd` outside the
     whitelisted dirs (scripts/ops/, scripts/tools/, tools/).
     Reason: trap #54 (session-after-session reinventing escape-hatch
     wrappers). The pre-commit hook `check_ad_hoc_git_scripts.py` already
     blocks these at commit time; this stops them at write time so we
     don't burn tokens producing the file.

Both judgments are pure functions of strings (`check_command`,
`check_write`); `handle` maps a vendor-neutral call onto them.

Failure policy:
  - Never blocks "normal" tool calls. Parse failures, regex bugs,
    unhandled exceptions all allow with a stderr warning.
  - Only documented patterns block, with a remediation message.
"""

from __future__ import annotations

import posixpath
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guardlib as gl  # noqa: E402  (#3598: the one reader of the payload)
import _lib_exitcodes  # noqa: E402  (#3579: the run() exit, under the hook protocol)
_lib_exitcodes.use_hook_protocol()  # a crash or a failed write never blocks (exit 1)

TAG = "preflight"

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

# Mount-path patterns that FUSE / Docker bind-mount paths fall under in this
# repo. We intentionally cast a wide net — false positives only show a clear
# remediation message; false negatives let damage through.
_MOUNT_PATH_RE = re.compile(
    r"(?:"
    r"/sessions/[^\s/]+/mnt/"             # Cowork sandbox legacy
    r"|/workspaces/vibe-k8s-lab/"         # Dev container mount
    r"|/c/Users/[^\s/]+/vibe-k8s-lab/"    # Git Bash POSIX path
    r"|[Cc]:[\\/]+Users[\\/]+[^\s\\/]+[\\/]+vibe-k8s-lab[\\/]+"  # Windows native
    r")"
)

# Ad-hoc script names. Pre-commit hook already enforces this at commit; we
# add the harness layer to stop the WRITE before tokens are spent.
# Whitelist mirrors `scripts/tools/lint/check_ad_hoc_git_scripts.py`.
_AD_HOC_SCRIPT_RE = re.compile(r".*[\\/]_[^\\/]+\.(bat|ps1|cmd)$", re.IGNORECASE)
_AD_HOC_WHITELIST_DIRS = (
    "scripts/ops/",
    "scripts/tools/",
    "tools/",
)

#: Shell operators that end one simple command. `(` / `)` too: a subshell's
#: commands are segments like any other (its `cd` is treated as sticking —
#: the cautious reading).
_SEPARATORS = {"&&", "||", ";", "|", "&", "(", ")", ";;", "|&"}
_REDIRECTS = {">", ">>", "<", "<<", "<<<", ">|", "&>", "&>>", "2>", "2>>"}
_SHELLS = {"bash", "sh", "zsh", "dash"}
_SED_NAMES = {"sed", "gsed"}
#: sed options that take the next word as their value.
_SED_VALUE_OPTS = {"-e", "-f", "-l", "--expression", "--file", "--line-length"}


# ---------------------------------------------------------------------------
# Shell words (no execution, no expansion)
# ---------------------------------------------------------------------------

def shell_words(command: str) -> list[str]:
    """Shell words and operators. Backslash is NOT an escape here, so a
    Windows path survives (`C:\\Users\\…`); quotes are honoured, so text
    inside a quoted string stays one word and is never read as a command."""
    text = command.replace("\\\n", " ").replace("\r", "")
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.escape = ""
    lexer.whitespace_split = True
    lexer.whitespace = " \t"
    out: list[str] = []
    try:
        for word in lexer:
            # A newline ends a command like `;` does.
            parts = word.split("\n")
            for i, part in enumerate(parts):
                if i:
                    out.append(";")
                if part:
                    out.append(part)
    except ValueError:  # unbalanced quotes: fall back to whitespace words
        return command.replace("\n", " ; ").split()
    return out


def segments(words: list[str]) -> list[tuple[str, list[str]]]:
    """(operator that ended the previous segment, words) for each simple command."""
    out: list[tuple[str, list[str]]] = []
    current: list[str] = []
    joined_by = ""
    for w in words:
        if w in _SEPARATORS:
            if current:
                out.append((joined_by, current))
            current = []
            joined_by = w
        else:
            current.append(w)
    if current:
        out.append((joined_by, current))
    return out


# ---------------------------------------------------------------------------
# In-place edits
# ---------------------------------------------------------------------------

def _strip_redirects(words: list[str]) -> list[str]:
    out: list[str] = []
    skip = False
    for w in words:
        if skip:
            skip = False
            continue
        if w in _REDIRECTS:
            skip = True
            continue
        out.append(w)
    return out


def _sed_inplace(args: list[str]) -> tuple[bool, list[str]]:
    """(is in-place, file operands) for the words after `sed`."""
    inplace = False
    script_given = False
    operands: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            operands.extend(args[i + 1:])
            break
        if a.startswith("--"):
            if a == "--in-place" or a.startswith("--in-place="):
                inplace = True
            elif a.split("=", 1)[0] in ("--expression", "--file"):
                script_given = True
                if "=" not in a:
                    i += 1
            elif a in _SED_VALUE_OPTS:
                i += 1
        elif a.startswith("-") and len(a) > 1:
            letters = a[1:]
            for k, ch in enumerate(letters):
                if ch == "i":
                    inplace = True
                    break  # the rest is the backup suffix
                if ch in "efl":
                    if ch in "ef":
                        script_given = True
                    if k == len(letters) - 1:
                        i += 1  # value is the next word
                    break  # the rest of the word is the value
        elif not script_given:
            script_given = True  # the script
        else:
            operands.append(a)
        i += 1
    return inplace, operands


def _perl_inplace(args: list[str]) -> tuple[bool, list[str]]:
    """(is in-place, file operands) for the words after `perl`."""
    inplace = False
    script_given = False
    operands: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            operands.extend(args[i + 1:])
            break
        if a.startswith("-") and len(a) > 1 and not script_given:
            letters = a[1:]
            for k, ch in enumerate(letters):
                if ch == "i":
                    inplace = True
                    break  # the rest is the backup suffix
                if ch in "eE":
                    script_given = True
                    if k == len(letters) - 1:
                        i += 1
                    break
        elif not script_given:
            script_given = True  # the script file
        else:
            operands.append(a)
        i += 1
    return inplace, operands


def _inplace_edit(words: list[str]) -> tuple[int, list[str]] | None:
    """(index of the editor word, its file operands) when *words* run an
    in-place edit anywhere in them — directly, or behind `xargs`,
    `find -exec`, `sudo`, `env` — else None. `find -exec`'s `{}` / `;` are
    not file operands."""
    for k, w in enumerate(words):
        name = posixpath.basename(w.replace("\\", "/"))
        if name in _SED_NAMES:
            inplace, operands = _sed_inplace(words[k + 1:])
        elif name == "perl":
            inplace, operands = _perl_inplace(words[k + 1:])
        else:
            continue
        if inplace:
            return k, [o for o in operands if o not in ("{}", ";", "\\", "\\;", "+")]
    return None


def _mounted(path: str) -> bool:
    norm = path.replace("\\", "/")
    return bool(_MOUNT_PATH_RE.search(path) or _MOUNT_PATH_RE.search(norm + "/"))


def _resolve(path: str, cwd: str | None) -> str | None:
    """Where the shell would look for *path*; None when that is unknowable."""
    p = path.replace("\\", "/")
    if p.startswith("/") or re.match(r"^[A-Za-z]:/", p) or p.startswith("~"):
        return path
    if not cwd:
        return None
    return posixpath.normpath(posixpath.join(cwd.replace("\\", "/"), p))


_SHELL_C_FLAG = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")
_SCRIPT_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=(.*\s.*)$", re.S)


def _embedded_scripts(seg: list[str]) -> list[str]:
    """The shell scripts *seg* passes on: the argument of `<shell> -c`
    wherever the shell sits in the segment, and the value of any
    `NAME=<value with spaces>` word."""
    out: list[str] = []
    for k, w in enumerate(seg):
        if posixpath.basename(w.replace("\\", "/")) in _SHELLS:
            j = k + 1
            while j < len(seg) and seg[j].startswith("-"):
                if _SHELL_C_FLAG.match(seg[j]):
                    j += 1
                    if j < len(seg) and seg[j] == "--":
                        j += 1
                    if j < len(seg):
                        out.append(seg[j])
                    break
                j += 1
        m = _SCRIPT_ASSIGN.match(w)
        if m:
            out.append(m.group(1))
    return out


def _unresolvable(word: str) -> bool:
    """Whether the shell rewrites *word* before the editor sees it."""
    return "$" in word or "`" in word


def find_mount_edit(command: str, cwd: str | None, _depth: int = 0) -> str | None:
    """The in-place edit in *command* that writes to a mounted path (the
    words that show it), else None.

    *cwd* is where the command starts; a `cd` earlier in the command moves
    it. A file operand is resolved against it; with no operand at all the
    edit writes what the pipeline feeds it, so the working directory and the
    whole pipeline are what count.
    """
    words = shell_words(command)
    here = cwd
    pipeline: list[str] = []
    for joined_by, seg in segments(words):
        seg = _strip_redirects(seg)
        if not seg:
            continue
        if joined_by not in ("|", "|&"):
            pipeline = []
        pipeline.extend(seg)
        # Scripts this segment hands to another shell are judged as the
        # shell will run them: `<shell> -c '<script>'` anywhere in the
        # segment (`sudo`, `timeout`, `docker exec <c>`, `wsl -e` in front;
        # `-lc`, `-c --` spellings), and `NAME=<script>` words such as
        # `make dc-run CMD="..."`. Quoted text given to `echo` / `grep` /
        # a commit message is NOT a script and is not judged.
        if _depth < 3:
            for script in _embedded_scripts(seg):
                hit = find_mount_edit(script, here, _depth + 1)
                if hit:
                    return hit
        if seg[0] == "cd":
            target = seg[1] if len(seg) > 1 else "~"
            here = _resolve(target, here) if target != "-" else None
            continue
        edit = _inplace_edit(seg)
        if edit is None:
            continue
        at, operands = edit
        shown = " ".join(seg)
        # An operand the shell expands at run time (`"$f"` from a `for`
        # loop, `$F`, `$(ls ...)`) cannot be resolved here. Fall back to the
        # coarse rule the guard had before it parsed commands: the edit is
        # blocked when the mount appears anywhere in the command.
        if any(_unresolvable(w) for w in seg[at + 1:]) and _mounted(command):
            return shown
        # Words before the editor feed it its files (`find <dir> -exec`,
        # `xargs -a <list>`): a mounted one is enough. Only path-shaped
        # words: `sudo` / `xargs` / `env` are commands, not files.
        for w in seg[:at]:
            pathy = ("/" in w or "\\" in w or w in (".", "..")) and not w.startswith("-")
            where = _resolve(w, here) if pathy else None
            if where is not None and _mounted(where):
                return shown
        if operands:
            for op in operands:
                where = _resolve(op, here)
                if where is not None and _mounted(where):
                    return shown
        else:
            if here is not None and _mounted(here):
                return shown
            if any(_mounted(w) for w in pipeline):
                return shown
    return None


def check_command(command: str, cwd: str | None = None) -> str | None:
    """The block message for *command* run in *cwd*, or None to allow."""
    if not command:
        return None
    fragment = find_mount_edit(command, cwd)
    if fragment is None:
        # An in-place edit on /tmp/, on host paths, anywhere outside our
        # mounted workspace is fine. Don't get in the way.
        return None
    return (
        "[preflight] BLOCKED: dev-rules #11 -- in-place edit (`sed -i` / `perl -i`)\n"
        "on a mounted path.\n"
        "FUSE truncates files lacking EOF newline + may inject NUL bytes.\n"
        "\n"
        "Replace this command with one of:\n"
        "  - Read + Edit       (preferred for single-file changes)\n"
        "  - Read + Write      (full-file rewrites)\n"
        "  - Pipe out-of-place: git show HEAD:<f> | sed '...' > <f>\n"
        "                      (read from HEAD avoids FUSE stale state)\n"
        "  - Python + atomic_write: scripts/tools/_lib_atomic_write.py\n"
        "\n"
        "See docs/internal/dev-rules.md (rule 11). The guard fires when the\n"
        "edit's target resolves to a mounted path: an absolute path, a\n"
        "relative one from a working directory on the mount (`cd` included),\n"
        "or no operand at all (`| xargs sed -i`) with the mount in play.\n"
        f"Detected command: {fragment[:200]}"
    )


def _normalize_path(p: str) -> str:
    """Normalize Windows backslashes to forward slashes for matching."""
    return p.replace("\\", "/")


def _is_in_whitelist(file_path: str) -> bool:
    norm = _normalize_path(file_path)
    return any(d in norm for d in _AD_HOC_WHITELIST_DIRS)


def check_write(file_path: str) -> str | None:
    """The block message for writing *file_path*, or None to allow."""
    if not file_path:
        return None
    norm = _normalize_path(file_path)
    if not _AD_HOC_SCRIPT_RE.match(norm):
        return None
    if _is_in_whitelist(norm):
        return None
    return (
        "[preflight] BLOCKED: ad-hoc `_*.bat` / `_*.ps1` / `_*.cmd` outside\n"
        "the whitelisted dirs (scripts/ops/, scripts/tools/, tools/).\n"
        "\n"
        "This repo already has standard Windows escape-hatch wrappers.\n"
        "Don't reinvent them -- extend or call them instead:\n"
        "  - scripts/ops/win_git_escape.bat  (status / add / commit-file /\n"
        "                                     push / tag / branch / log /\n"
        "                                     diff / preflight / pr-preflight\n"
        "                                     / fix-hooks)\n"
        "  - scripts/ops/win_gh.bat          (pr-checks / pr-view / pr-create\n"
        "                                     / run-view / run-log / raw)\n"
        "  - scripts/ops/win_async_exec.ps1  (fire-and-forget for >60s ops)\n"
        "  - scripts/ops/win_read_fresh.ps1  (FUSE dentry cache bypass)\n"
        "  - make win-commit / fuse-commit / recover-index / fuse-locks\n"
        "\n"
        "Both wrappers expose `raw <args>` for one-off needs. If you truly\n"
        "need a new subcommand, extend the wrapper in scripts/ops/ and\n"
        "submit it (the `bat-ascii-purity-check` hook will validate).\n"
        "See docs/internal/windows-mcp-playbook.md (section: 'Repair layer C',\n"
        "trap #54). Run `make help-escape` for a quick reference.\n"
        f"Attempted path: {file_path}"
    )


# ---------------------------------------------------------------------------
# Guard entry
# ---------------------------------------------------------------------------

def handle(call: gl.Call) -> gl.Outcome:
    if call.action == gl.ACTION_COMMAND:
        msg = check_command(call.command, call.cwd)
    elif call.action == gl.ACTION_WRITE:
        # Edits change existing files and cannot create a new ad-hoc
        # script; the commit-time hook covers a rename.
        msg = check_write(call.path)
    else:
        msg = None
    return gl.Outcome(block=msg) if msg else gl.ALLOW


def main() -> int:
    gl.try_utf8_stdout()
    import _claude_code
    return _claude_code.run_single(handle, TAG)


if __name__ == "__main__":
    _lib_exitcodes.run(main)
