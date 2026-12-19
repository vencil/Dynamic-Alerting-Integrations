#!/usr/bin/env python3
"""
Add YAML front matter to documentation files for MkDocs/Docusaurus integration.

Scans .md files in docs/, rule-packs/, and root level, adding front matter with:
- title (extracted from filename or first H1)
- tags (assigned by file pattern)
- audience (assigned by file pattern)
- version (extracted from content or the platform version in AGENTS.md)
- lang (zh/en based on filename)

Supports --check and --dry-run modes.
"""

import os
import re
import sys
import fnmatch
import logging
from pathlib import Path
from typing import Dict, List, Tuple, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_paths import classify_path  # noqa: E402  (#3276)
from _lib_versions import PLATFORM_VERSION_DOC, read_platform_version  # noqa: E402  (#5022)

# Files/paths excluded from front matter scanning.
#
# ⛔ This is a WRITE-SAFETY list, not the document-counting one. It happens to
# name the same three paths as
# `lint/_version_patterns.DOCS_TREE_SYMLINK_ALIAS_PATHS`, and it deliberately
# does NOT import it: that constant answers "would counting this twice inflate
# a total", this list answers "would writing to this corrupt a symlink proxy"
# (dev-rules #11). The two happen to coincide today; coupling them would make a
# future entry in either one silently change the other tool's behaviour.
#
# ⚠️ Load-bearing only where the aliases are NOT real symlinks.
# `find_markdown_files` skips `Path.is_symlink()` before consulting this list,
# so on a checkout with symlink support this list is inert; on one that
# materialises them as path stubs (a Windows checkout — including the one
# bind-mounted into this repo's dev container, where `is_symlink()` is False)
# it is the only thing that skips them. Measured on `2654e395` by emptying the
# set: real-symlink tree delta 0 (258 -> 258), Windows tree delta 3
# (258 -> 261, exactly the three).
EXCLUDE_RELATIVE_PATHS = {
    "docs/CHANGELOG.md",       # symlink -> ../CHANGELOG.md
    "docs/README-root.md",     # symlink -> ../README.md
    "docs/README-root.en.md",  # symlink -> ../README.en.md
}
EXCLUDE_PATH_PREFIXES = (
    "docs/includes/",          # snippet fragments, not full docs
)
EXCLUDE_PATH_GLOBS = (
    "docs/internal/_resume-*.md",  # session resume drafts
)

logging.basicConfig(
    level=logging.INFO,
    format='%(levelname)s: %(message)s'
)
logger = logging.getLogger(__name__)

# Tag and audience assignments by file pattern
TAG_ASSIGNMENTS = {
    r'architecture-and-design': {
        'tags': ['architecture', 'core-design'],
        'audience': ['platform-engineer']
    },
    r'benchmarks': {
        'tags': ['performance', 'benchmarks'],
        'audience': ['platform-engineer', 'sre']
    },
    r'governance-security': {
        'tags': ['governance', 'security', 'audit'],
        'audience': ['platform-engineer', 'security']
    },
    r'troubleshooting': {
        'tags': ['troubleshooting', 'operations'],
        'audience': ['platform-engineer', 'sre', 'tenant']
    },
    r'migration-engine': {
        'tags': ['migration', 'ast-engine'],
        'audience': ['platform-engineer', 'devops']
    },
    r'migration-guide': {
        'tags': ['migration', 'getting-started'],
        'audience': ['tenant', 'devops']
    },
    r'byo-prometheus': {
        'tags': ['integration', 'prometheus', 'byop'],
        'audience': ['platform-engineer', 'sre']
    },
    r'byo-alertmanager': {
        'tags': ['integration', 'alertmanager'],
        'audience': ['platform-engineer', 'sre']
    },
    r'shadow-monitoring-sop': {
        'tags': ['migration', 'shadow-monitoring', 'sop'],
        'audience': ['sre', 'platform-engineer']
    },
    r'gitops-deployment': {
        'tags': ['gitops', 'deployment', 'ci-cd'],
        'audience': ['platform-engineer', 'devops']
    },
    r'federation-integration': {
        'tags': ['federation', 'multi-cluster'],
        'audience': ['platform-engineer']
    },
    r'custom-rule-governance': {
        'tags': ['governance', 'custom-rules'],
        'audience': ['platform-engineer']
    },
    r'context-diagram': {
        'tags': ['architecture', 'context-diagram'],
        'audience': ['all']
    },
    r'getting-started/for-platform-engineers': {
        'tags': ['getting-started', 'platform-setup'],
        'audience': ['platform-engineer']
    },
    r'getting-started/for-domain-experts': {
        'tags': ['getting-started', 'domain-config'],
        'audience': ['domain-expert']
    },
    r'getting-started/for-tenants': {
        'tags': ['getting-started', 'tenant-onboard'],
        'audience': ['tenant']
    },
    r'scenarios/alert-routing-split': {
        'tags': ['scenario', 'routing', 'dual-perspective'],
        'audience': ['platform-engineer']
    },
    r'internal/test-coverage-matrix': {
        'tags': ['scenario', 'testing', 'maintenance'],
        'audience': ['platform-engineer', 'sre']
    },
    r'scenarios/shadow-monitoring-cutover': {
        'tags': ['scenario', 'shadow-monitoring', 'cutover'],
        'audience': ['sre', 'devops']
    },
    r'scenarios/multi-cluster-federation': {
        'tags': ['scenario', 'federation', 'multi-cluster'],
        'audience': ['platform-engineer']
    },
    r'scenarios/tenant-lifecycle': {
        'tags': ['scenario', 'tenant-lifecycle'],
        'audience': ['all']
    },
    r'docs/README': {
        'tags': ['index', 'navigation'],
        'audience': ['all']
    },
    r'rule-packs/README': {
        'tags': ['rule-packs', 'reference'],
        'audience': ['all']
    },
    r'rule-packs/ALERT-REFERENCE': {
        'tags': ['alerts', 'reference', 'rule-packs'],
        'audience': ['tenant', 'sre']
    },
}

