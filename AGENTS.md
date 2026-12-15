# Repository agent instructions

## What this repository is

Experimental hybrid GBA-to-native prototype in Rust 2024, std-only. It is not a
playable emulator, not a retail-game compatibility claim, not a vendor-GPU/FSR/
DLSS integration, and not a formal two-team legal clean-room. REA native
analysis remains blocked and no REA Evidence exists. Read
`docs/clean-room/protocol.md` and `docs/clean-room/gba-contract.md` before
changing behavior.

## Mandatory on-demand reads

`AGENTS.md` stays the always-loaded rule set. The following must be read
**before** the named trigger; they are focused on-demand docs, not duplicates
kept here:

| Trigger | Must read first |
| --- | --- |
| Changing any behavior | `docs/clean-room/protocol.md` and `docs/clean-room/gba-contract.md` |
| Modifying the AOT integration test / generated harness, making native-proof or end-to-end evidence claims, or running fresh independent verification | [`docs/agent-verification-runbook.md`](docs/agent-verification-runbook.md) |
| Any work under `apps/rune/` | [`apps/rune/AGENTS.md`](apps/rune/AGENTS.md) (nested D54 rules) plus "Hard boundaries" below |
| Using a local hardware-test ROM | `tests/roms/gba-tests/README.md` |
| Writing generated artifacts | Never delete or overwrite `output/` files you did not create. Write verification artifacts only under ignored `output/` or an owned temporary directory. |
| Touching the source-size counter, Ratchet config or baselines | `scripts/lib.sh` (pin), `ratchet.config.jsonc`, and "Source size limit" below |

## Issue tracker

GitHub Issues are the authoritative open-work record:
<https://github.com/reisi007/gba-native/issues>. Do not add a second local
backlog. An explicit user commission is still required before work starts, and
an issue is closed only after independent verification, the repository gates
and CI pass, with the issue reference in the change. Lasting decisions live in
`docs/decisions.md`; completed work is recorded in Git.

## Green build gates

The workspace has three internal packages: the root `gba-native` CLI plus
compatibility facade, `crates/core` (`gba-native-core`, std-only runtime) and
`crates/aot` (`gba-native-aot`, host-side AOT tooling). The root
`[workspace]` lists all three in `default-members`; `apps/android` and
`apps/rune` are excluded. Bare `cargo test` runs core, AOT and root tests;
`cargo run` uses the root package's `default-run = "gba-native"` binary.
Per-package loops are `cargo test -p gba-native-core`, `cargo test -p
gba-native-aot` and `cargo test -p gba-native`; the workspace lockfile is shared.

The documented entry points are:

```text
./scripts/short.sh   # fast: hard 500-line gate, Ratchet fast, fmt, clippy, fast tests
./scripts/full.sh    # short + debug/release tests, demo, native proof, Ratchet slow
```

Rune is the canonical synthetic UI for desktop, browser and iOS; Android retains its existing frontend. Canonical gates are:

```text
./scripts/frontend.sh            # Rune native host gate; headless, no live GPU claim
./scripts/web.sh --ci            # Rune browser/WASM and Chromium interactions
./scripts/rune-ios-simulator.sh  # macOS-only package/install/launch smoke
```

Rune is outside `short.sh`/`full.sh`, needs no Ratchet, and its host gate never
opens a GPU window. It overrides `CARGO_TARGET_DIR` to root-level `target/rune`;
do not run Cargo inside apps without a root-level target because generated
`target/*.rs` files are scanned. The browser gate uses pinned tools/Chromium
from `scripts/web-browsers-install.sh`; `--build-only` is partial evidence
(Rune build/adapter checks; skips Chromium runtime checks):

```text
./scripts/web.sh --build-only  # Rune build/adapter checks; skips Chromium runtime checks
```

Rune's browser gate uses pinned tools under root `target/`; do not install global
tools. These gates are independent of the default workspace and
`short.sh`/`full.sh`.

CI runs the same two scripts; job-level detail (including the separate
`macos-arm-native-aot` job) is in
[`docs/agent-verification-runbook.md`](docs/agent-verification-runbook.md)
§ "CI job notes". CI uses repository-generated synthetic fixtures only: the
hardware-test ROMs under `tests/roms/gba-tests/` are local-only, read-only
inputs and must never be fetched or executed by CI, or included in CI jobs or
artifacts. The Rune workflow runs `scripts/frontend.sh`, `scripts/web.sh` and the iOS
simulator smoke. Root gates remain:

```text
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test
cargo test --release
```

Ratchet is pinned to release `v0.8.0` of `all-the-rest/ratchet-cli` (the tag is
lightweight and points at commit `dcb6a489d13aa9c7513584caf739deb7d97dcaee` —
source of truth: `RATCHET_VERSION` in `scripts/lib.sh` and the pinned
`all-the-rest/ratchet-cli` actions in `.github/workflows/`). The scripts use `RATCHET_BIN` when
set, otherwise `ratchet` on `PATH`, and fail with diagnostics when the tool is
missing or reports another version. Baselines are machine-written with
`ratchet baseline init/update`; never hand-edit `ratchet.baseline.json`.

## Source size limit

Every maintained Rust source or test file has at most 500 physical lines,
including blank and comment lines; a trailing newline adds no phantom line.
There are no source exemptions. Generated build/runtime artifacts in the
root-level ignored directories `target/`, `output/` and `.git` are not
maintained sources and are skipped by the counter. Those names are exempt only
directly at the scan root: a nested `src/output/`, `tests/target/` or similar is
ordinary source-tree structure and is scanned. Every other `*.rs` file counts,
including root files, `build.rs`, tests and new untracked sources; an empty
population is an error.

