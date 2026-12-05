import importlib.util
import contextlib
import io
import json
import struct
import subprocess
import sys
import tempfile
import tarfile
import unittest
import zipfile
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from common import MODULES, SPEC, aar_filename, sha256, verify_archive, verify_config, verify_load_alignment
from common import ROOT, android_spec, json_sha256, source_identity, write_json
import build as builder
import release_assets

loader = importlib.util.spec_from_file_location("packager", Path(__file__).resolve().parents[1]
                                              / "scripts/package.py")
packager = importlib.util.module_from_spec(loader)
loader.loader.exec_module(packager)


def archive_bytes(machine):
    body = bytearray(64)
    body[:6] = b"\x7fELF" + bytes([1 if machine == 40 else 2, 1])
    struct.pack_into("<HH", body, 16, 1, machine)
    header = f"{'test.o/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(body):<10}`\n".encode()
    return b"!<arch>\n" + header + body


def config_text():
    disabled = ("GPL", "NONFREE", "VERSION3", "AVCODEC", "AVFORMAT", "AVDEVICE",
                "AVFILTER", "SWSCALE", "POSTPROC", "NETWORK", "SHARED",
                "FFMPEG", "FFPLAY", "FFPROBE")
    return ("".join(f"#define CONFIG_{key} 0\n" for key in disabled)
            + "".join(f"#define CONFIG_{key} 1\n" for key in ("STATIC", "AVUTIL", "SWRESAMPLE"))
            + '#define FFMPEG_LICENSE "LGPL version 2.1 or later"\n'
            + "#define ARCH_AARCH64 0\n#define ARCH_ARM 0\n#define ARCH_X86 0\n"
            + "#define HAVE_INLINE_ASM 1\n#define HAVE_X86ASM 0\n")