ROOT_LEVEL_PATTERNS = {
    r'^README\.': {
        'tags': ['overview', 'introduction'],
        'audience': ['all']
    },
    r'^CHANGELOG': {
        'tags': ['changelog', 'releases'],
        'audience': ['all']
    },
}


def detect_language(filepath: str) -> str:
    """Detect language from filename: .en.md -> en, else zh"""
    if filepath.endswith('.en.md'):
        return 'en'
    return 'zh'


def extract_version(filepath: str, base_dir: str) -> str:
    """Extract version from file content or fallback to v1.13.0"""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read(2000)  # Read first 2000 chars
            match = re.search(r'v(\d+\.\d+\.\d+)', content)
            if match:
                return f'v{match.group(1)}'
    except OSError:
        pass

    # Fallback: the platform version, read by the shared reader from the
    # project-overview sentence (#5022: AGENTS.md, not CLAUDE.md).
    try:
        version = read_platform_version(
            default="", doc=Path(base_dir) / PLATFORM_VERSION_DOC)
    except (OSError, UnicodeDecodeError):
        version = ""
    if version:
        return version

    return 'v1.13.0'


def extract_title(filepath: str, filename: str) -> str:
    """Extract title from first H1 or use filename"""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line.startswith('# ') and not line.startswith('##'):
                    title = line[2:].strip()
                    return title
    except OSError:
        pass

    # Fallback: use filename without extension
    name = filename.replace('.md', '').replace('.en', '')
    # Convert kebab-case to Title Case
    title = ' '.join(word.capitalize() for word in name.split('-'))
    return title


def get_tags_and_audience(filepath: str) -> Tuple[List[str], List[str]]:
    """Get tags and audience for a file based on pattern matching"""
    # Normalize path separators
    check_path = filepath.replace(os.sep, '/')

    # Check root-level patterns first
    filename = Path(filepath).name
    for pattern, config in ROOT_LEVEL_PATTERNS.items():
        if re.match(pattern, filename):
            return config['tags'], config['audience']

    # Check tag assignments
    for pattern, config in TAG_ASSIGNMENTS.items():
        if re.search(pattern, check_path):
            return config['tags'], config['audience']

    # Default fallback
    return ['documentation'], ['all']


def has_frontmatter(filepath: str) -> bool:
    """Check if file already has YAML front matter"""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            first_line = f.readline().strip()
            return first_line == '---'
    except OSError:
        return False


def read_file_content(filepath: str) -> str:
    """Read file content safely"""
    with open(filepath, 'r', encoding='utf-8') as f:
        return f.read()