`src/bin/quality-counter` is the single counting implementation. It feeds the
hard gate (`--hard`), the Ratchet rules and reports. The hard gate is enforced
directly by `scripts/short.sh` and CI as well as by a zero-debt Ratchet ceiling,
so a baseline edit or `baseline raise` cannot dilute it. The substantive AOT
integration test mechanics moved to
[`docs/agent-verification-runbook.md`](docs/agent-verification-runbook.md)
§ "What the AOT integration test does" — mandatory reading before touching it.

## Fresh independent verification

Use a clean target directory so stale artifacts cannot hide a failure; the
exact commands and the `output/` ownership rule are in
[`docs/agent-verification-runbook.md`](docs/agent-verification-runbook.md)
§ "Fresh independent verification" (mandatory before using those commands as
evidence).
Never delete or overwrite files in `output/` that you did not create. All
generated artifacts belong under the git-ignored `output/` directory or an
owned temporary directory.

## End-to-end evidence commands

Commands, expected native-proof properties and their synthetic-fixture-only
scope are in [`docs/agent-verification-runbook.md`](docs/agent-verification-runbook.md)
§ "End-to-end evidence commands" — mandatory reading before making any proof
claim. In short: `cargo run -- aot proof` must report
`native_vs_reference=match` for the synthetic fixture; that is evidence for
the fixture only, never a retail-compatibility claim.

## Hard boundaries

- Never modify, copy, embed or newly commit a user-supplied or vendored `.gba`
  file, Nintendo logo bytes, BIOS bytes or save data. All such ROMs are
  read-only inputs. Never copy ROM bytes into generated output or CI artifacts,
  publish them, or include their binaries in a CI workflow; local manual
  execution is optional and must follow `tests/roms/gba-tests/README.md` (D54: see `apps/rune/AGENTS.md`).
  Generated AOT source must not contain a ROM byte array or raw image copy.
  Per-ROM local application executables may integrate generated translated code
  and non-raw converted runtime data; those retail-derived outputs must remain
  local, uncommitted, unpublished and outside CI artifacts. Do not require a
  runtime `--rom PATH` when the app's converted representation is self-contained.
  Any remaining data/fallback dependency on the source ROM must be explicit and
  must not be described as a self-contained executable.
- Do not use third-party emulator implementation sources, game decompilations or
  leaked SDKs. BIOS disassembly analysis remains prohibited except that a
  separate analyst may inspect only public GBA BIOS `RegisterRamReset` (`01h`)
  material through the reviewed behavior-only process in
  `docs/clean-room/protocol.md`; all other BIOS analysis remains prohibited.
- `#![forbid(unsafe_code)]` applies to the core, the AOT crate and the root
  facade. Do not add `unsafe`, JIT memory mappings, executable heap memory or a
  dependency on a JIT.
- Do not silently turn unsupported instructions, I/O, PPU features or vendor
  backends into successful no-ops or nearest-neighbor fallbacks.
- Guest SWI support is limited to the six documented HLE services by default.
  The documented LZ77/RL/diff decompression SWIs and
  `BgAffineSet`/`ObjAffineSet` (`0Eh`/`0Fh`) are explicit, host-selected
  opt-ins (`DecompressionPolicy::DocumentedFormats`,
  `AffinePolicy::Documented`); do not enable them by default or add further
  services without a reviewed contract change. Preserve
  explicit errors for unsupported services and SVC-origin nested SWIs; do not
  fetch or synthesize BIOS instruction bytes. The current ascending SVC-frame
  slot order is a bounded design policy, not a Nintendo BIOS compatibility
  claim.
- CPU instruction budgets are not frame or cycle timing. Do not report a
  completed budget as a booted game or a rendered frame from hardware timing.
- The default third-party dependency set stays empty: the workspace lockfile
  contains only the three internal path packages. Tests must not require network
  access, commercial ROMs, BIOS files or external crates. The MIT-licensed
  hardware-test ROMs in `tests/roms/gba-tests/` are optional local black-box
  tests, not part of `cargo test` or CI. A budget stop is not a ROM pass: only
  the ROM's own visible PASS result counts. Canonical `apps/rune` has a separate
  lock and is excluded from the default graph; browser registry dependencies
  and Node/npm tools stay outside the root lock and root build.
- Static AOT discovery is restricted to immutable ROM bytes. The explicit
  trace-seeded mode (`aot build --trace`) may emit sealed one-instruction
  work-RAM blocks only when the generated dispatcher re-reads the live encoding
  and executes the native block solely on an exact match; any mismatch must go
  through the reference interpreter with a fresh fetch/decode and count as a
  fallback. Sealed blocks are profile-guided translations of observed
  instructions, not general RAM translation, a RAM snapshot, or a whole-ROM
  coverage claim. Follow-on RAM code is never statically discovered.

## Source layout

See [`docs/source-layout.md`](docs/source-layout.md) for the maintained module map.

## Licensing / publication

No license has been selected yet. After the content/history audit, the owner
may make the repository public before the first CI push; automation does not
change visibility. Do not publish ROMs, BIOS files, save data, generated
retail-derived translations or vendor SDK/model weights.

## Gates

Regeln dieser Ebene. Was nur ein Verzeichnis betrifft, gehört in die
`AGENTS.md` **dieses** Verzeichnisses — sie wird geladen, wenn eine Datei
daraus gelesen wird.

Ein Plan in `docs/plans/` beginnt mit `**Status:** Plan | In Arbeit | Done |
Empfehlung, nicht implementiert`.

Die kanonischen Agent-Regeln laufen über `ratchet` (Preset `agent-rules`):
`ratchet check` vor jedem Commit und in der CI.
