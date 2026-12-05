# RedrainCast native dependencies

Public build materials for **FFmpeg 7.1.3**. Canonical Android r4 inputs add the
exact pinned SWR support instrumentation; **r4 is not published and has no
official consumer checksum yet**. Published Android r3 remains an immutable,
unmodified-source historical package. The separate Windows runtime builds a
minimal codec feature set from the same upstream source, with libopus linked
into FFmpeg. The Android AAR
contains no application code, JNI implementation, Java, Kotlin, codec, network
support, DEX, or runtime fallback. Its small C smoke test is only a build-time
linker probe and is not shipped in the AAR.

## Canonical Android r4 contract (publication pending)

The normal build/package path requires all three instrumented ABIs, not an
optional local switch. A future explicitly authorized Android-only release
does not rebuild or change Windows r3. Historical immutable releases remain
available. A tag below is an intended identity, not a published pin.

| Property | Value |
|---|---|
| Intended Android release tag | `redraincast-ffmpeg-7.1.3-r4` |
| Android asset / Gradle version | `ffmpeg-pcm-android-7.1.3-r4.aar` / `7.1.3-r4` |
| Prefab package / schema | `redrain_ffmpeg` / `2` |
| Prefab numeric version | `7.1.3.4` (schema requires a CMake-compatible numeric version) |
| Targets | `redrain_ffmpeg::swresample`, `redrain_ffmpeg::avutil` |
| ABIs | `arm64-v8a`, `armeabi-v7a`, `x86_64` |
| Minimum Android API / NDK | `30` / `27.2.12479018` (Prefab major `27`) |
| Linkage / STL | static PIC / none |
| FFmpeg source SHA256 | `f0bf043299db9e3caacb435a712fc541fbb07df613c4b893e8b77e67baf3adbe` |
| SWR support ABI / patch digest | `1` / `779d19710213f366be362bc6c3108a19aa63767ca7d4f434826b6056bafc8f7c` |
| Installed public header | `libswresample/redrain_provenance.h` |

Git preserves the four instrumentation inputs byte-for-byte. The generated
build-identity header retains the reviewed CRLF bytes on every host; this changes
neither its macro content nor FFmpeg DSP arithmetic.

The workflow's explicit `platform=android` path includes Android source,
build materials, compliance/provenance and actual `SHA256SUMS`. Its separate
`platform=unified` path requires matching Android/Windows release tags before
building either platform. Windows r3 inputs and assets remain unchanged.

After authorized publication, download `SHA256SUMS` and verify each package before
consuming it. Releases are immutable; the workflow refuses an existing release
or tag and never replaces published assets.

## Android consumer

The following r3 example describes the existing published package. Do not
replace a shipping dependency/checksum with r4 until its genuinely final
official artifact and authorized immutable availability are verified.

In `settings.gradle.kts`, within `dependencyResolutionManagement.repositories`:

```kotlin
ivy {
    name = "redrainNativeReleases"
    url = uri("https://github.com/arisewanggithub/RedrainCast-Native/releases/download")
    patternLayout {
        artifact("ffmpeg-pcm-android-[revision]/[artifact]-[revision].[ext]")
        artifact("redraincast-ffmpeg-[revision]/[artifact]-[revision].[ext]")
    }
    metadataSources { artifact() }
    content { includeModule("dev.redraincast.native", "ffmpeg-pcm-android") }
}
```

In the consuming Android module:

```kotlin
android {
    ndkVersion = "27.2.12479018"
    defaultConfig {
        minSdk = 30
        ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a", "x86_64") }
    }
    buildFeatures { prefab = true }
}
dependencies {
    implementation("dev.redraincast.native:ffmpeg-pcm-android:7.1.3-r3@aar")
}
```

The application retains its **own** small JNI wrapper:

```cmake
find_package(redrain_ffmpeg CONFIG REQUIRED)
target_link_libraries(your_jni_target PRIVATE
    redrain_ffmpeg::swresample redrain_ffmpeg::avutil)
target_link_options(your_jni_target PRIVATE
    -Wl,-z,max-page-size=16384 -Wl,-z,common-page-size=16384)
```