def write_file_content(filepath: str, content: str) -> None:
    """Write file content (UTF-8, LF), atomically, through the artifact
    entry (#3981). The file ends up with the mode git would check it out
    with — its owner-execute bit is kept, nothing else of the old mode."""
    # Imported here, not at the top: `_lib_io` imports PyYAML, and the
    # read-only modes run where there is none (docs-ci runs `--check`).
    from _lib_io import write_repo_artifact  # noqa: E402, PLC0415
    write_repo_artifact(filepath, content)


def write_files_content(items: List[Tuple[str, str]]) -> None:
    """Write every ``(filepath, content)`` as :func:`write_file_content`
    does — but only once each one has been judged writable (#4250): a
    read-only later file no longer leaves the earlier ones rewritten."""
    from _lib_io import write_repo_artifacts  # noqa: E402, PLC0415  (as above)
    write_repo_artifacts(items)


def generate_frontmatter(title: str, tags: List[str], audience: List[str],
                        version: str, lang: str) -> str:
    """Generate YAML front matter block"""
    tags_str = ', '.join(f'"{tag}"' if ' ' in tag else tag for tag in tags)
    audience_str = ', '.join(f'"{aud}"' if ' ' in aud else aud for aud in audience)

    return (
        f'---\n'
        f'title: "{title}"\n'
        f'tags: [{tags_str}]\n'
        f'audience: [{audience_str}]\n'
        f'version: {version}\n'
        f'lang: {lang}\n'
        f'---\n'
    )


def process_file(filepath: str, base_dir: str, dry_run: bool = False) -> Tuple[bool, str]:
    """
    Process a single file, adding front matter if needed.

    Returns: (was_modified, message)
    """
    frontmatter = frontmatter_for(filepath, base_dir)
    if frontmatter is None:
        return False, f"Already has front matter: {filepath}"
    new_content = frontmatter + read_file_content(filepath)
    if dry_run:
        return True, f"Would add front matter to: {filepath}\n{frontmatter}"
    write_file_content(filepath, new_content)
    return True, f"Added front matter to: {filepath}"


def frontmatter_for(filepath: str, base_dir: str) -> Optional[str]:
    """The front matter block *filepath* needs, or None when it has one."""
    if has_frontmatter(filepath):
        return None

    # Extract metadata
    filename = Path(filepath).name
    lang = detect_language(filepath)
    version = extract_version(filepath, base_dir)
    title = extract_title(filepath, filename)
    tags, audience = get_tags_and_audience(filepath)

    # Generate front matter
    return generate_frontmatter(title, tags, audience, version, lang)


def _is_excluded(rel_path: str) -> bool:
    """Return True if this relative path should be skipped entirely.

    Uses forward-slash form for cross-platform glob matching so behaviour
    matches doc_coverage.py (which normalizes to POSIX-style paths).
    """
    rel_posix = rel_path.replace(os.sep, "/")
    if rel_posix in EXCLUDE_RELATIVE_PATHS:
        return True
    for prefix in EXCLUDE_PATH_PREFIXES:
        if rel_posix.startswith(prefix):
            return True
    for pattern in EXCLUDE_PATH_GLOBS:
        if fnmatch.fnmatchcase(rel_posix, pattern):
            return True
    return False


def find_markdown_files(base_dir: str) -> List[str]:
    """Find all .md files in docs/, rule-packs/, and root.

    Skips:
    - Symlinks (which on FUSE mounts may be materialized as plain-text
      proxy files containing the target path; writing through them
      would corrupt the proxy without affecting the real file).
    - Files in EXCLUDE_* lists, for parity with doc_coverage.py.
    """
    md_files = []

    base_path = Path(base_dir)
    docs_root = base_path / 'docs'
    rule_packs_root = base_path / 'rule-packs'
    scan_dirs = [docs_root, rule_packs_root, base_path]  # last = root level

    for scan_dir in scan_dirs:
        if not scan_dir.is_dir():
            continue

        for root, dirs, files in os.walk(scan_dir):
            # Skip node_modules and hidden dirs
            dirs[:] = [d for d in dirs if not d.startswith('.') and d != 'node_modules']

            root_path = Path(root)
            for file in files:
                if not file.endswith('.md'):
                    continue
                filepath = root_path / file

                # Skip symlinks — never write through them.
                if filepath.is_symlink():
                    continue

                # Only include if in expected locations
                in_scope = (
                    str(filepath).startswith(str(docs_root)) or
                    str(filepath).startswith(str(rule_packs_root)) or
                    (filepath.parent == base_path and
                     file in ['README.md', 'README.en.md', 'CHANGELOG.md'])
                )
                if not in_scope:
                    continue

                # Apply shared exclusion list.
                rel_path = str(filepath.relative_to(base_path))
                if _is_excluded(rel_path):
                    continue

                md_files.append(str(filepath))

    # Dedup: base_dir scan walks into docs/ and rule-packs/ too, so the
    # same file can be collected multiple times. Use a set keyed on the
    # canonical path, then re-sort.
    return sorted(set(str(Path(p).resolve()) for p in md_files))