def support_archive(machine, spec, undefined=False, wrong_identity=False):
    is64 = machine != 40
    header_size, section_size = (64, 64) if is64 else (52, 40)
    names = b"\0redrain_swr_enable\0redrain_swr_convert\0redrain_swr_build_identity\0"
    symbols = bytearray(24 if is64 else 16)
    for name in (b"redrain_swr_enable", b"redrain_swr_convert", b"redrain_swr_build_identity"):
        index = 0 if undefined else 1
        symbols += (struct.pack("<IBBHQQ", names.index(name), 0x12, 0, index, 0, 1)
                    if is64 else struct.pack("<IIIBBH", names.index(name), 0, 1, 0x12, 0, index))
    identity = (f"ffmpeg-{spec['source_version']}/{spec['source_sha256'].upper()}/redrain-swr-v1/"
                f"{'0' * 64 if wrong_identity else spec['instrumentation']['patch_sha256']}/").encode()
    body = bytearray(header_size + 4 * section_size)
    body[:6] = b"\x7fELF" + bytes([2 if is64 else 1, 1])
    struct.pack_into("<HH", body, 16, 1, machine)
    struct.pack_into("<Q" if is64 else "<I", body, 40 if is64 else 32, header_size)
    struct.pack_into("<HH", body, 58 if is64 else 46, section_size, 4)
    for i, (kind, data, link, width) in enumerate(
            ((1, identity, 0, 0), (3, names, 0, 0), (2, symbols, 2, 24 if is64 else 16)), 1):
        section = (0, kind, 0, 0, len(body), len(data), link, 0, 1, width)
        struct.pack_into("<IIQQQQIIQQ" if is64 else "<IIIIIIIIII",
                         body, header_size + i * section_size, *section)
        body += data
    header = f"{'support.o/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(body):<10}`\n".encode()
    return b"!<arch>\n" + header + body + (b"\n" if len(body) % 2 else b"")


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.stage = Path(self.temp.name)
        identity = source_identity()
        for abi, target in SPEC["abis"].items():
            root = self.stage / abi
            for directory in ("lib", "include/libavutil", "include/libswresample", "config", "licenses"):
                (root / directory).mkdir(parents=True, exist_ok=True)
            for module in MODULES:
                library = (support_archive(target["machine"], SPEC) if module == "swresample"
                           else archive_bytes(target["machine"]))
                (root / "lib" / f"lib{module}.a").write_bytes(library)
                (root / f"include/lib{module}/{module}.h").write_text("/* fixture */\n")
            (root / "include/libavutil/avconfig.h").write_text("#define AV_HAVE_BIGENDIAN 0\n")
            (root / "include/libswresample/redrain_provenance.h").write_bytes(
                (ROOT / "third_party/ffmpeg-provenance/redrain_provenance.h").read_bytes())
            (root / "config/config.h").write_text(config_text())
            (root / "config/config_components.h").write_text("/* components fixture */\n")
            (root / "config/config.mak").write_text("/* configure fixture */\n")
            (root / "licenses/COPYING.LGPLv2.1").write_text("license fixture\n")
            write_json(root / "source-inputs.json", identity)
            self.metadata = {
                "spec": SPEC, "abi": abi, "api": 30, "ndk": SPEC["ndk"],
                "stl": "none", "static": True, "elf_machine": target["machine"],
                "object_counts": {module: 1 for module in MODULES},
                "host": "windows-x86_64", "work": str(root),
                "configure_arguments": [f"--prefix={root.as_posix()}/install"],
                "toolchain": {"clang": {"path": "fixture", "sha256": "f" * 64}},
                "helper_inputs": {name: identity["files"][name] for name in
                                 ("scripts/build.py", "scripts/build.sh", "scripts/common.py", "tests/smoke.c")},
                "config_files": {name: sha256(root / "config" / Path(name).name) for name in
                                 ("config.h", "config_components.h", "ffbuild/config.mak")},
                "patched_source_inputs": {**SPEC["instrumentation"]["patched_sources"],
                                          **{name: digest for name, digest in SPEC["instrumentation"]["files"].items()
                                             if name != "instrument.py"}},
                "smoke": {"whole_archive": True, "no_undefined": True, "load_alignments": [16384],
                          "natural_exit_code": 0, "defined_support_functions": [
                              "redrain_swr_enable", "redrain_swr_convert", "redrain_swr_build_identity"]},
                "files": {p.relative_to(root).as_posix(): sha256(p)
                          for p in root.rglob("*") if p.is_file()},
            }
            self.set_keys(self.metadata, abi)
            write_json(root / "manifest.json", self.metadata)

    def set_keys(self, metadata, abi):
        inputs = {"spec": metadata["spec"], "abi": abi, "host": metadata["host"],
                  "toolchain": metadata["toolchain"], "configure_arguments": [
                      flag.replace(metadata["work"].replace("\\", "/"), "<work>")
                      for flag in metadata["configure_arguments"]]}
        metadata["configure_key"] = json_sha256(inputs)
        metadata["source_key"] = json_sha256({"configure_inputs": inputs, "helpers": metadata["helper_inputs"]})

    def assemble(self):
        return packager.assemble(self.stage, "a" * 40)[0]

    def test_aar_asset_name_is_independent_of_release_tag(self):
        self.assertEqual(aar_filename(), f"{SPEC['artifact']}-{SPEC['version']}.aar")
        self.assertEqual(aar_filename(), "ffmpeg-pcm-android-7.1.3-r4.aar")

    def test_deterministic_schema_and_contents(self):
        first = self.assemble()
        self.assertEqual(first, self.assemble())
        aar = self.stage / "test.aar"
        aar.write_bytes(first)
        with zipfile.ZipFile(aar) as archive:
            prefab = json.loads(archive.read("prefab/prefab.json"))
            self.assertEqual(prefab, {"schema_version": 2, "name": "redrain_ffmpeg",
                                     "version": "7.1.3.4", "dependencies": []})
            support = json.loads(archive.read("META-INF/redrain-swr.json"))
            self.assertEqual(support["publication"], "release-candidate")
            self.assertEqual(support["abis"], list(SPEC["abis"]))
            provenance = json.loads(archive.read("META-INF/provenance.json"))
            self.assertEqual(set(archive.namelist()),
                             set(provenance["files"]) | {"META-INF/provenance.json"})
            for abi in SPEC["abis"]:
                for module in MODULES:
                    base = f"prefab/modules/{module}/libs/android.{abi}"
                    metadata = json.loads(archive.read(f"{base}/abi.json"))
                    self.assertEqual(metadata, {"abi": abi, "api": 30, "ndk": 27,
                                                "stl": "none", "static": True})
                    self.assertIn(f"{base}/lib{module}.a", archive.namelist())
                self.assertIn(f"prefab/modules/avutil/libs/android.{abi}/include/libavutil/avconfig.h",
                              archive.namelist())
            swr = json.loads(archive.read("prefab/modules/swresample/module.json"))
            self.assertEqual(swr["export_libraries"], [":avutil", "-lm"])
            self.assertFalse(any(n.endswith((".so", ".dex", ".class", ".jar"))
                                 for n in archive.namelist()))

    def test_missing_abi_rejected(self):
        (self.stage / "x86_64").rename(self.stage / "wrong")
        with self.assertRaisesRegex(ValueError, "ABIs"):
            self.assemble()

    def test_tampering_rejected(self):
        (self.stage / "x86_64/lib/libavutil.a").write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "integrity"):
            self.assemble()

    def test_wrong_version_rejected(self):
        path = self.stage / "x86_64/manifest.json"
        value = json.loads(path.read_text())
        value["spec"]["ndk"] = "28"
        write_json(path, value)
        with self.assertRaisesRegex(ValueError, "contract"):
            self.assemble()

    def test_wrong_elf_rejected(self):
        path = self.stage / "wrong.a"
        path.write_bytes(archive_bytes(40))
        with self.assertRaisesRegex(ValueError, "machine"):
            verify_archive(path, 183)

    def test_all_archive_members_verified(self):
        path = self.stage / "mixed.a"
        path.write_bytes(archive_bytes(183) + archive_bytes(40)[8:])
        with self.assertRaisesRegex(ValueError, "machine"):
            verify_archive(path, 183)

    def test_bad_alignment_rejected(self):
        self.assertEqual(verify_load_alignment(" LOAD 0x0 0x0 0x0 0x1 0x1 R E 0x4000"), [16384])
        for output in ("", " LOAD 0x0 0x0 0x0 0x1 0x1 R E 0x1000"):
            with self.assertRaises(ValueError):
                verify_load_alignment(output)

    def test_license_and_configuration_rejected(self):
        verify_config(config_text())
        for key in ("CONFIG_GPL", "CONFIG_NONFREE", "CONFIG_VERSION3", "CONFIG_AVCODEC"):
            with self.assertRaises(ValueError):
                verify_config(config_text().replace(f"{key} 0", f"{key} 1"))
        for key in ("ARCH_AARCH64", "ARCH_ARM", "ARCH_X86", "HAVE_X86ASM"):
            with self.assertRaises(ValueError):
                verify_config(config_text().replace(f"{key} 0", f"{key} 1"))

    def test_manifest_has_no_mutable_build_run_identity(self):
        _, manifest = packager.assemble(self.stage, "b" * 40)
        self.assertEqual(manifest["build_commit"], "b" * 40)
        self.assertNotIn("run_id", manifest)

    def candidate_stages(self, undefined=False, wrong_identity=False):
        spec = android_spec(True)
        for abi, target in spec["abis"].items():
            root = self.stage / abi
            (root / "lib/libswresample.a").write_bytes(
                support_archive(target["machine"], spec, undefined, wrong_identity))
            (root / "include/libswresample/redrain_provenance.h").write_bytes(
                (ROOT / "third_party/ffmpeg-provenance/redrain_provenance.h").read_bytes())
            metadata = json.loads((root / "manifest.json").read_text())
            metadata["spec"] = spec
            self.set_keys(metadata, abi)
            metadata["files"] = {p.relative_to(root).as_posix(): sha256(p)
                                 for p in root.rglob("*")
                                 if p.is_file() and p.name != "manifest.json"}
            write_json(root / "manifest.json", metadata)

    def test_candidate_contract_and_pinned_header_packaged(self):
        self.candidate_stages()
        first, manifest = packager.assemble(self.stage, "a" * 40, True)
        self.assertEqual(first, packager.assemble(self.stage, "a" * 40, True)[0])
        self.assertEqual(manifest["spec"]["publication"], "local-only")
        self.assertIsNone(manifest["spec"]["tag"])
        with self.assertRaisesRegex(ValueError, "contract"):
            self.assemble()
        aar = self.stage / "candidate.aar"
        aar.write_bytes(first)
        with zipfile.ZipFile(aar) as archive:
            support = json.loads(archive.read("META-INF/redrain-swr.json"))
            self.assertEqual(support["abis"], list(SPEC["abis"]))
            self.assertEqual(support["public_header_sha256"],
                             manifest["spec"]["instrumentation"]["files"]["redrain_provenance.h"])
            self.assertEqual(support["ndk"], manifest["spec"]["ndk"])
            for abi in SPEC["abis"]:
                self.assertEqual(archive.read(
                    f"prefab/modules/swresample/libs/android.{abi}/include/"
                    "libswresample/redrain_provenance.h"),
                    (ROOT / "third_party/ffmpeg-provenance/redrain_provenance.h").read_bytes())

    def test_normal_release_contract_cannot_masquerade_as_local_candidate(self):
        with self.assertRaisesRegex(ValueError, "contract"):
            packager.assemble(self.stage, "a" * 40, True)

    def test_candidate_support_rejects_missing_header_exports_and_identity(self):
        from common import verify_swr_contract
        spec = android_spec(True)
        root = self.stage / "x86_64"
        self.candidate_stages()
        header = root / "include/libswresample/redrain_provenance.h"
        original = header.read_bytes()
        header.unlink()
        with self.assertRaisesRegex(ValueError, "Missing installed"):
            verify_swr_contract(root, spec)
        header.write_bytes(original + b"\n")
        with self.assertRaisesRegex(ValueError, "header mismatch"):
            verify_swr_contract(root, spec)
        header.write_bytes(original)
        for undefined, wrong_identity, message in (
                (True, False, "exports"), (False, True, "build identity")):
            self.candidate_stages(undefined, wrong_identity)
            with self.assertRaisesRegex(ValueError, message):
                packager.assemble(self.stage, "a" * 40, True)

    def test_candidate_requires_all_abis_and_exact_ndk(self):
        self.candidate_stages()
        path = self.stage / "x86_64/manifest.json"
        metadata = json.loads(path.read_text())
        metadata["ndk"] = "30.0.16248370"
        write_json(path, metadata)
        with self.assertRaisesRegex(ValueError, "ABI provenance"):
            packager.assemble(self.stage, "a" * 40, True)
        self.candidate_stages()
        (self.stage / "x86_64").rename(self.stage / "wrong")
        with self.assertRaisesRegex(ValueError, "ABIs"):
            packager.assemble(self.stage, "a" * 40, True)

    def test_local_import_requires_pinned_qualification_before_reading_inputs(self):
        loader = importlib.util.spec_from_file_location(
            "local_candidate", ROOT / "scripts/package_local_candidate.py")
        local_candidate = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(local_candidate)
        path = self.stage / "unqualified.json"
        path.write_text("{}")
        with self.assertRaisesRegex(ValueError, "Qualified input integrity"):
            local_candidate.assemble(path)

    def test_default_rejects_uninstrumented_or_undefined_swr(self):
        root = self.stage / "x86_64"
        for content in (archive_bytes(62), support_archive(62, SPEC, undefined=True)):
            (root / "lib/libswresample.a").write_bytes(content)
            metadata = json.loads((root / "manifest.json").read_text())
            metadata["files"]["lib/libswresample.a"] = sha256(root / "lib/libswresample.a")
            write_json(root / "manifest.json", metadata)
            with self.assertRaises(ValueError):
                self.assemble()

    def test_dirty_local_inventory_is_not_labeled_as_official_commit(self):
        identity = source_identity()
        _, manifest = packager.assemble(self.stage, local_source=identity)
        self.assertNotIn("build_commit", manifest)
        self.assertEqual(manifest["local_source"], identity)
        with patch.object(packager, "source_identity", return_value={
                "base_commit": "a" * 40, "dirty_scope": [{"path": "package.json", "status": " M"}]}), \
                patch.object(sys, "argv", ["package.py", "--staging", str(self.stage),
                                          "--out", str(self.stage / "out"), "--commit", "a" * 40]):
            with self.assertRaisesRegex(ValueError, "actual clean reviewed HEAD"):
                packager.main()

    def test_compiler_key_or_config_evidence_tampering_rejected(self):
        path = self.stage / "x86_64/manifest.json"
        original = path.read_bytes()
        for field in ("toolchain", "config_files"):
            metadata = json.loads(original)
            if field == "toolchain":
                metadata[field]["clang"]["sha256"] = "0" * 64
            else:
                metadata[field]["config.h"] = "0" * 64
            write_json(path, metadata)
            with self.assertRaisesRegex(ValueError, "provenance|key integrity"):
                self.assemble()

    def test_compliance_keeps_patch_sources_and_rejects_stale_consumer_receipts(self):
        with tempfile.TemporaryDirectory() as output, tempfile.TemporaryDirectory() as materials:
            dist, inputs = Path(output), Path(materials)
            (inputs / "NOTICE").write_bytes((ROOT / "NOTICE").read_bytes())
            identity = {"repository": "fixture", "base_commit": "a" * 40,
                        "dirty_scope": [{"path": "NOTICE", "status": " M"}],
                        "base_commit_contains_dirty_changes": False,
                        "files": {"NOTICE": sha256(inputs / "NOTICE")}}
            identity["source_input_key"] = json_sha256(identity["files"])
            payload, manifest = packager.assemble(self.stage, local_source=identity)
            aar = dist / aar_filename()
            aar.write_bytes(payload)
            write_json(dist / "provenance.json", manifest)
            source = dist / f"ffmpeg-{SPEC['source_version']}.tar.xz"
            source.write_bytes(b"checksum-isolated source fixture")
            results = {abi: {"prefab_cmake_link": "passed", "natural_exit_code": 0,
                            "api": 30, "ndk": SPEC["ndk"], "aar_sha256": sha256(aar),
                            "load_alignments": [16384], "defined_support_functions": [
                                "redrain_swr_enable", "redrain_swr_convert", "redrain_swr_build_identity"]}
                       for abi in SPEC["abis"]}
            write_json(dist / "consumer-validation.json", results)
            with patch.object(release_assets, "sha256", side_effect=lambda path:
                              SPEC["source_sha256"] if path == source else sha256(path)):
                compliance, _ = release_assets.assemble(dist, identity, inputs)
                with tarfile.open(fileobj=io.BytesIO(compliance), mode="r:gz") as archive:
                    self.assertIn("META-INF/redrain-swr.json", archive.getnames())
                    patched = archive.extractfile("META-INF/source/ffmpeg-provenance/instrument.py").read()
                    self.assertEqual(patched, (ROOT / "third_party/ffmpeg-provenance/instrument.py").read_bytes())
                results["x86_64"]["aar_sha256"] = "0" * 64
                write_json(dist / "consumer-validation.json", results)
                with self.assertRaisesRegex(ValueError, "different package"):
                    release_assets.assemble(dist, identity, inputs)


class BuildInputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ndk = self.root / "ndk"
        self.tools = self.ndk / "toolchains/llvm/prebuilt/windows-x86_64/bin"
        self.tools.mkdir(parents=True)
        (self.ndk / "source.properties").write_text(f"Pkg.Revision = {SPEC['ndk']}\n")
        for name in ("clang.exe", "clang++.exe", "llvm-ar.exe", "llvm-ranlib.exe",
                     "llvm-strip.exe", "llvm-nm.exe", "llvm-readelf.exe"):
            (self.tools / name).write_bytes(name.encode())
        make = self.ndk / "prebuilt/windows-x86_64/bin/make.exe"
        make.parent.mkdir(parents=True)
        make.write_bytes(b"fixture make")
        self.bash = self.root / "Git/bin/bash.exe"
        self.bash.parent.mkdir(parents=True)
        self.bash.write_bytes(b"fixture launcher")
        for name in ("sh.exe", "bash.exe"):
            path = self.root / "Git/usr/bin" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture shell")

    def plan(self, work):
        return builder.build_plan("arm64-v8a", self.ndk, work, windows=True, bash=self.bash)

    def test_windows_keyed_plan_uses_installed_make_and_target_clang(self):
        first = self.plan(self.root / "one")
        second = self.plan(self.root / "two")
        self.assertEqual(first["source_key"], second["source_key"])
        self.assertEqual(first["cc"][1], "--target=aarch64-linux-android30")
        self.assertTrue(first["toolchain"]["make"]["path"].endswith("make.exe"))
        self.assertIn("--disable-asm", first["configure_arguments"])
        (self.tools / "clang.exe").write_bytes(b"changed tool")
        with self.assertRaisesRegex(ValueError, "toolchain inputs changed"):
            builder.verify_plan_inputs(first)
        self.assertNotEqual(first["source_key"], self.plan(self.root / "one")["source_key"])
        (self.ndk / "source.properties").write_text("Pkg.Revision = 30.0.16248370\n")
        with self.assertRaisesRegex(ValueError, "Wrong NDK"):
            self.plan(self.root / "one")

    def test_resume_requires_real_success_and_unchanged_configuration(self):
        build = self.root / "configured"
        (build / "ffbuild").mkdir(parents=True)
        (build / "config.h").write_text(config_text())
        (build / "config_components.h").write_text("fixture\n")
        (build / "ffbuild/config.mak").write_text("fixture\n")
        receipt = {"natural_exit_code": 0, "configure_key": "key",
                   "config_files": builder.config_hashes(build)}
        builder.verify_resume(build, receipt, {"configure_key": "key"})
        receipt["natural_exit_code"] = 1
        with self.assertRaisesRegex(ValueError, "successful configure"):
            builder.verify_resume(build, receipt, {"configure_key": "key"})
        receipt["natural_exit_code"] = 0
        (build / "config.h").write_text(config_text() + "changed\n")
        with self.assertRaisesRegex(ValueError, "Configured files changed"):
            builder.verify_resume(build, receipt, {"configure_key": "key"})

    def test_generated_identity_retains_exact_pin_on_both_hosts(self):
        header = self.root / "libswresample/redrain_build_identity.h"
        header.parent.mkdir()
        body = f'#define REDRAIN_SWR_PATCH_SHA256 "{SPEC["instrumentation"]["patch_sha256"]}"'.encode()
        for ending in (b"\n", b"\r\n"):
            with self.subTest(ending=ending):
                header.write_bytes(body + ending)
                builder.pin_generated_build_identity(self.root, SPEC)
                self.assertEqual(sha256(header),
                                 SPEC["instrumentation"]["patched_sources"]["redrain_build_identity.h"])
        header.write_bytes(b"unexpected generated input\n")
        with self.assertRaisesRegex(ValueError, "Unexpected generated"):
            builder.pin_generated_build_identity(self.root, SPEC)
        self.assertEqual(header.read_bytes(), b"unexpected generated input\n")

    def test_warning_and_failure_stderr_and_natural_exit_are_preserved(self):
        for code in (0, 7):
            with self.subTest(code=code), \
                    patch.object(builder.subprocess, "run", return_value=subprocess.CompletedProcess(
                        ["fixture"], code, "compiler output\n", "warning or failure\n")), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()) as stderr:
                if code:
                    with self.assertRaises(subprocess.CalledProcessError) as error:
                        builder.run(["fixture"], self.root, {})
                    self.assertEqual(error.exception.returncode, code)
                else:
                    builder.run(["fixture"], self.root, {})
                self.assertIn("warning or failure", stderr.getvalue())
                receipt = json.loads((self.root / "commands" / f"{1 if code == 0 else 2:03d}.json").read_text())
                self.assertEqual(receipt["natural_exit_code"], code)

    def test_installed_header_shadow_is_not_accepted(self):
        source, prefix, build = self.root / "source", self.root / "prefix", self.root / "build"
        names = ["version.h", "ffversion.h", *[f"fixture{i}.h" for i in range(97)], "avconfig.h"]
        for name in names:
            original = (build if name in ("avconfig.h", "ffversion.h") else source) / "libavutil" / name
            installed = prefix / "include/libavutil" / name
            original.parent.mkdir(parents=True, exist_ok=True)
            installed.parent.mkdir(parents=True, exist_ok=True)
            original.write_bytes(b"actual source or generated header")
            installed.write_bytes(original.read_bytes())
        (source / "libavutil/ffversion.h").write_bytes(b"stale archived version")
        (build / "libavutil/version.h").write_bytes(b"non-generated build shadow")
        builder.verify_installed_headers(prefix, source, build)
        (prefix / "include/libavutil/version.h").write_bytes(b"shadow")
        with self.assertRaisesRegex(ValueError, "differs from actual"):
            builder.verify_installed_headers(prefix, source, build)


if __name__ == "__main__":
    unittest.main()
