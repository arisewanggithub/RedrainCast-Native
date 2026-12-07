"""Exercise the real Google Prefab CLI and installed NDK CMake consumer for every ABI."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from common import ROOT, SPEC, ndk_revision, require, sha256, verify_load_alignment, verify_smoke, write_json
from common import verify_standard_entries

PREFAB_SHA256 = "e219c8cd6bfd9ff71503a57c6af34b9ba060f03525cc3e58330dee53245a5ed6"


def run(args, receipts):
    command = [str(arg) for arg in args]
    result = subprocess.run(command, capture_output=True, text=True)
    receipts.append({"command": command, "natural_exit_code": result.returncode})
    if result.stdout:
        print(result.stdout, end="", flush=True)
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr, flush=True)
    result.check_returncode()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--aar", required=True, type=Path)
    parser.add_argument("--ndk", required=True, type=Path)
    parser.add_argument("--prefab-cli", required=True, type=Path)
    parser.add_argument("--java", default="java")
    parser.add_argument("--cmake", default="cmake")
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    require(ndk_revision(args.ndk) == SPEC["ndk"], "Consumer NDK contract mismatch")
    require(sha256(args.prefab_cli) == PREFAB_SHA256, "Prefab CLI checksum mismatch")
    require(not args.work.exists() and not args.report.exists(), "Preserving existing consumer evidence")
    args.work.mkdir(parents=True)
    with zipfile.ZipFile(args.aar) as archive:
        verify_standard_entries(archive.namelist())
        provenance = json.loads(archive.read("META-INF/provenance.json"))
        require(provenance["spec"] == SPEC, "Consumer package contract mismatch")
        archive.extractall(args.work / "aar")
    results = {}
    host = "windows-x86_64" if os.name == "nt" else "linux-x86_64"
    suffix = ".exe" if os.name == "nt" else ""
    readelf = args.ndk / "toolchains" / "llvm" / "prebuilt" / host / "bin" / f"llvm-readelf{suffix}"
    cmake_options = []
    if os.name == "nt":
        cmake = Path(shutil.which(args.cmake) or args.cmake)
        ninja = cmake.with_name("ninja.exe")
        require(ninja.is_file(), "Use the installed SDK CMake with its sibling ninja.exe")
        cmake_options = ["-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={ninja}"]
    for abi, target in SPEC["abis"].items():
        generated = args.work / abi / "prefab"
        build = args.work / abi / "build"
        receipts = []
        try:
            run([args.java, "-jar", args.prefab_cli, "--build-system", "cmake",
                 "--platform", "android", "--abi", abi, "--os-version", str(SPEC["api"]),
                 "--ndk-version", SPEC["ndk"].split(".")[0], "--stl", "none",
                 "--output", generated, args.work / "aar/prefab"], receipts)
            run([args.cmake, "-S", ROOT / "tests/consumer", "-B", build, *cmake_options,
                 f"-DCMAKE_TOOLCHAIN_FILE={args.ndk / 'build/cmake/android.toolchain.cmake'}",
                 f"-DANDROID_ABI={abi}", f"-DANDROID_PLATFORM=android-{SPEC['api']}",
                 "-DANDROID_STL=none", f"-DCMAKE_FIND_ROOT_PATH={generated}"], receipts)
            run([args.cmake, "--build", build, "--parallel", "2"], receipts)
            output = build / "libtest.so"
            segments = run([readelf, "-lW", output], receipts).stdout
            symbols = run([readelf, "-sW", output], receipts).stdout
            dynamic = run([readelf, "-dW", output], receipts).stdout
            require("libavutil.so" not in dynamic and "libswresample.so" not in dynamic,
                    "Consumer unexpectedly links shared FFmpeg")
            exports = verify_smoke(output, target["machine"], symbols)
            results[abi] = {
                "prefab_cmake_link": "passed", "natural_exit_code": 0,
                "api": SPEC["api"], "ndk": SPEC["ndk"], "aar_sha256": sha256(args.aar),
                "output_sha256": sha256(output), "defined_swr_functions": exports,
                "load_alignments": verify_load_alignment(segments), "commands": receipts,
            }
        finally:
            write_json(args.work / abi / "command-receipts.json", receipts)
    write_json(args.report, results)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