def main():
    """CLI entry point: Add YAML front matter to documentation files for MkDocs/Docusaurus integration."""
    parser = ToolArgumentParser(
        description='Add YAML front matter to documentation files'
    )
    parser.add_argument('--check', action='store_true',
                       help='Report files missing front matter and exit with code 1 if any found')
    parser.add_argument('--dry-run', action='store_true',
                       help='Show what would be added without modifying files')
    parser.add_argument('--base-dir', default=os.getcwd(),
                       help='Base directory to scan (default: current directory)')

    args = parser.parse_args()
    if not (args.check or args.dry_run):
        # The one mode that writes; see `write_file_content` for why the
        # import is here.
        from _lib_io import exit_on_output_write_error  # noqa: E402, PLC0415
        return exit_on_output_write_error(_run)(args)
    return _run(args)


def _run(args):
    # #3276: the shared judgement of a caller-given path — of the string the
    # caller gave (#3406): `Path('')` is `.`, so `''` (an unset shell
    # variable) judged after it was the current directory, scanned and
    # rewritten at rc 0. Judged raw, `''` is named as `''`.
    problem = classify_path(args.base_dir, "dir", lang="en", flag="--base-dir")
    if problem is not None:
        word = "not found" if problem.missing else "not usable"
        logger.error(f"Base directory {word}: {problem.message}")
        return EXIT_CALLER_ERROR
    base_dir = str(Path(args.base_dir).resolve())

    # Find all markdown files
    md_files = find_markdown_files(base_dir)
    logger.info(f"Found {len(md_files)} markdown files")

    if not md_files:
        logger.warning("No markdown files found")
        return EXIT_OK

    # Process files.
    # NOTE: --check is a *reporting* mode: it must never write.
    # We coerce dry_run=True whenever --check is set, so the loop below
    # takes process_file()'s read-only branch regardless of --dry-run.
    read_only = args.dry_run or args.check
    modified_count = 0
    missing_frontmatter = []

    if not read_only:
        # #4250: every file is rendered, and every one judged writable,
        # before the first is written; each is named once all are.
        pending = []
        # Two names of one file (a hard link) are one `(st_dev, st_ino)`:
        # the first name's front matter is the one written, as when the
        # second name, read after that write, already had one.
        seen = set()
        for filepath in md_files:
            st = os.stat(filepath)
            if (st.st_dev, st.st_ino) in seen:
                logger.debug(f"Already has front matter: {filepath}")
                continue
            seen.add((st.st_dev, st.st_ino))
            frontmatter = frontmatter_for(filepath, base_dir)
            if frontmatter is None:
                logger.debug(f"Already has front matter: {filepath}")
            else:
                pending.append((filepath, frontmatter + read_file_content(filepath)))
        write_files_content(pending)
        for filepath, _content in pending:
            logger.info(f"Added front matter to: {filepath}")
        logger.info(f"Successfully processed {len(pending)} files")
        return EXIT_OK

    for filepath in md_files:
        was_modified, message = process_file(filepath, base_dir, dry_run=read_only)

        if was_modified:
            modified_count += 1
            # In read-only mode (check/dry-run), process_file returns
            # "Would add..." message and does not touch disk.
            logger.info(message)
        else:
            if args.check:
                # For check mode, only report files missing frontmatter
                pass
            else:
                logger.debug(message)

    # Count files without front matter for check mode
    if args.check:
        missing_count = 0
        for filepath in md_files:
            if not has_frontmatter(filepath):
                missing_count += 1
                logger.warning(f"Missing front matter: {filepath}")

        if missing_count > 0:
            logger.error(f"Found {missing_count} files missing front matter")
            return EXIT_VIOLATION
        else:
            logger.info("All files have front matter")
            return EXIT_OK

    # Dry run: report what would be done (the writing mode returned above).
    logger.info(f"Dry run: would modify {modified_count} files")
    return EXIT_OK


if __name__ == '__main__':
    import _lib_exitcodes
    _lib_exitcodes.run(main)