`swresample` exports the Prefab intra-package dependency `:avutil` and `-lm`.
`avutil` also exports `-lm`. Public include paths are platform-specific so each
ABI gets its own generated `libavutil/avconfig.h`. Do not manually add FFmpeg
header or archive paths. These static archives do not themselves have LOAD
segments; the consuming shared object must set its own 16 KiB alignment.

## Build, validate, release

The [non-publishing Android PR workflow](.github/workflows/android-ci.yml) is the
canonical artifact producer for source changes. It checks out the real PR head
commit (not GitHub's synthetic merge commit), builds all three A27 ABIs, validates
the deterministic AAR and actual Prefab/CMake links, and uploads the AAR,
provenance, corresponding source, compliance/build materials and `SHA256SUMS`.
Its read-only permissions cannot publish a release or reserve a tag. Prefer
these CI artifacts to a duplicate full local ABI matrix; use targeted local
checks when a concrete blocker or missing CI coverage justifies them.

The manually dispatched [release workflow](.github/workflows/release.yml)
selects Android-only (default) or explicitly unified assets. Three separate
Ubuntu 24.04 runners build the Android ABI matrix. Windows runners execute only
for the explicitly unified path with matching platform tags.
The [package contract](package.json) pins source, SHA, NDK, API and all feature
flags. Only `libavutil.a`, `libswresample.a` and their installed public headers
are staged. Assembly is deliberately disabled for parity with the tested
source-build configuration. The assembly check verifies disabled architecture
implementations; FFmpeg's `HAVE_INLINE_ASM` compiler capability probe can remain
true under the specified `--disable-asm` flag. No extra configuration flags
are added to change that capability probe. No local or application repository
build is needed.

1. Run `python3 -m unittest discover -s tests -v`, `bash -n scripts/build.sh`
   and `shellcheck scripts/build.sh` for changes.
2. With source/PR authorization, open a scoped branch and PR to obtain the
   non-publishing CI package. Do not require a duplicate full local ABI matrix.
   Branch/PR/build permission does not authorize merging or publishing.
3. Ensure repository **immutable releases** are enabled. An administrator can
   verify with `gh api repos/arisewanggithub/RedrainCast-Native/immutable-releases`.
   This settings endpoint requires administration access, unavailable to the
   built-in Actions token; no administrator credential is stored in the pipeline.
   The workflow separately asserts the published release's `immutable` field.
4. Only after separate source/publication authorization, run
   `gh workflow run release.yml --repo arisewanggithub/RedrainCast-Native -f platform=android`.
5. Inspect all matrix and packaging jobs. The workflow checks every archive
   object's ELF machine, disabled licensing/features, installed headers, and
   whole-archive shared-object linkage without undefined symbols.
6. Packaging is deterministic (sorted ZIP entries, fixed times/permissions,
   stored data); a second assembly is byte-compared. Google's checksum-pinned
   Prefab 2.1.0 CLI parses schema 2 and generates CMake integrations. Actual
   NDK links using the documented target names run for every ABI and verify
   16 KiB LOAD segment alignment before publication.
7. After every selected platform build and packaging check passes, the separately
   authorized job publishes one release directly (no draft) and verifies GitHub
   reports it immutable.

The build helper runs configure/make under a minimal environment with only an
explicit public tool path, private workspace, HOME, locale, source
epoch and the Windows process variables needed by compiler subprocesses.
The PR workflow preserves bounded command receipts and their sanitized output;
it does not upload environment dumps, SDK credentials or checkout authentication.
Artifacts use explicit staging allowlists. Generated
`config.h`, `config_components.h` and `config.mak` contain only these sanitized
build settings. Paths in those settings refer to the documented fixed
`/tmp/redrain-ffmpeg` CI workspace. Local receipts retain their actual private
workspace/tool paths and are not relabeled as CI builds.

Every Android AAR release contains:

* The deterministic AAR (six static libraries, ABI-specific public headers,
  Prefab metadata, upstream license/author notices and configuration/provenance).
* Original checksum-pinned `ffmpeg-7.1.3.tar.xz`: full corresponding source.
* `*-build-materials.tar.gz`: this exact repository revision, including workflow,
  build/packaging scripts, tests and instructions.
* `*-compliance.tar.gz`: upstream licenses/CREDITS, configurations, provenance,
  notices and consumer validation results.
* `provenance.json`, `consumer-validation.json`, `SHA256SUMS`.

`META-INF/redrain-swr.json` retains schema version 1 and the exact source/patch,
public-header SHA256, support ABI and required function list. Normal r4 records
all three ABIs, actual NDK 27.2, `publication=release-candidate`, and
`validation_scope=all-three-abi-producer-whole-archive-link-only`. It does not
claim runtime behavior or an early Prefab link. Per-ABI source inventories and
actual configure/tool/helper/smoke receipts accompany the package; the complete
ZIP hash map excludes only its own provenance entry. Compliance includes the
unchanged patch sources, support metadata, licenses and consumer receipts.

## Installed Windows tools and local source-keyed preparation

The Windows route reuses Git Bash and the NDK's own Windows make/LLVM tools;
it does not require WSL, MSYS2 installation or a Linux NDK. It is based on the
already exercised Windows FFmpeg configure/make boundary. Linux keeps its
native tools and out-of-tree build layout.

Use an existing checksum-verified upstream archive and installed NDK 27.2:

```powershell
python scripts\build.py arm64-v8a --ndk C:\Users\dadwan\AppData\Local\Android\Sdk\ndk\27.2.12479018 --work NEW_PRIVATE_ROOT --source-archive CACHED_FFMPEG_TAR --jobs 2 --plan-only
```

`--plan-only` hashes actual source/config/helper/tool inputs without configure,
make or installation. After coordinator review and build authorization, run
the same command without `--plan-only`, adding `--expect-key REVIEWED_SOURCE_KEY`.
Run only two ABI jobs at `--jobs 2` initially; launch the third after one
naturally completes, respecting memory and active users. Never share roots or
restart another session's tools.

`--resume` requires the retained checksum-pinned source and actual configure
receipt/config-file hashes. It reuses a valid configuration and make's partial
objects rather than extracting/configuring again. A genuinely failed configure
can be retried only with its recorded failure evidence. A completed matching
stage is verified/reused without another native build or smoke. Stdout,
warnings/stderr, command and natural exit are retained per attempt; no fake
configured stamps are written. Only make-installed public headers are accepted;
an invented `version.h` shadow cannot satisfy the checks.

After three actual ABI stages and their producer gates pass:

```powershell
python scripts\package.py --staging MERGED_STAGE --out NEW_DIST --local-source
```

Local provenance has `local_source`, genuine base HEAD, exact dirty scope and
content-hashed source inventory, **not** a fictional `build_commit`. The official
`--commit` route requires the actual clean reviewed HEAD. Future authorized
commit/provenance reassembly can reuse unchanged validated native bytes; it may
change AAR SHA256 without requiring a native rebuild. Never guess the final
official consumer pin from a local AAR.

Use installed SDK CMake/Ninja, Java and the checksum-verified cached Prefab 2.1
CLI with `scripts/validate_consumer.py` for all three actual target links.
`scripts/release_assets.py --dist NEW_DIST --source-archive CACHED_FFMPEG_TAR`
then preserves exact worktree source materials (including uncommitted patches),
checks package-bound all-ABI consumer receipts, and creates compliance and
actual checksums. These are local preparation steps, not publication authority.

To rebuild, extract the build materials on a **fresh** Ubuntu 24.04 runner with
Python 3.12+, bash, GNU make, host C compiler, and Android SDK command-line
tools. Install with
`"$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" "ndk;27.2.12479018"` and invoke
`bash scripts/build.sh ABI "$ANDROID_HOME/ndk/27.2.12479018"` separately for
each ABI on separate runners. Follow the workflow for merging, CLI validation
and compliance assets. FFmpeg source is downloaded/verified afresh. Generated
config files are supplied for inspection and relinking; regenerate them using
the helper rather than moving a configured build tree between machines.

Changing a platform package requires a new package revision. A single release
can contain packages with independent platform versions; the shared release tag
is just their common asset location. Keep each package's asset naming and
consumer checksum in sync. Never rebuild/replace a published package under its
old URL.
Archive contents are deterministic for identical build inputs; runner/compiler
changes can affect rebuilt binary bytes, so pin/retain the recorded toolchain
and use the released checksums as the artifact identity.

## Local-only Android SWR source candidate

Published r3 and its unmodified-source contract remain unchanged. Explicit
`--qualified-candidate` selection overlays [android-candidate.json](android-candidate.json)
on [package.json](package.json): `7.1.3-r4-candidate`, Prefab numeric version
`7.1.3.4`, no release tag, no published checksum or consumer pin. Read-only release
and remote tag discovery on 2026-12-04 found r3 as the latest unified revision
and no r4 tag; this is not a reservation or publication.

[third_party/ffmpeg-provenance](third_party/ffmpeg-provenance) contains unchanged
reviewed LGPL-2.1-or-later inputs. All four individual SHA256 values and the
ordered embedded patch digest
`779d19710213f366be362bc6c3108a19aa63767ca7d4f434826b6056bafc8f7c`
are checked before applying the instrumentation. The script additionally refuses
anything except the five exact unmodified upstream source inputs and hook
boundaries. No resampling math, hooks, or support schema is changed here.

Candidate staging explicitly installs `libswresample/redrain_provenance.h`
(SHA256 `23ec9d348f22522b149f11ab0e97096198dc2fe4c44f7aeabed3e5df428f3f4b`).
Support ABI 1 requires defined global functions `redrain_swr_enable`,
`redrain_swr_convert`, and `redrain_swr_build_identity`, plus the pinned embedded
source/patch identity. Undefined references, symbol-name strings, missing or
modified headers, uninstrumented r3 metadata, and mismatched NDK inputs are
rejected. The candidate smoke source references all three functions. Package
provenance claims source-contract/build-link checks only, not runtime behavior,
device validation, or cross-target behavioral qualification. Candidate notices
and the exact patch sources accompany the AAR.

After separate authorization to compile, each ABI needs a fresh isolated Linux
runner with the existing API 30 / NDK `27.2.12479018` toolchain and unchanged
static-PIC / assembly-disabled flags:

```sh
bash scripts/build.sh ABI "$ANDROID_HOME/ndk/27.2.12479018" --qualified-candidate
```

This selects `/tmp/redrain-ffmpeg-swr-candidate`, never the r3 workspace. Merge
the three candidate stages and invoke:

```sh
python3 scripts/package.py --qualified-candidate --staging STAGING \
    --out NEW_OUTPUT --commit FULL_SOURCE_COMMIT
```

Both normal r4 and optional candidate assemblers retain the strict full-three-ABI,
integrity/configuration/ELF and whole-archive 16 KiB smoke requirements. No
partial-ABI release or fallback is accepted; existing output evidence is not
overwritten. The release workflow selects normal r4, not this optional mode.
An uncommitted local source preparation is not a published build commit.

The previously qualified Android x86_64 artifacts use NDK `30.0.16248370`
(clang 21), not the producer's pinned NDK 27.2. This difference alone does not
prove ABI incompatibility. [scripts/package_local_candidate.py](scripts/package_local_candidate.py)
provides a separate, explicitly local x86_64-only import from the checksum-pinned
v7 qualification manifest. It verifies exact artifacts, source/patch inputs,
all 100 public headers, recorded configurations/toolchain, defined support
symbols, and the existing JNI object's 16 KiB alignment/no dynamic FFmpeg
dependency using the installed readelf. It preserves actual NDK 30 provenance
and recorded flags. It does not claim producer whole-archive smoke, Prefab
consumer relink, device execution, or other ABIs.

```sh
python scripts/package_local_candidate.py --qualification NATIVE_V7_JSON --out NEW_OUTPUT
```

This emits a deterministic, content-hashed
`ffmpeg-pcm-android-7.1.3-r4-candidate-local-x86_64-SHA256.aar`, including the
upstream notices/licenses, exact patch/source inputs, config and link evidence.
Only the existing static libraries and public headers are exposed as Prefab
modules; the JNI binary is not shipped. Its next validation is a controlled
consumer relink with the same existing NDK 30 and actual JNI source/flags,
with the candidate Prefab targets replacing direct archive/header paths.
That relink requires separate coordinator authorization; no configure/make or
toolchain migration is necessary to assess reuse.

The full-three-ABI producer mode remains independent. Remaining authorized jobs are one per
ABI keyed by upstream SHA256, the ordered patch digest, complete candidate
specification, ABI, and actual compiler/toolchain identity. All three must
install the pinned public header and pass the producer checks before full
candidate assembly. Publication and production consumer pinning remain separate
decisions.

## Minimal Windows codec runtime

[`windows.json`](windows.json) separately defines the Windows shared-library
build. It uses the same checksum-pinned FFmpeg 7.1.3 source but disables all
features by default and enables H.264, HEVC, AAC and Opus decoders, AAC and
libopus encoders, resampling, and D3D11VA H.264/HEVC hardware configurations.
The libopus 1.5.2 source is checksum-pinned and built as a static library into
FFmpeg's shared `avcodec-61.dll`; there is no separate libopus runtime DLL.
Opus runtime CPU detection is disabled for Windows ARM64 because its 1.5.2
autotools implementation lacks that platform's detection method; baseline
ARM64 optimizations remain available without requiring optional CPU features.
The release includes the Opus source and license alongside FFmpeg's build
materials and provenance. GPL, nonfree,
version3, format/demuxer, filter, network and program support remain disabled.
The ARM64 and x64 builds preserve the FFmpeg 7.1 ABI consumed by
`FFmpeg.AutoGen` 7.1.1.
The manually dispatched
[unified release workflow](.github/workflows/release.yml) builds and validates
the Android package and both Windows architectures, then publishes all
platform assets together in one public immutable release. It does not create a
draft. Android Prefab/CMake consumer validation and Windows codec/ABI smoke
tests, including AAC and Opus encode/decode, run before publication. The
release includes matching sources, build materials, generated configuration,
license notices, provenance and combined checksums. The Windows `r1` asset also passed the receiver synthetic
H.264 self-test; this did not include a physical-device cast.

Platform asset names and package versions remain independent; only the release
tag is shared. The Android Maven/Ivy artifact coordinate remains
`ffmpeg-pcm-android`.

For a local build, use MSYS2 `CLANGARM64` with the ARM64 toolchain or `MINGW64`
with the x64 toolchain, plus `make`, `nasm`, `python` and the target's `pkgconf`; run
`python scripts/build_windows.py arm64` or `python scripts/build_windows.py x64`
from the repository root. The script refuses a mismatched MSYS2 environment or
an existing build directory. Run `python -m unittest discover -s tests -v`
before changing the build contract or release workflow.

## Licensing

Original packager materials are [MIT](LICENSE). FFmpeg retains its upstream
copyright/author notices and **LGPL-2.1-or-later** terms; it is not relicensed.
The Windows runtime also includes libopus under its upstream BSD-style
license; its copyright notice and license accompany each Windows package.
GPL, nonfree and version3 are explicitly disabled and checked in `config.h`.
See [NOTICE](NOTICE) and the accompanying full upstream source and licenses.
Applications statically linking these libraries must separately meet their
LGPL notice/source/relink obligations; this package is not a waiver.
