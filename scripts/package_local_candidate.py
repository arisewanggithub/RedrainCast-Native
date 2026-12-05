"""Import only pinned Android x86_64 evidence, never release staging."""

import argparse
import csv
import hashlib
import json
import subprocess
from pathlib import Path

from common import MODULES, android_spec, require, sha256, verify_archive
from common import verify_config, verify_load_alignment, verify_patched_sources, verify_swr_library, write_json
from package import json_bytes, prefab_files, zip_bytes

QUALIFICATION_SHA256 = "a7217b74c72067e506819c4e00110d3ed904cce5056e46fe396c132588013cfc"
CONFIG_SHA256 = "73351c0b05f18151e2099087f7c548568417ddd8b4313b5c8209b2ca52ddb62a"
CONFIG_MAK_SHA256 = "f0070d00f026a6a98d18a66cc05ae300c947a7f293b51250bba859c7eff1eaea"


def checked_bytes(path, expected):
    content = Path(path).read_bytes()
    require(hashlib.sha256(content).hexdigest() == expected.lower(),
            f"Qualified input integrity mismatch: {path}")
    return content


def assemble(qualification):
    raw = checked_bytes(qualification, QUALIFICATION_SHA256)
    evidence = json.loads(raw.decode("utf-8-sig"))
    spec = android_spec(True)
    require(evidence["abi"] == spec["instrumentation"]["abi"]
            and evidence["embeddedHookSha256"] == spec["instrumentation"]["patch_sha256"]
            and evidence["upstreamArchiveSha256"].lower() == spec["source_sha256"],
            "Qualified source/patch contract mismatch")
    android = evidence["android"]
    require(android["target"] == "x86_64-linux-android30", "Unexpected local target")
    artifacts = android["artifacts"]
    libraries = {}
    artifact_hashes = {}
    for artifact in artifacts:
        path = Path(artifact["Path"])
        checked_bytes(path, artifact["Hash"])
        artifact_hashes[str(path)] = artifact["Hash"].lower()
        for module in MODULES:
            if path.name == f"lib{module}.a":
                require(module not in libraries, "Duplicate qualified archive")
                libraries[module] = path
    require(set(libraries) == set(MODULES), "Missing qualified archives")
    source = libraries["swresample"].parent.parent
    require(libraries["avutil"].parent.parent == source, "Mixed qualified sources")
    source_hashes = verify_patched_sources(source, spec)
    config = checked_bytes(source / "config.h", CONFIG_SHA256)
    config_mak = checked_bytes(source / "ffbuild/config.mak", CONFIG_MAK_SHA256)
    verify_config(config.decode("utf-8"))

    proofs = {Path(item["path"]).name: item for item in evidence["proofFiles"]}
    proof_name = "android-include-fix-config-before.csv"
    proof = proofs[proof_name]
    rows = list(csv.DictReader(checked_bytes(proof["path"], proof["sha256"])
                              .decode("utf-8-sig").splitlines()))
    toolchain = {}
    for row in rows:
        path = Path(row["Path"])
        checked_bytes(path, row["Hash"])
        if path.name in ("clang.exe", "source.properties"):
            toolchain[path.name] = {"path": str(path), "sha256": row["Hash"].lower()}
    require(set(toolchain) == {"clang.exe", "source.properties"}, "Missing compiler evidence")
    properties = Path(toolchain["source.properties"]["path"]).read_text()
    require("Pkg.Revision = 30.0.16248370" in properties, "Qualified NDK mismatch")
    readelf = Path(toolchain["clang.exe"]["path"]).with_name("llvm-readelf.exe")
    jni = next(Path(item["Path"]) for item in artifacts
               if Path(item["Path"]).name == "libscreencopy_resampler.so")
    segments = subprocess.run([str(readelf), "-lW", str(jni)], check=True,
                              capture_output=True, text=True).stdout
    alignments = verify_load_alignment(segments)
    dynamic = subprocess.run([str(readelf), "-dW", str(jni)], check=True,
                             capture_output=True, text=True).stdout
    require("libavutil.so" not in dynamic and "libswresample.so" not in dynamic,
            "Unexpected dynamic FFmpeg dependency")
    toolchain["llvm-readelf.exe"] = {"path": str(readelf), "sha256": sha256(readelf)}
    configuration = config_mak.decode("utf-8").splitlines()
    compiler = next(line.removeprefix("CC_IDENT=") for line in configuration
                    if line.startswith("CC_IDENT="))
    arguments = next(line.removeprefix("FFMPEG_CONFIGURATION=") for line in configuration
                     if line.startswith("FFMPEG_CONFIGURATION="))
    require("clang version 21.0.0" in compiler
            and "--target=x86_64-linux-android30" in arguments,
            "Qualified compiler/API contract mismatch")
    spec = {**spec, "version": "7.1.3-r4-candidate-local-x86_64",
            "ndk": "30.0.16248370", "abis": {"x86_64": spec["abis"]["x86_64"]},
            "validation_scope": "pinned-x86_64-archives-and-existing-jni-link-only"}
    files = prefab_files(spec)
    for name, digest in source_hashes.items():
        files[f"META-INF/source/libswresample/{name}"] = checked_bytes(
            source / "libswresample" / name, digest)
    headers = {}
    header_hashes = {}
    for item in android["publicHeaders"]:
        path = Path(item["Path"])
        require(path.suffix == ".h" and path.parent.name in ("libavutil", "libswresample"),
                "Unexpected qualified public header")
        relative = f"{path.parent.name}/{path.name}"
        require(relative not in headers, "Duplicate qualified public header")
        headers[relative] = path
        header_hashes[relative] = item["Hash"].lower()
        files[f"prefab/modules/{path.parent.name[3:]}/libs/android.x86_64/include/{relative}"] = (
            checked_bytes(path, item["Hash"]))
    require(len(headers) == 100 and "libavutil/avconfig.h" in headers
            and "libswresample/redrain_provenance.h" in headers,
            "Incomplete qualified public headers")
    verify_swr_library(libraries["swresample"], headers["libswresample/redrain_provenance.h"], spec)
    counts = {}
    for module, library in libraries.items():
        counts[module] = verify_archive(library, 62)
        base = f"prefab/modules/{module}/libs/android.x86_64"
        files[f"{base}/lib{module}.a"] = library.read_bytes()
        files[f"{base}/abi.json"] = json_bytes({
            "abi": "x86_64", "api": 30, "ndk": 30, "stl": "none", "static": True,
        })
    for name in ("config.h", "config_components.h", "ffbuild/config.mak"):
        files[f"META-INF/build/x86_64/{Path(name).name}"] = (source / name).read_bytes()
    for path in sorted(source.glob("COPYING*")):
        files[f"META-INF/licenses/{path.name}"] = path.read_bytes()
    for name in ("LICENSE.md", "CREDITS"):
        files[f"META-INF/licenses/{name}"] = (source / name).read_bytes()
    require("META-INF/licenses/COPYING.LGPLv2.1" in files, "Missing upstream license")
    for name in ("android-public-jni-commands.txt", "android-public-jni-resume.log"):
        proof = proofs[name]
        files[f"META-INF/evidence/{name}"] = checked_bytes(proof["path"], proof["sha256"])
    manifest = {
        "spec": spec, "qualification_manifest_sha256": QUALIFICATION_SHA256,
        "artifact_inputs": artifact_hashes, "public_header_inputs": header_hashes,
        "patched_source_inputs": source_hashes,
        "compiler": compiler, "toolchain": toolchain, "configure_arguments_recorded": arguments,
        "object_counts": counts, "existing_jni_link": android["jniCompileAndLink"],
        "existing_jni_load_alignment": android["loadAlignment"],
        "rechecked_jni_load_alignments": alignments,
        "producer_whole_archive_smoke": "NOT RUN",
        "prefab_consumer_link": "NOT RUN", "device_runtime": "NOT RUN",
        "full_external_project": android["fullExternalProjectRerun"],
        "files": {name: hashlib.sha256(content).hexdigest() for name, content in files.items()},
    }
    files["META-INF/provenance.json"] = json_bytes(manifest)
    return zip_bytes(files), manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qualification", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    payload, manifest = assemble(args.qualification)
    digest = hashlib.sha256(payload).hexdigest()
    name = f"ffmpeg-pcm-android-{manifest['spec']['version']}-{digest}.aar"
    require(not args.out.exists(), "Local candidate output must be new; preserving existing evidence")
    args.out.mkdir(parents=True)
    (args.out / name).write_bytes(payload)
    write_json(args.out / "provenance.json", manifest)
    print(json.dumps({"path": str(args.out / name), "sha256": digest,
                      "abi": "x86_64", "api": 30, "ndk": "30.0.16248370",
                      "publication": "local-only"}))


if __name__ == "__main__":
    main()
