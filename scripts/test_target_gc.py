#!/usr/bin/env python3
"""Regression tests for scripts/target-gc.py (stdlib unittest, no Cargo needed)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("target-gc.py")
SPEC = importlib.util.spec_from_file_location("target_gc", SCRIPT)
assert SPEC and SPEC.loader
gc = importlib.util.module_from_spec(SPEC)
sys.modules["target_gc"] = gc
SPEC.loader.exec_module(gc)

OLD_MTIME = time.time() - 30 * 86400
RECENT_MTIME = time.time() - 60


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="gba-target-gc-"))
        self.root = self.tmp / "repo"
        self.target = self.root / "target"
        self.rune_target = self.target / "rune"
        (self.root / "apps/rune").mkdir(parents=True)
        (self.root / "Cargo.toml").write_text("[workspace]\n", encoding="utf-8")
        (self.root / "apps/rune/Cargo.toml").write_text("[package]\n", encoding="utf-8")
        self.target.mkdir()
        self.rune_target.mkdir()
        self.roots = gc.canonical_roots(str(self.root))
        self.root_paths = [r.path for r in self.roots]

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mark_cargo(self, directory: Path) -> None:
        (directory / "CACHEDIR.TAG").write_text(
            "Signature: 8a477f597d28d172789f06886806bc55\n", encoding="utf-8"
        )
        (directory / "debug").mkdir(exist_ok=True)

    def write_old(self, path: Path, size: int = 1024) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        os.utime(path, (OLD_MTIME, OLD_MTIME))
        return path

    def write_recent(self, path: Path, size: int = 1024) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"y" * size)
        os.utime(path, (RECENT_MTIME, RECENT_MTIME))
        return path

    def proc(self, command: str, cwd: str | None = None, **env: str) -> gc.ProcessInfo:
        return gc.ProcessInfo(4242, command, cwd, env)

    def cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--repo-root", str(self.root), *args],
            capture_output=True,
            text=True,
            check=False,
        )


class ProcessGuardTests(Fixture):
    def test_relative_target_dir_and_manifest_path_are_detected(self) -> None:
        processes = [
            self.proc(
                "cargo test --offline --manifest-path apps/rune/Cargo.toml",
                cwd=str(self.root),
                CARGO_TARGET_DIR="target/rune",
            )
        ]
        reason = gc.active_build_block(processes, str(self.root), self.root_paths)
        self.assertIsNotNone(reason, "relative-path Rune build must block GC")
        self.assertIn("GC root", reason or "")

    def test_relative_target_dir_flag_is_detected(self) -> None:
        processes = [self.proc("cargo build --target-dir target/rune", cwd="/tmp")]
        reason = gc.active_build_block(processes, str(self.root), self.root_paths)
        self.assertIsNotNone(reason)

    def test_cwd_relative_target_dir_collision_is_detected(self) -> None:
        # Relative value genuinely resolves into a GC root from the CWD
        # (parent of the repo checkout), not only via the repo-root fallback.
        processes = [
            self.proc("cargo build --target-dir repo/target/rune", cwd=str(self.tmp))
        ]
        self.assertIsNotNone(gc.active_build_block(processes, str(self.root), self.root_paths))

    def test_cargo_build_target_dir_env_is_detected(self) -> None:
        processes = [
            self.proc("cargo build", cwd=str(self.tmp), CARGO_BUILD_TARGET_DIR="repo/target/rune")
        ]
        self.assertIsNotNone(gc.active_build_block(processes, str(self.root), self.root_paths))

    def test_config_target_dir_forms_are_detected(self) -> None:
        for command in (
            "cargo build --config=build.target-dir=repo/target/rune",
            "cargo build --config build.target-dir=repo/target/rune",
        ):
            with self.subTest(command=command):
                processes = [self.proc(command, cwd=str(self.tmp))]
                self.assertIsNotNone(
                    gc.active_build_block(processes, str(self.root), self.root_paths)
                )

    def test_config_file_arg_fails_closed(self) -> None:
        processes = [self.proc("cargo build --config custom.toml", cwd="/tmp/other")]
        self.assertIsNotNone(gc.active_build_block(processes, str(self.root), self.root_paths))

    def test_every_config_occurrence_is_evaluated(self) -> None:
        # Cargo accepts --config repeatedly; only the last target-dir wins,
        # so a benign first value must not mask a colliding later one.
        for command in (
            "cargo build --config build.jobs=2 --config build.target-dir=repo/target/rune",
            "cargo build --config=build.target-dir=/var/tmp/unrelated --config=build.target-dir=repo/target/rune",
            "cargo build --config build.target-dir=repo/target/rune --config build.jobs=2",
        ):
            with self.subTest(command=command):
                processes = [self.proc(command, cwd=str(self.tmp))]
                self.assertIsNotNone(
                    gc.active_build_block(processes, str(self.root), self.root_paths)
                )

    def test_joined_config_value_after_equals_is_reassembled(self) -> None:
        # The /proc collector rejoins argv with spaces: one argv item
        # `--config= build.target-dir=...` arrives as `--config=` plus the
        # assignment as the next token. The guard must still block.
        processes = [
            self.proc("cargo build --config= build.target-dir=repo/target/rune", cwd=str(self.tmp))
        ]
        self.assertIsNotNone(gc.active_build_block(processes, str(self.root), self.root_paths))

    def test_spaced_config_assignment_is_detected(self) -> None:
        processes = [
            self.proc('cargo build --config "build . target-dir = repo/target/rune"', cwd=str(self.tmp))
        ]
        self.assertIsNotNone(gc.active_build_block(processes, str(self.root), self.root_paths))

    def test_config_file_after_benign_config_fails_closed(self) -> None:
        for command in (
            "cargo build --config build.jobs=2 --config my.toml",
            "cargo build --config build.jobs=2 --config myconf",
        ):
            with self.subTest(command=command):
                processes = [self.proc(command, cwd="/tmp/other")]
                self.assertIsNotNone(
                    gc.active_build_block(processes, str(self.root), self.root_paths)
                )

    def test_cargo_in_repo_cwd_without_explicit_target_dir_is_detected(self) -> None:
        processes = [self.proc("cargo test --offline", cwd=str(self.root))]
        self.assertIsNotNone(gc.active_build_block(processes, str(self.root), self.root_paths))

    def test_rustc_with_relative_out_dir_is_detected(self) -> None:
        processes = [
            self.proc("rustc --out-dir target/debug/deps lib.rs", cwd=str(self.root))
        ]
        self.assertIsNotNone(gc.active_build_block(processes, str(self.root), self.root_paths))

    def test_fail_closed_when_inspection_fails(self) -> None:
        self.assertIsNotNone(gc.active_build_block(None, str(self.root), self.root_paths))
        self.mark_cargo(self.target)
        artifact = self.write_old(self.target / "debug/deps/artifact", 4096)
        original = gc.collect_processes
        original_log = gc.log
        gc.collect_processes = lambda: None
        gc.log = lambda msg: None
        try:
            status = gc.main([
                "--repo-root", str(self.root),
                "--max-gb", str(1024 / 1024**3),
                "--min-age-days", "0",
            ])
        finally:
            gc.collect_processes = original
            gc.log = original_log
        self.assertEqual(status, 2)
        self.assertTrue(artifact.exists(), "failed inspection must not delete")

    def test_fail_closed_when_process_cwd_is_unknown(self) -> None:
        processes = [self.proc("cargo build", cwd=None)]
        reason = gc.active_build_block(processes, str(self.root), self.root_paths)
        self.assertIsNotNone(reason)
        self.assertIn("unknown", reason or "")

    def test_unrelated_external_build_is_not_blocked(self) -> None:
        elsewhere = self.tmp / "unrelated"
        elsewhere.mkdir()
        processes = [
            self.proc(
                "cargo build --target-dir /var/tmp/unrelated-target",
                cwd=str(elsewhere),
            )
        ]
        self.assertIsNone(gc.active_build_block(processes, str(self.root), self.root_paths))


class ValidationTests(Fixture):
    def test_canonical_roots_are_accepted_after_markers(self) -> None:
        self.mark_cargo(self.target)
        self.mark_cargo(self.rune_target)
        for root in self.roots:
            ok, reason = gc.validate_root(root, str(self.root))
            self.assertTrue(ok, reason)

    def test_non_cargo_and_protected_paths_are_rejected(self) -> None:
        output = self.root / "output"
        for path in [
            output,
            self.target / "tools",
            self.target / "web-tools",
            self.target / "web-tools/cargo-install",
            self.target / "rune-bound",
            self.tmp / "elsewhere",
        ]:
            path.mkdir(parents=True, exist_ok=True)
            (path / "debug").mkdir(exist_ok=True)
            candidate = gc.TargetRoot("bad", str(path), str(self.root / "Cargo.toml"),
                                      frozenset({"debug", "release"}))
            ok, _ = gc.validate_root(candidate, str(self.root))
            self.assertFalse(ok, f"unexpectedly accepted {path}")

    def test_symlink_target_root_is_rejected(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        link = self.root / "target-link"
        os.symlink(elsewhere, link)
        candidate = gc.TargetRoot("bad", str(link), str(self.root / "Cargo.toml"),
                                  frozenset({"debug", "release"}))
        ok, _ = gc.validate_root(candidate, str(self.root))
        self.assertFalse(ok)

    def test_cargo_marker_and_manifest_are_required(self) -> None:
        (self.target / "debug").mkdir()
        ok, reason = gc.validate_root(self.roots[0], str(self.root))
        self.assertTrue(ok, reason)
        (self.root / "Cargo.toml").unlink()
        ok, _ = gc.validate_root(self.roots[0], str(self.root))
        self.assertFalse(ok)


class AccountingTests(Fixture):
    def test_hardlink_bytes_are_counted_once_and_freed_on_last_unlink(self) -> None:
        self.mark_cargo(self.target)
        first = self.write_old(self.target / "debug/a", 4096)
        second = self.target / "debug/b"
        os.link(first, second)
        groups = gc.scan_root(str(self.target), self.roots[0].profiles)
        self.assertEqual(sum(g.size for g in groups.values()), 4096)
        key = next(iter(groups))
        self.assertEqual(groups[key].nlink, 2)

        freed, removed, total, eligible = gc.evict_groups(
            groups, 0, time.time(), 0, dry_run=True
        )
        self.assertEqual((freed, removed, total, eligible), (4096, 2, 4096, 1))
        self.assertTrue(first.exists() and second.exists())

        freed, removed, total, _ = gc.evict_groups(groups, 0, time.time(), 0, dry_run=False)
        self.assertEqual((freed, removed, total), (4096, 2, 4096))
        self.assertFalse(first.exists() or second.exists())

    def test_hardlinks_with_external_links_are_never_deleted(self) -> None:
        self.mark_cargo(self.target)
        outside = self.write_old(self.tmp / "outside", 8192)
        inside = self.target / "debug/linked"
        os.link(outside, inside)
        groups = gc.scan_root(str(self.target), self.roots[0].profiles)
        self.assertTrue(next(iter(groups.values())).has_external_links)
        freed, removed, total, eligible = gc.evict_groups(
            groups, 0, time.time(), 0, dry_run=False
        )
        self.assertEqual((freed, removed, eligible), (0, 0, 0))
        self.assertEqual(total, 8192)
        self.assertTrue(inside.exists() and outside.exists())

    def test_recent_hardlink_blocks_whole_group(self) -> None:
        self.mark_cargo(self.target)
        old = self.write_old(self.target / "debug/old", 4096)
        new = self.target / "debug/new"
        os.link(old, new)
        os.utime(new, (RECENT_MTIME, RECENT_MTIME))
        groups = gc.scan_root(str(self.target), self.roots[0].profiles)
        freed, removed, _, eligible = gc.evict_groups(
            groups, 0, time.time(), 86400, dry_run=False
        )
        self.assertEqual((freed, removed, eligible), (0, 0, 0))
        self.assertTrue(old.exists() and new.exists())

    def test_age_guard_protects_recent_files_and_evicts_oldest_first(self) -> None:
        self.mark_cargo(self.target)
        recent = self.write_recent(self.target / "debug/recent", 1024)
        old = self.write_old(self.target / "debug/old", 1024)
        groups = gc.scan_root(str(self.target), self.roots[0].profiles)
        freed, removed, total, _ = gc.evict_groups(
            groups, 1024, time.time(), 86400, dry_run=False
        )
        self.assertEqual((freed, removed, total), (1024, 1, 2048))
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())

    def test_evicts_oldest_of_several_old_files_first(self) -> None:
        self.mark_cargo(self.target)
        oldest = self.write_old(self.target / "debug/oldest", 1024)
        middle = self.target / "debug/middle"
        middle.write_bytes(b"z" * 1024)
        middle_mtime = OLD_MTIME + 10 * 86400
        os.utime(middle, (middle_mtime, middle_mtime))
        groups = gc.scan_root(str(self.target), self.roots[0].profiles)
        freed, removed, total, _ = gc.evict_groups(
            groups, 1024, time.time(), 86400, dry_run=False
        )
        # Third element is the pre-eviction scanned total.
        self.assertEqual((freed, removed, total), (1024, 1, 2048))
        self.assertFalse(oldest.exists())
        self.assertTrue(middle.exists())

    def test_protected_subtrees_and_non_cargo_artifacts_are_excluded(self) -> None:
        self.mark_cargo(self.target)
        for rel in [
            "tools/bin/wasm-bindgen",
            "tools/node-pinned/bin/node",
            "web-tools/npm/node_modules/playwright/index.js",
            "web-tools/cargo-install/debug/deps/tool",
            "rune-bound/debug/deps/app",
            "rune/debug/deps/ui",
            "rune-web-12345678/pkg/app.js",
            "rune-ios-simulator-12345678/app",
        ]:
            self.write_old(self.target / rel, 2048)
        (self.root / "output/keep").mkdir(parents=True)
        self.write_old(self.root / "output/keep/demo.ppm", 2048)
        symlink = self.target / "debug/link-to-output"
        os.symlink(self.root / "output/keep", symlink)
        groups = gc.scan_root(str(self.target), self.roots[0].profiles)
        self.assertEqual(groups, {})
        self.assertTrue((self.root / "output/keep/demo.ppm").exists())

    def test_triple_directories_are_pruned_but_other_dirs_are_not(self) -> None:
        self.mark_cargo(self.target)
        self.write_old(self.target / "aarch64-apple-darwin/debug/deps/artifact", 1024)
        self.write_old(self.target / "not-a-cargo-dir/artifact", 1024)
        groups = gc.scan_root(str(self.target), self.roots[0].profiles)
        self.assertEqual(len(groups), 1)
        gc.evict_groups(groups, 0, time.time(), 0, dry_run=False)
        self.assertFalse((self.target / "aarch64-apple-darwin/debug/deps/artifact").exists())
        self.assertTrue((self.target / "not-a-cargo-dir/artifact").exists())


class IntegrationTests(Fixture):
    def test_dry_run_changes_nothing_and_real_run_prunes_both_roots(self) -> None:
        self.mark_cargo(self.target)
        self.mark_cargo(self.rune_target)
        root_old = self.write_old(self.target / "debug/deps/root-artifact", 4096)
        rune_old = self.write_old(self.rune_target / "debug/deps/rune-artifact", 4096)
        protected = self.write_old(self.target / "tools/bin/wasm-bindgen", 4096)
        bound = self.write_old(self.target / "rune-bound/debug/deps/app", 4096)
        recent = self.write_recent(self.target / "debug/deps/recent", 4096)

        # 2 KiB threshold: both Cargo roots exceed it, protected dirs are ignored.
        threshold = str(2048 / 1024**3)
        dry = self.cli("--max-gb", threshold, "--min-age-days", "1", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr + dry.stdout)
        self.assertIn("would free", dry.stdout)
        for path in [root_old, rune_old, protected, bound, recent]:
            self.assertTrue(path.exists(), f"dry-run removed {path}")
        self.assertFalse((self.target / ".target-gc.lock").exists(), "dry-run created a lock")

        real = self.cli("--max-gb", threshold, "--min-age-days", "1")
        self.assertEqual(real.returncode, 0, real.stderr + real.stdout)
        self.assertFalse(root_old.exists())
        self.assertFalse(rune_old.exists())
        for path in [protected, bound, recent]:
            self.assertTrue(path.exists(), f"real run removed {path}")

    def test_non_canonical_target_dir_fails_closed(self) -> None:
        for bad in [self.root / "output", self.target / "tools", self.target / "rune-bound",
                    self.tmp / "elsewhere"]:
            bad.mkdir(parents=True, exist_ok=True)
            result = self.cli("--target-dir", str(bad), "--max-gb", "0.000001")
            self.assertEqual(result.returncode, 2, f"accepted {bad}: {result.stdout}")

    def test_self_test_flag_passes(self) -> None:
        env = dict(os.environ, TARGET_GC_SELF_TEST_CHILD="1")
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--self-test"],
            capture_output=True, text=True, check=False, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_gate_helper_preserves_exit_status_on_gc_error(self) -> None:
        result = subprocess.run(
            ["bash", "-c",
             f'source "{SCRIPT.parent / "lib.sh"}"; '
             f'run_target_gc --target-dir "{self.tmp / "not-a-root"}"'],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("gate result unchanged", result.stderr)


if __name__ == "__main__":
    unittest.main()
