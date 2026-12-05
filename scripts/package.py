"""Strict, deterministic Prefab schema-2 AAR assembly (Python standard library)."""

import argparse
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

from common import MODULES, ROOT, REPOSITORY, require, sha256, verify_archive
from common import verify_config, write_json
from common import android_spec, json_sha256, source_identity, verify_swr_contract


def zip_bytes(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, content in sorted(files.items()):
            entry = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content)
    return output.getvalue()


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def prefab_files(spec):
    files = {
        "AndroidManifest.xml": (
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android" '
            'package="dev.redraincast.ffmpeg"><uses-sdk android:minSdkVersion="30"/>'
            "</manifest>\n"
        ).encode(),
        "prefab/prefab.json": json_bytes({
            "schema_version": 2, "name": spec["prefab_name"],
            "version": spec["prefab_version"], "dependencies": [],
        }),
        "META-INF/NOTICE": (ROOT / "NOTICE").read_bytes(),
    }
    if "instrumentation" in spec:
        files["META-INF/redrain-swr.json"] = json_bytes({
            "schema_version": 1, "support_abi": spec["instrumentation"]["abi"],
            "source_version": spec["source_version"], "source_sha256": spec["source_sha256"],
            "patch_sha256": spec["instrumentation"]["patch_sha256"],
            "public_header": "libswresample/redrain_provenance.h",
            "public_header_sha256": spec["instrumentation"]["files"]["redrain_provenance.h"],
            "required_functions": ["redrain_swr_enable", "redrain_swr_convert",
                                   "redrain_swr_build_identity"],
            "abis": list(spec["abis"]), "api": spec["api"], "ndk": spec["ndk"],
            "publication": spec["publication"], "validation_scope": spec["validation_scope"],
        })
        if spec["publication"] == "local-only":
            files["META-INF/NOTICE"] = (
                b"\nLOCAL UNPUBLISHED CANDIDATE: FFmpeg SWR contains the pinned "
                b"redrain-swr-v1 instrumentation (LGPL-2.1-or-later), support ABI 1.\n"
                b"No device/runtime or cross-target behavioral qualification is claimed.\n"
            ) + files["META-INF/NOTICE"].split(b"\n", 1)[1]
        for name in spec["instrumentation"]["files"]:
            files[f"META-INF/source/ffmpeg-provenance/{name}"] = (
                ROOT / "third_party/ffmpeg-provenance" / name).read_bytes()
    for module in MODULES:
        files[f"prefab/modules/{module}/module.json"] = json_bytes({
            "export_libraries": [":avutil", "-lm"] if module == "swresample" else ["-lm"],
        })
    return files


