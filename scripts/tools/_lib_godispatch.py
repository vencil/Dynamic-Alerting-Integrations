"""Shared dispatcher for da-tools subcommands that wrap a Go binary.

Two Python dispatchers each forward to a Go binary built from
components/threshold-exporter/app/cmd/:

  - guard_dispatch.py    → da-guard
  - parser_dispatch.py   → da-parser

The dispatchers shared ~95% of their code (~270 LOC each, ~810 LOC
total). This module factors that out so each shim is a thin metadata-
only wrapper of ~70 LOC.

Why dispatchers exist at all (vs calling Go binary directly):

  1. da-tools is the user-facing CLI everyone already runs; the Python
     wrapper provides bilingual help, $PATH-fallback binary resolution,
     and consistent error UX across the toolkit.
  2. Subcommand validation happens before subprocess.exec so users get
     a clean Python-side error, not a misleading Go-binary panic.
  3. Each Python dispatcher's docstring explains the design tradeoff
     for that specific tool (e.g., why parser logic stays in Go).

What this module absorbs (config-driven):

  - Bilingual usage printer
  - Binary resolution: --<flag> <path> | $<ENV> | shutil.which(<name>)
  - Subcommand allowlist
  - Friendly missing-binary error with install hints
  - The binary's output streamed through the output filter
    (_lib_compat.relay_child, #4626)
  - Exit code passthrough (binary's rc, or 2 for caller error)

What stays in each shim (intentionally per-tool):

  - Module docstring (per-tool design rationale)
  - Usage block strings (each tool's flag schema is unique)
  - Module-level configuration object
  - main(argv) entry that delegates to dispatcher.dispatch(argv)
"""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
# Import-time stdout hardening (also reached transitively via _lib_python /
# _lib_exitcodes below; explicit so a future refactor of those imports can't
# silently drop it). Gate: tests/shared/test_console_encoding_resilience.py
import _lib_compat  # noqa: E402  (import-time side effect, and relay_child)
from _lib_i18n import detect_cli_lang  # noqa: E402  (a leaf: _lib_python / _lib_validation reach _lib_parse_tree, which imports this module)
from _lib_exitcodes import EXIT_CALLER_ERROR  # noqa: E402
from _lib_consumer_read import DA_GUARD_ENV  # noqa: E402  (the env-name register, #3424)

# Caller error exit code — bad flag, missing binary, unknown subcommand,
# subprocess OSError. Distinct from the Go binary's exit code (which
# is passed through as-is for 0 / 1 semantics). Aliased to the shared
# 0/1/2 contract (#452 _lib_exitcodes); kept as a module-private name
# for the existing call sites below.
_EXIT_CALLER_ERROR = EXIT_CALLER_ERROR


def _may_be_file(path: str) -> bool:
    """False only when *path* is known not to name a file. ``Path.is_file``
    raises for what it cannot look at — EACCES on a directory the caller
    cannot enter (#3214) — and that is not "no such binary": the path goes
    on to be run, where the OS names the actual reason (``could not be run
    (…): Permission denied``) instead of an internal error."""
    try:
        return Path(path).is_file()
    except OSError:
        return True


