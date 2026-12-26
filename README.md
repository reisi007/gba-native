# gba-native

**Experimental, documentation-driven hybrid GBA-to-native prototype.** This is
not a playable emulator. It does not boot a BIOS; with the explicit synthetic
device/HLE opt-ins it can reach an observed retail title screen, but it makes no
general retail-game or gameplay compatibility claim and has no
vendor upscaling integration. The canonical synthetic desktop, browser and iOS
frontend is the shared Rune application in `apps/rune`; Android stays on its
existing frontend. The Rune app has an optional per-ROM one-game build that
starts one bound image on its play screen and runs it through the reference
interpreter, but neither UI is a general playable emulator or retail-compatible.
There is no successful REA native-analysis evidence.
It is **not** a certified separate-team legal clean-room project.

The repository currently contains a small, deliberately bounded ARMv4T subset,
a bitmap snapshot renderer, a typed intermediate representation, a reference
interpreter, and a hybrid AOT path that translates discovered immutable-ROM
blocks into native Rust. The end-to-end proof uses only an entirely synthetic
guest that draws a deterministic 240x160 mode-3 image through executed
instructions.

The code is split into three internal packages in one Cargo workspace:

```text
gba-native (root)        CLI, safe output/ writes, compatibility facade, quality counter
├── gba-native-core      std-only runtime: cart/bus/CPU, typed IR, decode, interpreter, HLE, display
└── gba-native-aot       host-side discovery, emission, artifact binding and native harness
    └── gba-native-core  dependency under the historical `gba_native` alias
```

The root facade re-exports the core modules and `gba_native_aot::aot`, so the
historical `gba_native::{bus, cpu, ..., aot}` paths keep working. The AOT crate
depends on the core package under the `gba_native` alias. The canonical
`apps/rune` package and Android app depend directly on the core and remain
outside this workspace. Rune and its pinned browser-test tooling have separate
dependency locks.
The default third-party dependency set is empty —
the root workspace lockfile contains only these three internal path packages.

## Status

