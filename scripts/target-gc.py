#!/usr/bin/env python3
"""target-gc.py — conservative, post-gate cleanup of Cargo target directories.

WHY
---
Cargo has no native size limit for target/, and nothing ever removes stale
artefacts: every feature combination, profile, target triple and rustc version
leaves its outputs behind. The [profile.dev] snippet in Cargo.toml (line-tables-only
debug info, none for dependencies) shrinks new builds; this script bounds the
total by evicting old untouched Cargo artefacts after successful build gates.

SAFETY
------
- Only the canonical Cargo roots <repo>/target and <repo>/target/rune are
  eligible. Each root is validated (manifest + CACHEDIR.TAG or profile dir)
  and never reached through a symlink.
- Protected subtrees are never scanned or pruned: target/tools,
  target/web-tools (including cargo-install), target/rune-bound, output/,
  target/rune-* staging directories and any non-Cargo top-level directory.
  Only Cargo profile directories and target-triple directories are walked.
- Fail-closed active-build detection: cargo/rustc processes are inspected with
  their working directory and environment. Relative --manifest-path,
  --target-dir (every occurrence), --config build.target-dir (every
  occurrence, both CLI forms) and CARGO_TARGET_DIR / CARGO_BUILD_TARGET_DIR
  values are resolved against the process CWD; a --config file argument
  (any non-assignment value) blocks fail-closed. If inspection or the CWD
  is unavailable, deletion is refused.
- Hardlink-correct accounting: unique inode bytes are counted once; a group of
  hardlinks is evictable only when every link is inside the scanned root and
  old enough, and freed bytes are credited only after the final unlink.
- Whole regular files only, untouched for at least --min-age-days (default 7),
  oldest first, stopping as soon as the threshold is reached. Symlinks and
  Cargo metadata/lock files are never deleted.
- A per-root flock prevents concurrent GC runs. --dry-run changes nothing.

USAGE
-----
  scripts/target-gc.py [--max-gb N] [--min-age-days N] [--repo-root DIR]
                       [--target-dir DIR] [--dry-run] [--self-test]

Defaults: max from $TARGET_GC_MAX_GB or 5 GiB; min age 7 days.

Exit status: 0 for a clean run (including "below threshold", "lock held" or
"active build — refused"), 2 for invalid input / validation / process-inspection
failure. Gate hooks treat non-zero as advisory so they never change a gate's
own exit status.
"""

from __future__ import annotations

import argparse
import fcntl
import math
import os
import re
import shlex
import stat
import subprocess
import sys
import time
import unittest
from dataclasses import dataclass, field

CACHEDIR_SIGNATURE = "Signature: 8a477f597d28d172789f06886806bc55"
DEFAULT_MAX_GB = 5.0
DEFAULT_MIN_AGE_DAYS = 7.0
PROCESS_TIMEOUT_S = 10

# Subtrees of <repo>/target that belong to pinned tools, machine-local output,
# browser staging or other non-Cargo artefacts. Never scan or prune them.
PROTECTED_TOP_LEVEL = frozenset({"tools", "web-tools", "rune-bound", "rune", "output"})
PROTECTED_FILES = frozenset({".target-gc.lock", ".cargo-lock", "CACHEDIR.TAG", ".rustc_info.json"})
CARGO_PROFILES = frozenset({"debug", "release"})
TRIPLE_RE = re.compile(r"^[a-z0-9_]+-[a-z0-9_]+-[a-z0-9_]+(-[a-z0-9_]+)*$")
PROFILE_SECTION_RE = re.compile(r"^\s*\[profile\.([A-Za-z0-9_-]+)\]", re.MULTILINE)


def log(msg: str) -> None:
    print(f"[{time.strftime('%F %T')}] target-gc: {msg}", flush=True)


def norm(path: str) -> str:
    """Normalise a path without resolving symlinks (synthetic fixtures may not exist)."""
    return os.path.normpath(os.path.abspath(path))


def is_within(path: str, parent: str) -> bool:
    """True when path == parent or path is below parent (both normalised)."""
    try:
        return os.path.commonpath([path, parent]) == parent
    except ValueError:
        return False


def resolve_relative(value: str, base: str) -> str:
    """Resolve a possibly relative process argument against its working directory."""
    return value if os.path.isabs(value) else norm(os.path.join(base, value))