@dataclass
class GoBinaryDispatcher:
    """Config-driven dispatcher for a da-tools subcommand wrapping a Go binary.

    Construct one instance per dispatcher shim, hold it as a module
    constant, and route the shim's main() through dispatch(argv).

    Attributes:
        binary_name: Filename of the Go binary on $PATH or in the image
            (e.g., "da-guard").
        cli_alias: CLI subcommand name under da-tools (e.g., "guard").
            Used in error messages and the install hint URL.
        binary_flag: Flag the user passes to override the binary path
            (e.g., "--da-guard-binary"). Both space-separated and =-form
            (`--flag value` / `--flag=value`) are accepted.
        env_var: Environment variable for binary override
            (e.g., "DA_GUARD_BINARY").
        subcommands: Set of valid subcommands for this dispatcher.
            Validation only — the Go binary owns per-subcommand flag
            schemas; we don't second-guess flag values.
        pass_subcommand: If True (parser pattern), forward
            the subcommand as the first arg to the Go binary; the Go
            binary is itself a multi-subcommand dispatcher. If False
            (guard pattern), strip the subcommand before forwarding —
            it's a Python-side organising layer only.
        usage_en: English usage block printed for --help / no-args.
        usage_zh: Traditional Chinese usage block.
        forwarded_subcommands: Subcommands forwarded as the first arg
            even when pass_subcommand is False — for a binary whose
            default mode takes flags directly but which also has real
            subcommands (da-guard: `defaults-impact` is stripped,
            `served-values` and `effective` are forwarded).

    Notes:
        Language detection is deferred to message-build time
        (re-reads $DA_LANG / $LC_ALL / $LANG on every call) so tests
        and shells that toggle DA_LANG mid-process see the change.
    """
    binary_name: str
    cli_alias: str
    binary_flag: str
    env_var: str
    subcommands: set
    pass_subcommand: bool
    usage_en: str
    usage_zh: str
    forwarded_subcommands: frozenset = frozenset()

    # ------------------------------------------------------------------
    # Internal helpers — kept private so shims and tests stay decoupled
    # from the message templating; only dispatch() is the public surface.
    # ------------------------------------------------------------------

    def _msg(self, en: str, zh: str) -> str:
        return zh if detect_cli_lang() == "zh" else en

    def _resolve_binary(
        self, args: list[str]
    ) -> tuple[str | None, list[str]]:
        """Return (binary_path_or_None, args_with_binary_flag_stripped).

        Walks args looking for self.binary_flag in either form
        (`--flag value` or `--flag=value`), strips the flag pair, and
        captures the explicit override path. Falls back through env
        var, then $PATH lookup. Trailing bare flag without a value is
        silently dropped — downstream would have rejected it anyway.
        """
        cleaned: list[str] = []
        explicit: str | None = None
        eq_form = self.binary_flag + "="
        i = 0
        while i < len(args):
            a = args[i]
            if a == self.binary_flag:
                if i + 1 >= len(args):
                    i += 1
                    continue
                explicit = args[i + 1]
                i += 2
                continue
            if a.startswith(eq_form):
                explicit = a.split("=", 1)[1]
                i += 1
                continue
            cleaned.append(a)
            i += 1

        if explicit:
            return (explicit if _may_be_file(explicit) else None), cleaned
        env_override = os.environ.get(self.env_var, "").strip()
        if env_override:
            return (env_override if _may_be_file(env_override) else None), cleaned
        return shutil.which(self.binary_name), cleaned

    def resolve_binary(self, explicit: str | None = None) -> str | None:
        """The binary path by the resolution order — explicit path, then
        $<env_var>, then $PATH — or None when the step that applies names
        no existing file. Public so a library calling the binary resolves
        it exactly as the da-tools subcommand does: it IS _resolve_binary,
        fed the explicit path the way the flag would carry it."""
        args = [self.binary_flag, explicit] if explicit else []
        return self._resolve_binary(args)[0]

    def _recover_explicit_attempt(
        self, argv: list[str]
    ) -> str | None:
        """Recover the explicit binary path the user attempted (if any),
        for the missing-binary error message. Peeks at the original argv
        before _resolve_binary's stripping pass."""
        eq_form = self.binary_flag + "="
        for i, a in enumerate(argv):
            if a == self.binary_flag and i + 1 < len(argv):
                return argv[i + 1]
            if a.startswith(eq_form):
                return a.split("=", 1)[1]
        return None

    def _print_binary_missing(
        self, explicit_attempt: str | None
    ) -> None:
        """Print friendly missing-binary error to stderr."""
        print(self.binary_missing_message(explicit_attempt), file=sys.stderr)

    def binary_missing_message(self, explicit_attempt: str | None) -> str:
        """The missing-binary error text (resolution order + install
        hints, or the explicit path that was not found)."""
        bn = self.binary_name
        if explicit_attempt:
            # Quote the path manually, NOT with !r. repr() escapes backslashes,
            # so a Windows path C:\x\bin renders as 'C:\\x\\bin' — confusing for
            # the user (looks like doubled separators) and it differs from the raw
            # path the user typed. Manual quotes show the boundary without escaping
            # (POSIX paths are unchanged — repr added no escapes there either).
            return self._msg(
                f"Error: {bn} binary not found "
                f"at '{explicit_attempt}'.\n",
                f"錯誤: 在 '{explicit_attempt}' 找不到 {bn} 執行檔。\n"
            )

        return self._msg(
            f"Error: {bn} binary not found.\n"
            "Resolution order:\n"
            f"  1. {self.binary_flag} <path>\n"
            f"  2. ${self.env_var} env var\n"
            f"  3. {bn} on $PATH\n"
            "\n"
            "Install options:\n"
            "  - Download from "
            "https://github.com/vencil/Dynamic-Alerting-Integrations/releases\n"
            "    (look for tools/v* release assets when v2.8.0 ships)\n"
            "  - Build from source (from a checkout of the repository root;\n"
            "    the script holds the shipped build flags):\n"
            "      sh scripts/ops/go_build.sh components/threshold-exporter/app \\\n"
            f"          ./cmd/{bn} /usr/local/bin/{bn}\n",
            f"錯誤: 找不到 {bn} 執行檔。\n"
            "解析順序:\n"
            f"  1. {self.binary_flag} <path>\n"
            f"  2. ${self.env_var} 環境變數\n"
            f"  3. PATH 中的 {bn}\n"
            "\n"
            "安裝方式:\n"
            "  - 從 "
            "https://github.com/vencil/Dynamic-Alerting-Integrations/releases"
            " 下載\n"
            "    (v2.8.0 釋出後請看 tools/v* release assets)\n"
            "  - 從原始碼編譯（在 repo 根目錄的 checkout 執行；腳本帶出貨用的建置旗標）:\n"
            "      sh scripts/ops/go_build.sh components/threshold-exporter/app \\\n"
            f"          ./cmd/{bn} /usr/local/bin/{bn}\n"
        )

    # ------------------------------------------------------------------
    # Public surface
    # ------------------------------------------------------------------

    def dispatch(self, argv: list[str]) -> int:
        """Dispatch da-tools <cli_alias> args to the Go binary.

        Args:
            argv: Args after the cli_alias word. entrypoint.py drops
                the alias before forwarding here. The first element
                MUST be the subcommand (or a help flag).

        Returns:
            Go binary's exit code on success path. ``2`` on caller
            errors (unknown subcommand, missing binary, OSError during
            exec). Help / no-args returns ``0``.
        """
        if not argv or argv[0] in ("-h", "--help", "help"):
            print(self._msg(self.usage_en, self.usage_zh))
            return 0

        subcmd = argv[0]
        if subcmd not in self.subcommands:
            available = ", ".join(sorted(self.subcommands))
            print(self._msg(
                f"Error: unknown {self.cli_alias} subcommand "
                f"'{subcmd}'.\n"
                f"Available: {available}\n"
                f"Run `da-tools {self.cli_alias} --help` for usage.\n",
                f"錯誤: 未知的 {self.cli_alias} 子命令 '{subcmd}'。\n"
                f"可用子命令: {available}\n"
                f"執行 `da-tools {self.cli_alias} --help` 查看用法。\n"
            ), file=sys.stderr)
            return _EXIT_CALLER_ERROR

        binary, forward_args = self._resolve_binary(argv[1:])
        if binary is None:
            self._print_binary_missing(
                self._recover_explicit_attempt(argv)
            )
            return _EXIT_CALLER_ERROR

        if self.pass_subcommand or subcmd in self.forwarded_subcommands:
            cmd = [binary, subcmd] + forward_args
        else:
            cmd = [binary] + forward_args

        try:
            # Streamed to the user as it comes, through the output filter
            # (#4626): the binary prints the file names and tenant keys of
            # an operator's tree as they are. No timeout: orchestration
            # across thousands of tenant configs / 10K rules can
            # legitimately take 10+ minutes; user CTRL-C is the contract.
            return _lib_compat.relay_child(cmd)
        except _lib_compat.RelayOutputError:
            raise  # this process's own stdout / stderr: _lib_exitcodes says so
        except FileNotFoundError:
            # Race: binary disappeared between resolve and exec. Treat
            # as missing.
            self._print_binary_missing(binary)
            return _EXIT_CALLER_ERROR
        except OSError as e:
            print(self._msg(
                f"Error: failed to execute "
                f"{self.binary_name}: {e}\n",
                f"錯誤: 執行 {self.binary_name} 失敗: {e}\n"
            ), file=sys.stderr)
            return _EXIT_CALLER_ERROR


#: da-guard as every caller finds it — the resolution (``--da-guard-binary``,
#: ``$DA_GUARD_BINARY``, ``$PATH``) and the missing-binary message. The
#: libraries that run da-guard themselves (`_lib_parse_tree`,
#: `_lib_tenant_values`) resolve it here, so no library imports the
#: ``da-tools guard`` shim in ops/ (tests/shared/test_lib_import_direction.py).
#: ``ops/guard_dispatch.py`` is this plus its subcommands and help
#: (``dataclasses.replace``); it holds no subcommand of its own, so its
#: ``dispatch`` refuses every one.
DA_GUARD = GoBinaryDispatcher(
    binary_name="da-guard",
    cli_alias="guard",
    binary_flag="--da-guard-binary",
    env_var=DA_GUARD_ENV,
    subcommands=set(),
    pass_subcommand=False,
    usage_en="",
    usage_zh="",
)