def assemble(staging, commit=None, qualified_candidate=False, local_source=None):
    spec = android_spec(qualified_candidate)
    require((commit is None) != (local_source is None), "Choose official commit or local source inventory")
    if commit is not None:
        require(re.fullmatch(r"[0-9a-f]{40}", commit), "Expected full build commit SHA")
    else:
        require(local_source["source_input_key"] == json_sha256(local_source["files"])
                and local_source["base_commit_contains_dirty_changes"] == (not local_source["dirty_scope"]),
                "Invalid local source identity")
    require({p.name for p in staging.iterdir()} == set(spec["abis"]), "Incomplete or extra ABIs")
    manifest = {"spec": spec, "build_repository": REPOSITORY, "abis": {}}
    if commit is not None:
        manifest["build_commit"] = commit
    else:
        manifest["local_source"] = local_source
    files = prefab_files(spec)
    for abi, target in spec["abis"].items():
        stage = staging / abi
        metadata = json.loads((stage / "manifest.json").read_text())
        require(metadata["spec"] == spec, f"Package contract mismatch: {abi}")
        require(metadata["abi"] == abi and metadata["api"] == spec["api"]
                and metadata["ndk"] == spec["ndk"] and metadata["stl"] == "none"
                and metadata["static"] is True, f"ABI provenance mismatch: {abi}")
        require(metadata["elf_machine"] == target["machine"], "ELF provenance mismatch")
        require(re.fullmatch(r"[0-9a-f]{64}", metadata["source_key"])
                and re.fullmatch(r"[0-9a-f]{64}", metadata["configure_key"]),
                "Missing keyed source/config provenance")
        actual = {p.relative_to(stage).as_posix(): sha256(p)
                  for p in stage.rglob("*") if p.is_file() and p.name != "manifest.json"}
        require(actual == metadata["files"], f"Staging integrity mismatch: {abi}")
        verify_config((stage / "config/config.h").read_text())
        require(metadata["config_files"] == {name: sha256(stage / "config" / Path(name).name)
                for name in ("config.h", "config_components.h", "ffbuild/config.mak")},
                "Configured input provenance mismatch")
        require(metadata["patched_source_inputs"] == {
            **spec["instrumentation"]["patched_sources"],
            **{name: digest for name, digest in spec["instrumentation"]["files"].items()
               if name != "instrument.py"}}, "Patched source provenance mismatch")
        identity = json.loads((stage / "source-inputs.json").read_text())
        require(identity["source_input_key"] == json_sha256(identity["files"]),
                "Source inventory integrity mismatch")
        require(all(identity["files"][name] == digest for name, digest in metadata["helper_inputs"].items()),
                "Helper/source inventory mismatch")
        configure_inputs = {
            "spec": spec, "abi": abi, "host": metadata["host"], "toolchain": metadata["toolchain"],
            "configure_arguments": [flag.replace(metadata["work"].replace("\\", "/"), "<work>")
                                    for flag in metadata["configure_arguments"]],
        }
        require(metadata["configure_key"] == json_sha256(configure_inputs)
                and metadata["source_key"] == json_sha256({
                    "configure_inputs": configure_inputs, "helpers": metadata["helper_inputs"]}),
                "Source/config/tool/helper key integrity mismatch")
        verify_swr_contract(stage, spec)
        require(metadata["smoke"]["whole_archive"] is True and metadata["smoke"]["no_undefined"] is True
                and metadata["smoke"]["natural_exit_code"] == 0
                and metadata["smoke"]["defined_support_functions"] ==
                ["redrain_swr_enable", "redrain_swr_convert", "redrain_swr_build_identity"]
                and metadata["smoke"]["load_alignments"]
                and all(a >= 16384 for a in metadata["smoke"]["load_alignments"]),
                f"Missing smoke validation: {abi}")
        manifest["abis"][abi] = metadata
        for module in MODULES:
            base = f"prefab/modules/{module}/libs/android.{abi}"
            library = stage / "lib" / f"lib{module}.a"
            require(verify_archive(library, target["machine"]) == metadata["object_counts"][module],
                    "Object count mismatch")
            files[f"{base}/lib{module}.a"] = library.read_bytes()
            files[f"{base}/abi.json"] = json_bytes({
                "abi": abi, "api": spec["api"], "ndk": int(spec["ndk"].split(".")[0]),
                "stl": "none", "static": True,
            })
            headers = sorted((stage / "include" / f"lib{module}").glob("*.h"))
            require(headers, f"Missing installed headers: {abi}/{module}")
            if module == "avutil":
                require(any(p.name == "avconfig.h" for p in headers), "Missing avconfig.h")
            for path in headers:
                files[f"{base}/include/lib{module}/{path.name}"] = path.read_bytes()
        for path in sorted((stage / "config").iterdir()):
            files[f"META-INF/build/{abi}/{path.name}"] = path.read_bytes()
        files[f"META-INF/build/{abi}/source-inputs.json"] = (stage / "source-inputs.json").read_bytes()
        for path in sorted((stage / "licenses").iterdir()):
            name = f"META-INF/licenses/{path.name}"
            require(name not in files or files[name] == path.read_bytes(), "License mismatch")
            files[name] = path.read_bytes()
    manifest["files"] = {name: hashlib.sha256(content).hexdigest()
                         for name, content in files.items()}
    files["META-INF/provenance.json"] = json_bytes(manifest)
    return zip_bytes(files), manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    identity = parser.add_mutually_exclusive_group(required=True)
    identity.add_argument("--commit")
    identity.add_argument("--local-source", action="store_true")
    parser.add_argument("--qualified-candidate", action="store_true")
    args = parser.parse_args()
    current = source_identity()
    if args.commit:
        require(args.commit == current["base_commit"] and not current["dirty_scope"],
                "Official assembly requires the actual clean reviewed HEAD; use --local-source for dirty inputs")
    payload, manifest = assemble(args.staging, args.commit, args.qualified_candidate,
                                 current if args.local_source else None)
    args.out.mkdir(parents=True, exist_ok=True)
    spec = manifest["spec"]
    name = f"{spec['artifact']}-{spec['version']}.aar"
    require(not (args.out / name).exists() and not (args.out / "provenance.json").exists(),
            "Output already exists; refusing to overwrite package evidence")
    (args.out / name).write_bytes(payload)
    write_json(args.out / "provenance.json", manifest)


if __name__ == "__main__":
    main()