@dataclass(frozen=True)
class TargetRoot:
    name: str
    path: str
    manifest: str
    profiles: frozenset[str]


@dataclass(frozen=True)
class FileEntry:
    path: str
    mtime: float
    size: int
    dev: int
    ino: int
    nlink: int


@dataclass
class InodeGroup:
    dev: int
    ino: int
    size: int
    nlink: int
    entries: list[FileEntry] = field(default_factory=list)

    @property
    def has_external_links(self) -> bool:
        return len(self.entries) < self.nlink


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    command: str
    cwd: str | None = None
    environ: dict[str, str] = field(default_factory=dict)


def cargo_profile_dirs(manifest: str) -> frozenset[str]:
    """Profile output directory names declared by a Cargo manifest."""
    dirs = set(CARGO_PROFILES)
    try:
        with open(manifest, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return frozenset(dirs)
    for name in PROFILE_SECTION_RE.findall(text):
        dirs.add("debug" if name == "dev" else name)
    return frozenset(dirs)


def canonical_roots(repo_root: str) -> list[TargetRoot]:
    """The two canonical Cargo target roots; pinned tool installs are excluded."""
    root = norm(repo_root)
    root_target = norm(os.path.join(root, "target"))
    rune_manifest = norm(os.path.join(root, "apps/rune/Cargo.toml"))
    return [
        TargetRoot(
            "root",
            root_target,
            norm(os.path.join(root, "Cargo.toml")),
            cargo_profile_dirs(norm(os.path.join(root, "Cargo.toml"))),
        ),
        TargetRoot(
            "target/rune",
            norm(os.path.join(root_target, "rune")),
            rune_manifest,
            cargo_profile_dirs(rune_manifest),
        ),
    ]


def _is_dir_not_symlink(path: str) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _cachedir_tag_valid(path: str) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return CACHEDIR_SIGNATURE in handle.readline()
    except OSError:
        return False


def allowed_top_level_dirs(root_path: str, profiles: frozenset[str]) -> list[str]:
    """Only Cargo profile and target-triple directories are eligible for pruning."""
    allowed: list[str] = []
    try:
        names = sorted(os.listdir(root_path))
    except OSError:
        return allowed
    for name in names:
        if name in PROTECTED_TOP_LEVEL or name.startswith(".") or name.startswith("rune-"):
            continue
        path = norm(os.path.join(root_path, name))
        if not _is_dir_not_symlink(path):
            continue
        if name in profiles:
            allowed.append(path)
            continue
        if TRIPLE_RE.match(name):
            try:
                children = os.listdir(path)
            except OSError:
                continue
            if any(child in profiles and _is_dir_not_symlink(os.path.join(path, child))
                   for child in children):
                allowed.append(path)
    return allowed


def validate_root(root: TargetRoot, repo_root: str) -> tuple[bool, str]:
    """Fail closed unless the directory is a real, Cargo-owned canonical root."""
    if not _is_dir_not_symlink(root.path):
        return False, f"{root.path} is missing or a symlink"
    if not os.path.isfile(root.manifest):
        return False, f"expected manifest {root.manifest} is missing"
    tag = norm(os.path.join(root.path, "CACHEDIR.TAG"))
    cargo_dirs = allowed_top_level_dirs(root.path, root.profiles)
    if not (_cachedir_tag_valid(tag) or cargo_dirs):
        return False, f"{root.path} has no Cargo marker (CACHEDIR.TAG or profile dir)"
    canonical = {
        norm(os.path.join(repo_root, "target")),
        norm(os.path.join(repo_root, "target", "rune")),
    }
    if root.path not in canonical:
        return False, f"{root.path} is not a canonical Cargo target root"
    return True, "ok"


def _protected_name(name: str) -> bool:
    return (
        name in PROTECTED_TOP_LEVEL
        or name.startswith(".")
        or name.startswith("rune-")
    )


def scan_root(
    root_path: str, profiles: frozenset[str], tops: list[str] | None = None
) -> dict[tuple[int, int], InodeGroup]:
    """Collect regular files under allowed Cargo subtrees, grouped by inode."""
    groups: dict[tuple[int, int], InodeGroup] = {}
    for top in tops if tops is not None else allowed_top_level_dirs(root_path, profiles):
        for dirpath, dirnames, filenames in os.walk(top, topdown=True, followlinks=False):
            dirnames[:] = [
                d for d in dirnames
                if not _protected_name(d) and not os.path.islink(os.path.join(dirpath, d))
            ]
            for name in filenames:
                if name in PROTECTED_FILES:
                    continue
                path = norm(os.path.join(dirpath, name))
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                key = (st.st_dev, st.st_ino)
                group = groups.get(key)
                if group is None:
                    group = InodeGroup(st.st_dev, st.st_ino, st.st_size, st.st_nlink)
                    groups[key] = group
                group.entries.append(
                    FileEntry(path, st.st_mtime, st.st_size, st.st_dev, st.st_ino, st.st_nlink)
                )
    return groups


def _command_tokens(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _token_value(tokens: list[str], flag: str) -> str | None:
    prefix = flag + "="
    for index, token in enumerate(tokens):
        if token.startswith(prefix):
            return token[len(prefix):]
        if token == flag and index + 1 < len(tokens):
            return tokens[index + 1]
    return None


def _config_values(tokens: list[str]) -> list[str]:
    """All `--config` values in order (both `--config X` and `--config=X`).

    Cargo accepts the flag repeatedly; every occurrence counts, so the
    guard must evaluate each one, never just the first.
    """
    values: list[str] = []
    for index, token in enumerate(tokens):
        if token == "--config" and index + 1 < len(tokens):
            values.append(tokens[index + 1])
        elif token.startswith("--config="):
            value = token[len("--config="):]
            if value == "" and index + 1 < len(tokens):
                # Collector join artifact: one argv item `--config= build...`
                # (space after =) rejoins into `--config=` plus the value as
                # separate tokens — reassemble the value.
                values.append(tokens[index + 1])
            else:
                values.append(value)
    return values


_CONFIG_TARGET_DIR_RE = re.compile(r"^build\s*\.\s*target-dir\s*=\s*(.+)$")
_CONFIG_ASSIGNMENT_RE = re.compile(r"^\s*[A-Za-z0-9_-]+(?:\s*\.\s*[A-Za-z0-9_-]+)*\s*=")


def _config_target_dirs(tokens: list[str]) -> list[str]:
    """Every `--config build.target-dir=...` value (spaces around `.`/`=` ok)."""
    found: list[str] = []
    for value in _config_values(tokens):
        match = _CONFIG_TARGET_DIR_RE.match(value.strip())
        if match:
            found.append(match.group(1).strip().strip("\"'"))
    return found


def _config_file_arg(tokens: list[str]) -> str | None:
    """A `--config <path>` argument: may set build.target-dir opaquely.

    Cargo treats a --config value that is not a `key = value` assignment
    as a path to a TOML file (with or without a .toml suffix), which can
    set build.target-dir without showing it on the command line.
    """
    for value in _config_values(tokens):
        if not _CONFIG_ASSIGNMENT_RE.match(value):
            return value
    return None


def _flag_values(tokens: list[str], flag: str) -> list[str]:
    """All values of a repeatable `--flag value` / `--flag=value` option."""
    values: list[str] = []
    prefix = flag + "="
    for index, token in enumerate(tokens):
        if token == flag and index + 1 < len(tokens):
            values.append(tokens[index + 1])
        elif token.startswith(prefix):
            values.append(token[len(prefix):])
    return values


def _is_cargo_process(proc: ProcessInfo) -> bool:
    tokens = _command_tokens(proc.command)
    if not tokens:
        return False
    name = os.path.basename(tokens[0])
    return name in {"cargo", "rustc"} or name.startswith("cargo-")


def _cargo_workspace_target(start: str, stop_at: str) -> str | None:
    """Find the enclosing Cargo workspace target dir, bounded by stop_at."""
    current = start
    while True:
        if os.path.isfile(os.path.join(current, "Cargo.toml")):
            return norm(os.path.join(current, "target"))
        if current == stop_at or current == os.path.dirname(current):
            return None
        current = os.path.dirname(current)


def _conflicts_with_roots(path: str, roots: list[str]) -> bool:
    return any(is_within(path, root) or is_within(root, path) for root in roots)


def _cargo_process_conflict(
    proc: ProcessInfo, repo_root: str, roots: list[str]
) -> str | None:
    """Decide whether one cargo/rustc process can write into any GC root."""
    tokens = _command_tokens(proc.command)
    cwd = norm(proc.cwd) if proc.cwd else None
    base = cwd or repo_root

    explicit_values = [
        *_flag_values(tokens, "--target-dir"),
        *_config_target_dirs(tokens),
        *(
            value
            for value in (
                proc.environ.get("CARGO_TARGET_DIR"),
                proc.environ.get("CARGO_BUILD_TARGET_DIR"),
            )
            if value
        ),
    ]
    if _config_file_arg(tokens) is not None:
        # A --config TOML file can set build.target-dir opaquely; the file
        # may not be readable/ attributable here, so fail closed.
        return "cargo --config file may set a GC-root target dir (fail-closed)"
    explicit_abs: str | None = None
    for explicit in explicit_values:
        # A relative target dir is resolved against the invocation CWD; if the
        # CWD is unknown, also check against the repository root (fail-closed).
        bases = [repo_root] if cwd is None else [cwd, repo_root]
        for candidate_base in bases:
            candidate = resolve_relative(explicit, candidate_base)
            if _conflicts_with_roots(candidate, roots):
                return f"target dir {candidate} is a GC root"
        if explicit_abs is None:
            explicit_abs = resolve_relative(explicit, base)

    manifest_arg = _token_value(tokens, "--manifest-path") or proc.environ.get("CARGO_MANIFEST_DIR")
    manifest_abs = None
    if manifest_arg:
        manifest_abs = (
            norm(manifest_arg) if os.path.isabs(manifest_arg) else resolve_relative(manifest_arg, base)
        )

    # Without a known working directory we cannot prove the process is unrelated.
    if cwd is None:
        return "working directory is unknown (fail-closed)"

    if is_within(cwd, repo_root) and not explicit_abs:
        effective = None
        if manifest_abs:
            effective = _cargo_workspace_target(os.path.dirname(manifest_abs), repo_root)
        if effective is None:
            effective = _cargo_workspace_target(cwd, "/")
        if effective and _conflicts_with_roots(effective, roots):
            return f"working directory {cwd} uses target {effective}"

    if manifest_abs and not explicit_abs:
        effective = _cargo_workspace_target(os.path.dirname(manifest_abs), "/")
        if effective and _conflicts_with_roots(effective, roots):
            return f"manifest {manifest_abs} uses target {effective}"

    # rustc and build scripts receive absolute/relative output paths on the command line.
    for token in tokens:
        if not ("/" in token or token.endswith(".toml")):
            continue
        candidate = resolve_relative(token, cwd)
        if _conflicts_with_roots(candidate, roots):
            return f"command references {candidate}"
    for root in roots:
        if root in proc.command:
            return "command mentions a GC root"
    return None


def active_build_block(
    processes: list[ProcessInfo] | None, repo_root: str, roots: list[str]
) -> str | None:
    """Return a reason when any cargo/rustc process may write into a GC root."""
    if processes is None:
        return "active-process inspection unavailable (fail-closed)"
    for proc in processes:
        if not _is_cargo_process(proc):
            continue
        reason = _cargo_process_conflict(proc, repo_root, roots)
        if reason:
            return f"pid {proc.pid}: {reason}"
    return None


def _read_text(path: str) -> bytes | None:
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return None


def _collect_proc() -> list[ProcessInfo] | None:
    """Linux /proc inspection (command, cwd, environment)."""
    try:
        pids = sorted(
            int(name) for name in os.listdir("/proc") if name.isdigit()
        )
    except OSError:
        return None
    if not pids:
        return None
    processes: list[ProcessInfo] = []
    for pid in pids:
        raw = _read_text(f"/proc/{pid}/cmdline")
        if raw is None:
            return None
        args = [arg.decode("utf-8", "replace") for arg in raw.split(b"\0") if arg]
        if not args:
            continue
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            cwd = None
        environ: dict[str, str] = {}
        env_raw = _read_text(f"/proc/{pid}/environ")
        if env_raw:
            for item in env_raw.split(b"\0"):
                if b"=" in item:
                    key, value = item.split(b"=", 1)
                    if key in {b"CARGO_TARGET_DIR", b"CARGO_BUILD_TARGET_DIR", b"CARGO_MANIFEST_DIR"}:
                        environ[key.decode()] = value.decode("utf-8", "replace")
        processes.append(ProcessInfo(pid, " ".join(args), cwd, environ))
    return processes


def _ps_output(args: list[str]) -> str | None:
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=PROCESS_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _collect_ps() -> list[ProcessInfo] | None:
    """POSIX ps/lsof inspection for systems without /proc (macOS)."""
    listing = _ps_output(["ps", "-axww", "-o", "pid=,command="])
    if listing is None:
        return None
    processes: list[ProcessInfo] = []
    for line in listing.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        pid = int(parts[0])
        command = parts[1]
        cwd = None
        environ: dict[str, str] = {}
        tokens = _command_tokens(command)
        if tokens and (
            os.path.basename(tokens[0]) in {"cargo", "rustc"}
            or os.path.basename(tokens[0]).startswith("cargo-")
        ):
            lsof = _ps_output(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
            if lsof:
                for entry in lsof.splitlines():
                    if entry.startswith("n") and len(entry) > 1:
                        cwd = entry[1:]
                        break
            env_listing = _ps_output(["ps", "eww", "-p", str(pid), "-o", "command="])
            if env_listing:
                for token in env_listing.split():
                    if token.startswith(
                        ("CARGO_TARGET_DIR=", "CARGO_BUILD_TARGET_DIR=", "CARGO_MANIFEST_DIR=")
                    ):
                        key, value = token.split("=", 1)
                        environ[key] = value
        processes.append(ProcessInfo(pid, command, cwd, environ))
    return processes


def collect_processes() -> list[ProcessInfo] | None:
    """Return a snapshot of all processes, or None when inspection is unavailable."""
    if os.path.isdir("/proc"):
        return _collect_proc()
    return _collect_ps()


def evict_groups(
    groups: dict[tuple[int, int], InodeGroup],
    max_bytes: int,
    now: float,
    min_age_s: float,
    dry_run: bool,
) -> tuple[int, int, int, int]:
    """Evict old, wholly internal inode groups; return (freed, removed, total, eligible)."""
    total = sum(group.size for group in groups.values())
    eligible = [
        group for group in groups.values()
        if not group.has_external_links
        and all(now - entry.mtime >= min_age_s for entry in group.entries)
    ]
    eligible.sort(key=lambda group: min(entry.mtime for entry in group.entries))
    remaining = total
    freed = 0
    removed = 0
    for group in eligible:
        if remaining <= max_bytes:
            break
        ok = True
        for entry in sorted(group.entries, key=lambda item: item.mtime):
            if dry_run:
                removed += 1
                continue
            try:
                os.remove(entry.path)
                removed += 1
            except OSError as exc:
                log(f"WARN: cannot remove {entry.path}: {exc}")
                ok = False
                break
        if ok:
            # Bytes are freed only after the final link of this inode is removed.
            freed += group.size
            remaining -= group.size
    return freed, removed, total, len(eligible)


def prune_empty_dirs(root_path: str, profiles: frozenset[str], tops: list[str] | None = None) -> None:
    for top in tops if tops is not None else allowed_top_level_dirs(root_path, profiles):
        for dirpath, _dirnames, _filenames in os.walk(top, topdown=False, followlinks=False):
            if norm(dirpath) == norm(root_path):
                continue
            try:
                os.rmdir(dirpath)
            except OSError:
                pass


def acquire_lock(root_path: str, dry_run: bool = False) -> int | None:
    """Non-blocking per-root flock. Returns an fd, -1 when dry-run has no lock,
    or None when another GC run holds the lock."""
    path = norm(os.path.join(root_path, ".target-gc.lock"))
    if dry_run and not os.path.exists(path):
        return -1
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        log(f"WARN: cannot open lock {path}: {exc}")
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def run_for_root(
    root: TargetRoot,
    repo_root: str,
    max_bytes: int,
    min_age_s: float,
    dry_run: bool,
    roots: list[str],
    processes: list[ProcessInfo] | None,
) -> int:
    if not os.path.lexists(root.path):
        log(f"{root.name}: absent — nothing to do")
        return 0
    valid, reason = validate_root(root, repo_root)
    if not valid:
        log(f"{root.name}: skipping ({reason})")
        return 2

    fd = acquire_lock(root.path, dry_run)
    if fd is None:
        log(f"{root.name}: another target-gc run is active (lock held) — skipping")
        return 0
    try:
        block = active_build_block(processes, repo_root, roots)
        if block:
            log(f"{root.name}: active Cargo/rustc build detected ({block}) — refusing to delete")
            return 0
        tops = allowed_top_level_dirs(root.path, root.profiles)
        groups = scan_root(root.path, root.profiles, tops)
        files = sum(len(group.entries) for group in groups.values())
        total = sum(group.size for group in groups.values())
        log(f"{root.name}: {total / 1024**3:.2f} GiB of Cargo artefacts "
            f"(limit {max_bytes / 1024**3:g} GiB, {files} files, dry_run={dry_run})")
        if total <= max_bytes:
            log(f"{root.name}: below threshold — nothing to do")
            return 0

        # Re-check immediately before unlinking (TOCTOU mitigation).
        processes = collect_processes()
        block = active_build_block(processes, repo_root, roots)
        if block:
            log(f"{root.name}: active Cargo/rustc build detected ({block}) — refusing to delete")
            return 0
        if processes is None:
            log(f"{root.name}: active-process inspection failed before deletion — refusing to delete")
            return 2

        now = time.time()
        freed, removed, total, eligible = evict_groups(groups, max_bytes, now, min_age_s, dry_run)
        log(f"{root.name}: {'would free' if dry_run else 'freed'} {freed / 1024**3:.2f} GiB "
            f"({removed} files of {eligible} old hardlink groups); "
            f"remaining ~{(total - freed) / 1024**3:.2f} GiB")
        if not dry_run:
            prune_empty_dirs(root.path, root.profiles, tops)
        if total - freed > max_bytes:
            log(f"{root.name}: still above threshold — remaining files are recent, "
                "hardlinked outside this root, or protected")
        return 0
    finally:
        if fd is not None and fd >= 0:
            os.close(fd)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max-gb", type=float,
                    default=float(os.environ.get("TARGET_GC_MAX_GB", str(DEFAULT_MAX_GB))),
                    help="threshold in GiB per canonical root (default: $TARGET_GC_MAX_GB or 5)")
    ap.add_argument("--min-age-days", type=float, default=DEFAULT_MIN_AGE_DAYS,
                    help="never evict files touched more recently (default 7)")
    ap.add_argument("--repo-root", default=None,
                    help="repository root (default: parent of this script's directory)")
    ap.add_argument("--target-dir", default=None,
                    help="restrict to one canonical root (<repo>/target or <repo>/target/rune)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-test", action="store_true",
                    help="run the regression tests next to this script")
    args = ap.parse_args(argv)

    if args.self_test:
        if os.environ.get("TARGET_GC_SELF_TEST_CHILD") == "1":
            return 0  # avoid recursive self-test invocation
        suite = unittest.defaultTestLoader.discover(
            os.path.dirname(os.path.abspath(__file__)), pattern="test_target_gc.py"
        )
        return 0 if unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() else 1

    if not math.isfinite(args.max_gb) or args.max_gb <= 0:
        log("--max-gb must be a positive finite number")
        return 2
    if not math.isfinite(args.min_age_days) or args.min_age_days < 0:
        log("--min-age-days must be a non-negative finite number")
        return 2

    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = norm(args.repo_root or os.path.dirname(script_dir))
    all_roots = canonical_roots(repo_root)
    roots = all_roots
    if args.target_dir:
        wanted = norm(args.target_dir)
        roots = [r for r in all_roots if r.path == wanted]
        if not roots:
            log(f"--target-dir {wanted} is not a canonical Cargo target root "
                f"({', '.join(r.path for r in all_roots)}); refusing to delete")
            return 2
        if not _is_dir_not_symlink(wanted):
            log(f"--target-dir {wanted} is missing or a symlink; refusing to delete")
            return 2

    processes = collect_processes()
    if processes is None:
        log("cannot inspect active processes — refusing to delete")
        return 2
    root_paths = [r.path for r in all_roots]
    block = active_build_block(processes, repo_root, root_paths)
    if block:
        log(f"active Cargo/rustc build detected ({block}) — refusing to delete")
        return 0

    max_bytes = int(args.max_gb * 1024 ** 3)
    min_age_s = args.min_age_days * 86400
    status = 0
    for root in roots:
        code = run_for_root(
            root, repo_root, max_bytes, min_age_s, args.dry_run, root_paths, processes
        )
        status = max(status, code)
    return status


if __name__ == "__main__":
    sys.exit(main())
