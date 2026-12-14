# Agent verification runbook

**Mandatory read route:** This runbook **must** be read before (a) modifying
the AOT integration test or its generated harness, (b) making or changing any
native-proof / end-to-end evidence claim, or (c) running fresh independent
verification. It supplements `AGENTS.md` ("Green build gates", "Source size
limit", "Hard boundaries" — those rules stay in `AGENTS.md` and are not
restated here); it replaces none of them.

## Fresh independent verification

Use a clean target directory so stale artifacts cannot hide a failure:

```text
CARGO_TARGET_DIR="$(mktemp -d)/target" cargo test
CARGO_TARGET_DIR="$(mktemp -d)/target" cargo test --release
cargo run -- demo --out output/verify-demo.ppm
cargo run -- aot proof
```

Do not delete or overwrite `output/` contents that you did not create. All
generated artifacts belong under the git-ignored `output/` directory or an owned
temporary directory.

## End-to-end evidence commands

```text
cargo run -- demo --size 480x320 --backend nearest
cargo run -- aot proof
cargo run -- info "<optional user-supplied .gba>"   # read-only
```

Expected native proof properties: 4 discovered ROM blocks / 17 translated
instructions, 230,411 guest instructions, 0 fallbacks, and
`native_vs_reference=match`. This is evidence for the synthetic fixture only.
It is not a retail-game compatibility, BIOS-boot, timing or platform-support
claim (see `AGENTS.md` "What this repository is" and "Hard boundaries").

## What the AOT integration test does

`cargo test` includes the substantive AOT integration test in
`crates/aot/tests/aot_native.rs`. That test writes an independently generated
synthetic ROM fixture, generates a Rust harness that binds SHA-256+length (never
an embedded ROM array), builds it with the installed `cargo` inside an owned
temporary directory, sets a separate `CARGO_TARGET_DIR`, uses `--offline`,
executes it with an explicit `--rom PATH`, and compares the native state with the
IR reference. The generated manifest depends only on the sibling
`gba-native-core` package (renamed to the `gba_native` source namespace), never
on the AOT crate or the root facade; the test asserts the actual Cargo tree. It
also checks fallback, wrong-ROM rejection and an independently expected
immediate-family regression. `crates/core/tests/isa_golden.rs` checks
decode/flags/memory against hand-derived ISA expectations.

## CI job notes

CI runs the same two scripts (`./scripts/short.sh`, `./scripts/full.sh`). A
separate `macos-arm-native-aot` job on `macos-latest` asserts an
`aarch64-apple-darwin` host and runs the synthetic `aot_target_build` and
`cli_aot_build` integration targets for ROM-bound native AOT. That job builds
for its ARM runner host; it is not the x86 cross-target test described by the
optional local ROM procedure or a platform-support claim. CI uses
repository-generated synthetic fixtures; the separately documented hardware-test
ROMs under `tests/roms/gba-tests/` are local-only, read-only test inputs and
must never be fetched or executed by CI, or included in CI jobs or artifacts.
Their optional local manual use is documented with the ROMs. The Rune workflow
runs `scripts/frontend.sh`, `scripts/web.sh` and the iOS simulator smoke.