| Area | State |
| --- | --- |
| Cartridge header (`192 B..32 MiB`, checksum/fixed byte) | Implemented, logo never validated or embedded |
| ARM/Thumb ALU, shifts, PC operands, B/BL/BX | Implemented for the documented ARMv4T subset, including ARM MUL/MLA, UMULL/UMLAL/SMULL/SMLAL, Thumb MUL and the `S=1, Rd=PC` SPSR exception return |
| ARM7TDMI MRS/MSR + banked r8-r14/SPSR state | Implemented for MSR-driven mode switches, the framed SWI path and documented ALU exception return |
| Bus (RAM, VRAM, palette, OAM, ROM windows, I/O) | Small explicit subset; unmodelled reads error, unused I/O writes are ignored and recorded |
| ARM/Thumb memory transfers | Word/byte/half/signed single transfers, ARM LDM/STM, Thumb PUSH/POP/LDM/STM for the documented policy; unaligned block bases align only the transfer address down while writeback uses the original base (Design) |
| ARM `SWP`/`SWPB` | Implemented for documented ARMv4T forms; `Rd=Rm` is valid and unpredictable aliases are rejected; independent interpreter/AOT vectors |
| BIOS HLE | Six documented services callable directly or from typed ARM/Thumb SWI; no BIOS boot or cycle timing. Explicit experimental `--synthetic-bios-decompress` adds documented LZ77/RL/diff SWIs (not BitUnPack or Huffman); `--synthetic-bios-affine` adds documented `BgAffineSet`/`ObjAffineSet` (`0Eh`/`0Fh`). The default stays fail-closed |
| BIOS data reads | Fail closed by default; explicit experimental `--synthetic-bios-zero-fill` returns zero for data reads only, never authentic BIOS data, opcodes or executable BIOS |
| BIOS mask-ROM writes | Fail closed by default; explicit experimental `--synthetic-bios-rom-writes` models the documented no-effect store into `0x00000000..=0x00003FFF` without storing, reading or executing BIOS bytes |
| Game Pak ROM writes | Fail closed by default; explicit experimental `--synthetic-rom-writes-ignored` models the documented no-effect store of a ROM-only cartridge. No save type or persistence is modelled by this store policy; the backup window is governed by its own device policy below |
| Game Pak backup window | The SRAM/flash backup window fails closed by default. Explicit experimental `--synthetic-backup-sram` / `--synthetic-backup-sram64k` model volatile 32/64 KiB SRAM; `--synthetic-backup-flash128k` models a volatile 128 KiB flash with the documented autoselect/bank/program/erase subset. The `--synthetic-backup-eeprom512` / `--synthetic-backup-eeprom8k` flags explicitly overlay the serial 512 B or 8 KiB EEPROM on its ROM-space window; without either flag, that address follows ordinary ROM mapping. No persistence; unsupported device accesses stay explicit errors |
| Serial I/O registers | `SIOCNT`/`RCNT`/`SIODATA*` are documented storage; a transfer with no link partner finishes with SI high and received ones; UART and link transfers stay explicit errors |
| Display snapshot | Mode 0 BG0-BG3 text + OBJ; Mode 1 BG0/BG1 text + BG2 affine + OBJ; bounded Mode 2 BG2/BG3 affine + OBJ; window 0/1/OBJ window with priority, BG/OBJ mosaic and BLDCNT alpha/brightness; bitmap modes 3/4/5. OBJ supports DISPCNT-selected 1D/2D mapping and double-size affine clipping. Static-snapshot only; no scanline timing, full Mode 2 PPU or semi-transparent OBJ |
| Typed IR + reference interpreter | Implemented |
| Hybrid AOT discovery/emission/native proof | Implemented for synthetic fixtures; generated source binds SHA-256+length, never embeds ROM bytes |
| Compiled native AOT artifact (`aot build`) | Experimental headless release executable for one Cargo target triple; external SHA-256/length-bound ROM; `--audio WAV` plus fail-closed `--play`, `--save` persists an explicit raw backup image; no playability or GUI claim |
| ROM-bound WASM execution module (`aot build --target wasm32-unknown-unknown`) | wasm-bindgen `run_rom(Uint8Array)` report and `run_rom_audio` mono PCM module plus JS glue; embeds SHA-256+length, never ROM bytes; no browser app/UI, GPU renderer, input, persistence or playability claim |
| Runtime fallback | Reference interpreter; per-instruction IRQ/frame-model events are preserved; RAM code is never AOT |
| Nearest-neighbor PPM output | Implemented |
| Input model | `core::input`: ten button bits, default/editable key bindings, 800x600 landscape + portrait touch layout, persisted settings document, instruction-indexed scripts |
| Performance statistics | Wall time, guest instructions/second and a real-time factor against the documented 16.777216 MHz clock; one retired instruction is not one hardware cycle |
| Audio | Dependency-free PSG mixer plus timer-clocked Direct Sound FIFO A/B; stateful `AudioEngine` advanced once per guest instruction, so a register write changes the next sample; volume/mute, WAV sink; `run --audio-out [--play]` (installed system player, fail-closed) and AOT harness `--audio`; wasm `run_rom_audio` PCM; browser WebAudio test tone and PCM playback helper; full PSG sweep/envelope timing tracked in #29 |
| Synthetic input-tester ROM | Committed 4 KiB Mode 3 fixture with ten KEYINPUT bands, committed input script and expected PPM; native AOT + Playwright visual gate (`scripts/input-tester.sh`) |
| Savegames (host library) | Multiple named slots per ROM SHA-256 with a default slot; Rune desktop/iOS/browser saves pages over the synthetic digest, Android settings page, CLI `run --save-dir/--save-slot` and `save list/import/export/use/default/delete`, browser IndexedDB profiles/slots (separate `localStorage` import staging), AOT harness `--save`, and synthetic save-tester ROM/Linux CI gate |
| Cross-target builds | `scripts/cross.sh` builds the synthetic artifact for macOS arm64/x86_64, Linux x86_64 (zig), Windows x86_64 GNU (mingw-w64) and wasm32; it does not claim MSVC or iOS support (Rune iOS uses its separate Apple-target gate) |
| Android native compilation | `scripts/android.sh` cross-builds the default three-package workspace for `aarch64-linux-android`, `armv7-linux-androideabi` and `x86_64-linux-android` with an installed NDK and verifies each artifact's ELF machine and `/system/bin/linker*` interpreter |
| Android app (`apps/android`) | Signed debug APK with a framework `NativeActivity` and no Java code; the Rust library composes the shared shell, fullscreen frame and settings/saves pages, routes touch controls with per-pointer ownership and move/cancel cleanup, persists settings, manages named save slots including import/export and writes the shared tone artifact, and plays it through `android.media.MediaPlayer`; arm64-v8a, armeabi-v7a and x86_64; host unit tests and `scripts/android-app.sh` run in CI; synthetic only, no ROM/BIOS payload or device-multitouch claim |
| Shared frontend model (`crates/core/src/frontend`) | Validated RGBA pipeline, synthetic demo snapshot, integer letterbox viewport, shell/fullscreen/settings screens, settings persistence and tone artifact shared by Rune and Android |
| Canonical Rune frontend (`apps/rune`) | Shared Rune UI for Linux, macOS, Windows, browser/WASM and iOS; synthetic demo, input-tester fixture and an optional per-ROM compiled one-game build that binds one image identity, starts on its play screen with Game Boy controls, runs live guest audio through `cpal` and can embed the image locally (D54). No runtime ROM picker, BIOS boot, retail compatibility or guest-save persistence. See `apps/rune/README.md` for limits. |
| Cross-target feature contract | `crates/core/src/frontend/features.rs` remains the shared contract. Rune host/browser targets expose its supported features and iOS exposes its tested subset; Android keeps its existing native adapter. |
| FSR/DLSS/ML-FSR | **Not implemented**; explicit error |
| Retail game compatibility | **None claimed** |
| REA Evidence | **None obtained** |
| Platform verification | Rune UI covers Rune-supported desktop, browser/WASM and iOS; all Rune UI gates passed on `cf2ac67` (CI run `42470521196`). Android remains on its existing native UI pending upstream Rune support (#31). No physical iOS-device, physical-GPU, audible-output or assistive-technology claim is made. |

## Commands

```text
cargo run -- info <rom.gba>
cargo run -- demo [--out output/demo.ppm] [--size 480x320] [--backend nearest|sharp-bilinear]
cargo run -- run <rom.gba> [--budget 1000000] [--out output/<new-directory>] [--input <script>] [--audio-out <wav>] [--play] [--save-dir output/saves] [--save-slot NAME] [--synthetic-bios-zero-fill] [--synthetic-bios-rom-writes] [--synthetic-rom-writes-ignored] [--synthetic-backup-sram|--synthetic-backup-sram64k|--synthetic-backup-flash128k|--synthetic-backup-eeprom512|--synthetic-backup-eeprom8k] [--synthetic-bios-decompress] [--synthetic-bios-affine]
cargo run -- fixture input-tester --out output/<new-directory>/input-tester.gba
cargo run -- fixture save-tester --out output/<new-directory>/save-tester.gba
cargo run -- save list|import|export|use|default|delete <rom.gba> [slot] [--dir output/saves]
cargo run -- audio --out output/<new-directory>/tone.wav [--frequency 440] [--seconds 2] [--volume 80] [--mute]
cargo run -- aot proof [--out output/<new-directory>]
cargo run -- aot emit <rom.gba> output/<name>.rs
cargo run -- aot build <rom.gba> --target <triple> [--out output/<new-directory>] [--budget N]
cargo run -- aot build <rom.gba> --target wasm32-unknown-unknown [--out output/<new-directory>] [--budget N]
```

`./scripts/save-tester.sh` is also part of the Linux CI job. Rune save behavior
is covered by its host/browser tests and Playwright checks.

- `run --input FILE` replays `at:KEYS:hold` instruction-indexed input events
  (for example `0:A+B+Start:20000000`). The `run` report always includes
  `perf_*` wall-time, guest-instructions/second and real-time-factor lines with
  the explicit non-cycle caveat. `run --audio-out FILE [--volume 0..100]
  [--mute]` renders the guest sound-register timeline to a WAV through the
  dependency-free PSG + Direct Sound `AudioEngine`. `--play` additionally runs an
  installed platform player (`afplay`, `paplay`/`aplay`, PowerShell
  `SoundPlayer`). No player is downloaded or guessed: a missing or failing
  player is an explicit error, and `GBA_NATIVE_AUDIO_PLAYER` can name one.
  This is post-run playback of the WAV, not a streaming sink.
- The generated AOT harness accepts the same `--play` contract as `run`:
  `--audio FILE --play` writes the guest WAV and hands it to an installed
  platform player; a missing player is an explicit harness error.
- `run --save-dir DIR [--save-slot NAME]` loads and stores the selected raw
  backup image through the host save library; without a slot it uses the stored
  default, creating `default` on the first save. `save list/import/export/use/
  default/delete` manages multiple slots per ROM SHA-256. Device writes still
  require one explicit `--synthetic-backup-*` opt-in. Mutations require a
  digest-bound owner marker in a directory newly created by the save library;
  pre-existing unmarked data remains readable/listable/exportable but cannot be
  overwritten, made default or deleted.
- `fixture input-tester` writes our own 4 KiB synthetic ROM. The committed
  fixture, input script and expected frame live under `tests/roms/synthetic/`;
  `scripts/input-tester.sh --visual` builds the native AOT artifact and compares
  the frame with Playwright.
- `info` parses the documented 192-byte header and prints diagnostics. It does
  not validate the Nintendo logo.
- `demo` builds the synthetic direct-entry fixture, executes 230,411 guest
  instructions in the reference interpreter, snapshots the complete bitmap and
  writes a PPM. The guest itself draws the image via ARM setup, a BX to Thumb,
  a Thumb pixel loop and a Thumb BX back.
- `run` initializes the documented guest BIOS stacks and executes a bounded
  number of instructions, including typed SWIs to the six default HLE services.
  Other services return explicit errors unless an opt-in below enables them.
  Reaching the budget is not a boot or frame claim. BIOS data reads fail closed
  by default. `--synthetic-bios-zero-fill`
  is an explicit experimental opt-in that returns zero for every BIOS data read
  width (`0x00000000..=0x00003FFF`); it is reported as
  `bios_data_policy=synthetic-zero-fill` and is neither authentic BIOS data or
  opcodes nor hardware behavior. BIOS fetches and writes stay rejected under
  both policies. `--synthetic-bios-decompress` is an explicit experimental
  opt-in for the documented LZ77 (`11h`/`12h`), run-length (`14h`/`15h`) and
  diff-filter (`16h`/`17h`/`18h`) SWIs; it is reported as
  `decompression_policy=documented-formats`. The default is `strict`, which
  keeps the whole decompression family explicit unsupported-service errors.
  BitUnPack (`10h`) and Huffman (`13h`) remain unsupported under either policy.
  `--synthetic-bios-affine` is an explicit experimental opt-in for the
  documented `BgAffineSet`/`ObjAffineSet` (`0Eh`/`0Fh`); it is reported as
  `affine_policy=documented`. The default is `strict`, which keeps both SWIs
  explicit unsupported-service errors.
  `--synthetic-backup-sram64k` selects the documented 64 KiB SRAM window
  maximum; the 32 KiB flag and the default remain unchanged.
  `--synthetic-backup-flash128k` selects the volatile two-bank 128 KiB flash
  model with the documented autoselect/bank/program/erase subset. It is the
  model that lets the unmodified Emerald probe set the boot flag and reach the
  title sequence.
  `--synthetic-backup-eeprom512` and `--synthetic-backup-eeprom8k` select the
  volatile serial EEPROM model in its documented window at
  `0x0DFFFF00..=0x0DFFFFFF`, overlaid on ROM mapping only when one of those flags
  is selected. Without EEPROM opt-in, reads/fetches use ordinary cartridge ROM
  mapping and stores follow the ROM-write policy. The device is driven only by
  16-bit incrementing DMA3. The size is an explicit host choice because GBATEK
  documents no autodetection; manual
  `STRH` is rejected and the ready-poll `LDRH` returns the documented bit 0.
  The model is timing-free, so a completed write is immediately ready. None of
  the backup models persists data.
  Without `--out`, it creates no files. With `--out`, after both
  execution and the static bitmap snapshot succeed, it creates a fresh directory
  containing `screen.ppm` and `report.txt`. The report records the ROM and image
  hashes, requested/used instruction budget, selected BIOS data policy, final
  CPU/display state and an explicit non-claim; this post-budget snapshot is not
  a frame or hardware-timed render.
- `aot proof` discovers blocks in the synthetic ROM, allocates a new unique
  workspace under `output/` (an explicit `--out` must not already exist), writes
  that synthetic fixture there, emits a native Rust crate in a fresh child
  directory that stores only SHA-256+length, builds the crate with Cargo in an
  isolated target directory, runs it with an explicit `--rom PATH`, and compares
  registers, flags, bus digest, full-image digest and instruction budget with
  the reference interpreter.
- `aot emit` only emits source for a supplied ROM. The generated source contains
  translated instruction constants and the digest, not a ROM copy; it requires
  `--rom PATH` at runtime. This command does not execute that ROM natively and
  makes no general static-recovery claim.
- `aot build` discovers blocks from a supplied ROM at the ARM entry
  `0x08000000` and creates a fresh owned workspace under `output/` with
  `generated.rs`, `artifact.meta` and `build.meta`. The command does not execute
  the artifact, and no ROM copy is written: the original file stays external and
  read-only. The required `--target` selects one of two bounded branches:
  - any non-WASM triple emits the compatibility native module and compiles a
    headless release executable for that Cargo triple. The executable stays in
    the generated crate's target-specific release directory, still requires
    `--rom PATH` at runtime, and checks SHA-256 plus length before execution.
    Target support is whatever the installed Cargo/rustc toolchain can actually
    build offline; this is not a cross-compilation, cross-platform or
    platform-support claim, and only targets that produce a native executable
    are supported here.
  - `wasm32-unknown-unknown` emits the target-neutral program section plus a
    wasm-bindgen `run_rom(bytes: Vec<u8>)` driver (JS `Uint8Array`), builds a
    fresh cdylib offline in release mode with the exact `wasm-bindgen` 0.2.129
    pin, and runs the repository-owned `target/tools/bin/wasm-bindgen` CLI
    (`--target web --no-typescript`) to produce an importable JS glue module plus
    `_bg.wasm`. `run_rom` checks the ROM length and SHA-256 before constructing
    the cartridge, CPU or bus, initializes the direct-entry CPU and BIOS stacks,
    executes the build-time instruction budget and returns a compact state
    report. Core errors become JavaScript errors; there is no filesystem,
    process or stdout boundary. Other `wasm32*`/`wasm64*` triples are rejected
    explicitly. The tool is verified at exactly 0.2.129 and never replaced by a
    global or auto-installed binary; a missing or mismatched CLI fails with an
    instruction to run `scripts/bootstrap-web-tools.sh`.
  `artifact.meta` and `build.meta` are ordered `key=value` files with ROM
  identity, target, entry/state, budget, discovery counts, generated-source
  SHA-256 and actual Cargo/rustc versions and host where available. The native
  branch records the produced executable hash; the WASM branch records
  `artifact_kind=wasm-module`, `module_sha256` and `js_glue_sha256` instead, and
  both branches' `build.meta` records the exact `wasm_bindgen_version` (also in
  `artifact.meta` for the WASM branch). Metadata contains no absolute paths,
  timestamps or ROM bytes. A generated `README.md` in the WASM workspace
  documents the `run_rom(Uint8Array)` call and the external-ROM binding.
  Artifact hashes identify output bytes but are not signatures or a
  bit-for-bit reproducible-build guarantee; see
  [`docs/aot-artifact-integrity.md`](docs/aot-artifact-integrity.md) for the
  trust boundary and precise non-claims.
  Host-observed synthetic runtime and artifact-size procedure:
  [`docs/aot-runtime-measurements.md`](docs/aot-runtime-measurements.md).
  Neither branch is a playable standalone game, GUI frontend, save-aware app,
  final application or complete browser app: the WASM artifact is a
  browser-callable execution module with no HTML/JS UI, GPU renderer, input or
  persistence. Automated `cargo test` and CI use synthetic fixtures. Optional
  local hardware-test ROM instructions are in
  `tests/roms/gba-tests/README.md`; their binaries remain read-only and outside
  CI. A budget stop is not a pass: the ROM's own visible PASS result is required.
  Local target/run attempts and their outcomes are recorded in the verification
  log. The latest
  bounded native run stops at an unsupported BIOS-region access at
  `0x0000000A` (`direct-entry mode has no BIOS`); the strict default is
  unchanged and BIOS instruction fetch remains outside the implemented subset.
  The explicit `run --synthetic-bios-zero-fill` opt-in returns zero for BIOS
  data reads only (experimental and non-hardware-faithful, not authentic BIOS
  data or opcodes) while fetches and writes stay rejected. No new supplied-ROM
  result is claimed. This is not a compatibility, boot or playability claim.
- Generated paths are restricted to `<cwd>/output/...`; relative and absolute
  paths are resolved against that root before any directory is created. A path
  alias is accepted only when its resolved destination remains inside
  `output/`; symlink components addressed below `output/` and links resolving
  outside it are refused. `aot emit` source paths must also be inside `output/`.
  `aot proof`, `run` and `aot build` create fresh directories: explicit `--out`
  targets must not already exist, while `aot proof` without `--out` allocates a
  unique workspace for every run. Existing regular file outputs are replaced via
  a sibling temporary file and rename, leaving any other hard links untouched.
  If the platform or filesystem cannot rename over an existing file (including
  some Windows configurations), the command fails and leaves the destination
  unchanged. Special files and symlinks are refused.
- Scaling is integer nearest-neighbor only, with exact 3:2 centering and black
  letterboxing. Vendor backends are rejected with a clear error.

The canonical desktop, browser and iOS UI is the shared Rune package
(`apps/rune/`, its own Cargo workspace and lockfile). It depends directly on
`crates/core` (`gba-native-core`), not on the host-side AOT crate or root facade,
and remains outside the default std-only workspace graph. Android stays on its
existing UI pending the Rune Android blocker tracked in
issue [#31](https://github.com/reisi007/gba-native/issues/31).

```text
./scripts/frontend.sh             # canonical Rune host gate (headless)
```

Launch the native Rune UI with:

```text
CARGO_TARGET_DIR=target/rune cargo run --locked --manifest-path apps/rune/Cargo.toml
```

The gate never opens a GPU window. Rune's Linux software
render and iOS simulator launch gates are in `.github/workflows/rune.yml`; see
[`apps/rune/README.md`](apps/rune/README.md) for evidence limits.

Rune is also the canonical browser application. Provision the pinned browser
tools/Chromium and run its browser gate:

```text
./scripts/web-browsers-install.sh   # pinned browser tools and Chromium
./scripts/rune-web-serve.sh          # build and serve the canonical Rune browser app
./scripts/web.sh --ci               # canonical Rune WASM + Chromium interaction gate
./scripts/web.sh --build-only       # partial Rune build/adapter checks; skips runtime E2E
```

Rune runs the synthetic demo and the input-tester fixture through the std-only
core. A build that sets `GBA_NATIVE_ROM_PATH` becomes a per-ROM compiled
one-game app: it compiles generated translated blocks, binds one image's
SHA-256/length/game code and starts on its play screen with Game Boy controls.
There is no runtime ROM picker. The one-game policy also enables the
host-seeded GPIO clock, and because GPIO-enabled buses are reference-only in the
core, the session executes the reference interpreter even though the translated
program is compiled in. The image stays beside the executable (or in the
same-origin web bundle) for data reads; the local opt-in
`GBA_NATIVE_EMBED_ROM=1` build embeds it for a single-file desktop executable
(decision D54). This is not BIOS boot and claims no retail compatibility;
unsupported behavior stops execution explicitly. Native live guest audio is
implemented through `cpal`, browser guest samples use Web Audio, and guest-save
persistence is not implemented. The default browser backend is WebGPU; Rune
WebGL is not enabled.

The separate `aot build --target wasm32-unknown-unknown` path produces a
ROM-bound WASM *execution module* and JS glue for a caller that already has a
browser app; it does not add HTML/JS, a renderer, input or persistence, and it
is not part of the Rune browser UI or browser gate. Its build requires the pinned
wasm-bindgen CLI from `./scripts/bootstrap-web-tools.sh` and the installed
`wasm32-unknown-unknown` Rust target.

## Build and test

```text
./scripts/short.sh     # fast: hard 500-line gate, Ratchet fast, fmt, clippy, fast tests
./scripts/full.sh      # short + debug/release tests, demo, native proof, Ratchet slow
./scripts/frontend.sh  # canonical Rune host gate: no live GPU window
./scripts/web.sh --ci  # canonical Rune browser gate and Chromium interactions
./scripts/save-tester.sh  # native save persistence (fresh/loaded, CLI slots)
./scripts/play-tester.sh  # native playback through a fake player on PATH
./scripts/android.sh   # Android NDK cross-build for all three ABIs
./scripts/android-app.sh  # signed synthetic Android APK (three ABIs)
```

Per-package commands are available when a smaller loop is useful:

```text
cargo test -p gba-native-core
cargo test -p gba-native-aot
cargo test -p gba-native
cargo run --bin quality-counter -- oversized --root . --max 500 --hard
```

The local-only name-entry regression is ignored by default and never runs in
CI. It needs a user-supplied, read-only retail ROM and writes evidence only
under `output/`:

```text
GBA_NATIVE_LOCAL_ROM=/path/to/read-only.gba \
  cargo test -p gba-native-core --release --test local_name_entry -- --ignored --nocapture
GBA_NATIVE_LOCAL_ROM=/path/to/read-only.gba \
  cargo test -p gba-native-core --release --test local_emerald_save -- --ignored --nocapture
```

The save test drives the observed intro/name/menu flow to an in-game save,
persists the 128 KiB flash image through the save library and reloads it. It
writes evidence only under `output/local-emerald-save-*`.

The underlying gates are `cargo fmt --check`,
`cargo clippy --all-targets -- -D warnings`, `cargo test` and
`cargo test --release`. The root workspace lists the root package,
`crates/core` and `crates/aot` in `default-members`, so those bare commands
select all three; `apps/rune` and `apps/android` are separate packages outside
that workspace. Ratchet is pinned to
release `v0.8.0` of `all-the-rest/ratchet-cli` (the tag is lightweight and
points at commit `dcb6a489d13aa9c7513584caf739deb7d97dcaee`); CI installs it with the official
action pinned to the commit. Locally the scripts use `RATCHET_BIN` or
`ratchet` on `PATH`, validate the version and fail closed when it is missing:

```text
RATCHET_BIN=/path/to/ratchet-0.8.0 ./scripts/short.sh
RATCHET_BIN=/path/to/ratchet-0.8.0 ./scripts/full.sh
```

The scripts resolve the repository root themselves, so they can be run from
any working directory. The pinned source can be built from the `v0.8.0` tag of
`all-the-rest/ratchet-cli`; the scripts never download or install anything.

Every maintained Rust source/test file is limited to 500 physical lines
(blank and comment lines included, a trailing newline adds no phantom line).
That population includes `apps/rune/src` and its tests. The root-level `target/`,
`output/` and `.git` directories hold generated
build/runtime or version-control artifacts and are not part of the maintained
source population. The exemption is positional: a nested directory with one of
those names, such as `src/output/` or `apps/rune/target/`, is scanned like
any other source directory. `scripts/short.sh`, `scripts/frontend.sh` and CI
run the hard limit directly, so the
zero-debt Ratchet baseline cannot be edited to dilute it.

The frontend gates override `CARGO_TARGET_DIR` to root-level ignored locations
before Cargo commands. Rune uses `target/rune`; pinned Node/npm/wasm-bindgen
tools stay under `target/tools` and `target/web-tools`. Do not run Cargo inside
an app without a root-level target: nested generated files are scanned as
maintained sources.

After a successful `short.sh`, `full.sh` or canonical Rune build gate,
`scripts/target-gc.py` bounds Cargo artefacts in the two canonical roots
`target/` and `target/rune` (default 5 GiB per root via `TARGET_GC_MAX_GB`,
files untouched for at least 7 days). It refuses to delete while a
Cargo/rustc build for this repository is active (fail-closed), accounts for
hardlinks correctly, and never touches `output/`, `target/tools`,
`target/web-tools`, `target/rune-bound` or other non-Cargo artefacts. GC is
advisory and never changes a gate's exit status; there is no scheduled sweep.
Run `python3 scripts/target-gc.py --dry-run` to inspect before pruning, or
`python3 scripts/test_target_gc.py` for its regression tests.

The native integration test requires only the installed Cargo/rustc. It creates
a fresh generated crate in an owned temporary directory, uses `--offline` and a
separate `CARGO_TARGET_DIR`, and removes that directory afterwards. The harness
builder accepts only a non-existing crate directory, creates its files with
`create_new`, and generates a manifest that depends only on the sibling
`gba-native-core` package (never the AOT crate or root facade). A separate
target-profile test derives the installed host triple and builds the generated
harness in release mode with `--target`, then runs it against the synthetic
fixture and checks wrong-ROM rejection; it is host-toolchain evidence, not a
cross-compilation claim. The workspace contract tests additionally list the
complete baseline test inventory in a fresh target directory with an empty
`CARGO_HOME`, and execute the bare CLI commands from an unrelated working
directory. No network, third-party crate, commercial ROM or BIOS is needed.

## Open work

Open work is tracked in [GitHub Issues](https://github.com/reisi007/gba-native/issues)
and assigned to `reisi007`; this README does not duplicate issue status. The
honest gaps by area:

- This milestone and verification — [#1](https://github.com/reisi007/gba-native/issues/1),
  quality foundation — [#2](https://github.com/reisi007/gba-native/issues/2)
- CPU, BIOS, timing/DMA/IRQ, PPU, input/audio, saves/RTC —
  [#5](https://github.com/reisi007/gba-native/issues/5),
  [#6](https://github.com/reisi007/gba-native/issues/6),
  [#4](https://github.com/reisi007/gba-native/issues/4),
  [#3](https://github.com/reisi007/gba-native/issues/3),
  [#7](https://github.com/reisi007/gba-native/issues/7),
  [#8](https://github.com/reisi007/gba-native/issues/8)
- Rune frontend cutover/platform verification —
  [#30](https://github.com/reisi007/gba-native/issues/30)
- Per-ROM native application, standalone builds, Android/iOS packaging and WebAssembly —
  [#9](https://github.com/reisi007/gba-native/issues/9),
  [#10](https://github.com/reisi007/gba-native/issues/10),
  [#11](https://github.com/reisi007/gba-native/issues/11),
  [#24](https://github.com/reisi007/gba-native/issues/24)
- REA evidence and retail compatibility —
  [#12](https://github.com/reisi007/gba-native/issues/12),
  [#14](https://github.com/reisi007/gba-native/issues/14)
- Spatial FSR, DLSS/ML/temporal FSR —
  [#13](https://github.com/reisi007/gba-native/issues/13),
  [#16](https://github.com/reisi007/gba-native/issues/16)
- AOT discovery, native self-modifying-RAM harness regression, performance and
  artifact trust — [#15](https://github.com/reisi007/gba-native/issues/15),
  [#17](https://github.com/reisi007/gba-native/issues/17),
  [#18](https://github.com/reisi007/gba-native/issues/18),
  [#19](https://github.com/reisi007/gba-native/issues/19)

These issues remain open; the bounded SWI/HLE implementation and its synthetic
tests do not close the broader CPU, playability or REA issues. The reference
interpreter already has a committed self-modifying-RAM regression
(`crates/core/tests/cpu.rs::ram_code_is_decoded_fresh_after_self_modification`).
Issue #17 now also has the dedicated *native harness* regression
(`crates/aot/tests/aot_ram.rs`): four fresh RAM fallbacks across two visits, no
RAM block in the artifact, and the patched `MOV r0,#2` observed. It remains
open pending independent verification and CI; local tests alone do not close it.

## Supported subset (short version)

- ARM: all sixteen data-processing operations (`AND`, `EOR`, `SUB`, `RSB`,
  `ADD`, `ADC`, `SBC`, `RSC`, `TST`, `TEQ`, `CMP`, `CMN`, `ORR`, `MOV`, `BIC`,
  `MVN`) with immediate or register operands and LSL/LSR/ASR/ROR/RRX shifts by
  immediate or by the low eight bits of a register; `B`, `BL` and `BX`.
  Documented PC reads (`+8`, or `+12` for register-specified shifts), ALU PC
  writes with `S=0`, and PC wrapping are implemented. `S=1` with `Rd=PC`
  restores CPSR from the current mode's valid SPSR and uses the computed result
  as the state-aligned PC; USER/SYSTEM and invalid saved modes fail explicitly.
  ARMv5/newer exchange encodings are rejected. `MUL`/`MLA` use the register
  form; the architecturally unpredictable `MUL`/`MLA Rd=Rm` aliases follow the
  explicit prototype design policy in D21.
  `MRS`/`MSR` remain as before. Single word/byte
  `LDR`/`STR` support immediate-12 or shifted-register offsets, pre/post
  indexing, writeback and the documented PC base/source rules; `LDRH`/`STRH`/
  `LDRSB`/`LDRSH` add pre/post immediate or unshifted register offsets; ARM
  `LDM`/`STM` cover IA/IB/DA/DB with PC entries and ARMv4 base-in-list
  semantics. Condition fields 0..14 are evaluated; field 1111b is reserved and
  rejected explicitly. Immediate payloads are classified by bit 25 and
  independently swept over all imm8/rotation values.
- CPU state: the seven ARM7TDMI modes, shared r0-r7, FIQ-only r8-r12 banking,
  per-exception r13/r14 banks with USER/SYSTEM sharing, and independent
  FIQ/IRQ/SVC/ABT/UND SPSRs. MSR mode writes switch banks; USER control writes
  are ignored as documented; invalid modes and T-bit changes error before
  mutation; USER/SYSTEM SPSR access errors. Typed ARM/Thumb SWI has a bounded
  SVC frame, six default-service HLE dispatch (with opt-in decompression and
  BgAffineSet/ObjAffineSet) and full CPSR return. VBlank and
  timer-overflow IRQ dispatch uses the documented six-word IRQ frame, ARM
  handler pointer and bounded exception return without fetching BIOS code; BIOS
  boot and timing are not implemented.
- Thumb: register ALU operations including `MUL`, shift by
  immediate and by register, `ADC`/`SBC`/`NEG`/`TST`/`CMN`, `MOV`/`ADD`/`SUB`
  register and immediate forms, high-register `ADD`/`CMP`/`MOV` (low/low
  `MOV`/`CMP` are an explicit **Design** extension beyond the documented
  high-register encodings), `ADR`, `ADD PC/SP`, `ADD`/`SUB SP,#imm`, both
  halves of `BL`, `BX`, literal `LDR`, word/byte register and immediate
  transfers, SP-relative word transfers, immediate/register `LDRH`/`STRH`,
  register `LDSB`/`LDSH`, `PUSH`/`POP`, `LDMIA`/`STMIA`, and conditional or
  unconditional `B`, and typed SWI to the six default documented HLE services
  (with the explicit decompression and BgAffineSet/ObjAffineSet opt-ins). The
  ARMv5 `BLX` second half and register form are rejected; the ARMv4 empty-list
  `LDMIA`/`STMIA` R15/`+0x40` quirk is implemented while empty stack lists remain
  explicit errors. An unaligned SP/base aligns
  only the transferred addresses while writeback uses the original base
  (Design policy).
- Memory/I/O: EWRAM and IWRAM mirrors, documented palette/VRAM/OAM regions plus
  explicit prototype palette/VRAM/OAM alias policies, three ROM windows, selected
  display/input/WAITCNT/DMA/IRQ/sound/timer registers. Timers advance from the
  same nominal three-cycle-per-instruction mapping as `VCOUNT`, including
  prescaler, cascade, reload and overflow-IRQ support; this is not cycle-accurate
  timing. Unused I/O writes are ignored and recorded; unmodelled reads remain
  errors. There is no open bus, save support, cycle timing, audio generation or
  timer-driven sound/DMA request.
- Display: 240x160 static snapshot. Mode 0 BG0-BG3 text + OBJ, Mode 1
  BG0/BG1 text + BG2 affine + OBJ, and a bounded Mode 2 slice with enabled
  BG2/BG3 affine layers + OBJ; Window 0/1 and OBJ-window priority,
  alpha/brightness blending and BG/OBJ mosaic; modes 3-5 retain the bitmap
  paths. OBJ character mapping supports 1D and 2D layouts. Mosaic and double-size
  affine OBJ are static-snapshot only. Semi-transparent OBJ mode, a full Mode 2
  PPU and scanline effects are unsupported; bitmap modes reject window enables.
- AOT: only immutable ROM blocks; unknown targets use the reference interpreter;
  RAM is always interpreted freshly.

See `docs/clean-room/gba-contract.md` for exact behavior and limits.

## Clean-room boundary

Implementation is based on public hardware documentation. No third-party
emulator implementation, game decompilation, BIOS code or leaked development
kit was used. The same agent read public specifications and wrote the code; this
is **not** a formal two-team/legal clean-room process. See
`docs/clean-room/protocol.md`, `sources.md` and `rea-status.md`.

The supplied commercial ROM is never modified, copied into version control,
disassembled through REA, or used by automated tests.
