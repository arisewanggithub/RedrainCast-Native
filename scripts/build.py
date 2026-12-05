"""Keyed Android static-library builds using installed Linux or Windows NDK tools."""

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

from common import MODULES, ROOT, SPEC, android_spec, json_sha256, ndk_revision, require, sha256
from common import source_identity, verify_archive, verify_config, verify_load_alignment
from common import verify_patch_inputs, verify_patched_sources, verify_smoke, verify_swr_contract, write_json

WORK = Path("/tmp/redrain-ffmpeg")


def build_plan(abi, ndk, work, spec=SPEC, windows=None, bash=None):
    windows = os.name == "nt" if windows is None else windows
    host = "windows-x86_64" if windows else "linux-x86_64"
    suffix = ".exe" if windows else ""
    ndk, work = Path(ndk).resolve(), Path(work).resolve()
    properties = ndk / "source.properties"
    require(ndk_revision(ndk) == spec["ndk"], "Wrong NDK revision")
    target = spec["abis"][abi]
    tools = ndk / "toolchains" / "llvm" / "prebuilt" / host / "bin"
    bash = Path(bash or (r"C:\Program Files\Git\bin\bash.exe" if windows else shutil.which("bash") or ""))
    make = ndk / "prebuilt/windows-x86_64/bin/make.exe" if windows else Path(shutil.which("make") or "")
    compiler = tools / f"clang{suffix}"
    tool_paths = {
        "clang": compiler, "ar": tools / f"llvm-ar{suffix}",
        "ranlib": tools / f"llvm-ranlib{suffix}", "strip": tools / f"llvm-strip{suffix}",
        "nm": tools / f"llvm-nm{suffix}", "readelf": tools / f"llvm-readelf{suffix}",
        "bash": bash, "make": make, "ndk_properties": properties,
    }
    if windows:
        tool_paths["cxx"] = tools / "clang++.exe"
        git_root = bash.parent.parent.parent if bash.parent.parent.name == "usr" else bash.parent.parent
        tool_paths["sh"] = git_root / "usr/bin/sh.exe"
        tool_paths["bash_runtime"] = git_root / "usr/bin/bash.exe"
        cc = [str(compiler), f"--target={target['triple']}{spec['api']}"]
    else:
        tool_paths["target_cc"] = tools / f"{target['triple']}{spec['api']}-clang"
        cc = [str(tool_paths["target_cc"])]
    for name, path in tool_paths.items():
        require(path.is_file(), f"Missing installed tool: {name}: {path}")
    toolchain = {name: {"path": str(path), "sha256": sha256(path)}
                 for name, path in tool_paths.items()}
    prefix = work / "install"
    cc_config = shlex.join([compiler.as_posix(), cc[1]]) if windows else Path(cc[0]).as_posix()
    flags = [
        *spec["configure_flags"], f"--arch={target['arch']}", f"--cc={cc_config}",
        f"--ar={tool_paths['ar'].as_posix()}", f"--ranlib={tool_paths['ranlib'].as_posix()}",
        f"--strip={tool_paths['strip'].as_posix()}", f"--nm={tool_paths['nm'].as_posix()}",
        f"--prefix={prefix.as_posix()}", f"--extra-cflags={spec['extra_cflags']}",
    ]
    if windows:
        flags += [f"--cxx={shlex.join([tool_paths['cxx'].as_posix(), cc[1]])}",
                  f"--host-cc={cc_config}"]
    normalized = [flag.replace(work.as_posix(), "<work>") for flag in flags]
    configure_inputs = {"spec": spec, "abi": abi, "host": host, "toolchain": toolchain,
                        "configure_arguments": normalized}
    configure_key = json_sha256(configure_inputs)
    helpers = {name: sha256(ROOT / name) for name in
               ("scripts/build.py", "scripts/build.sh", "scripts/common.py", "tests/smoke.c")}
    return {
        **configure_inputs, "configure_arguments": flags, "configure_key": configure_key,
        "helpers": helpers, "source_key": json_sha256({"configure_inputs": configure_inputs, "helpers": helpers}),
        "work": str(work), "cc": cc, "prefix": str(prefix),
    }


def build_environment(plan):
    tools = Path(plan["toolchain"]["clang"]["path"]).parent
    bash_bin = Path(plan["toolchain"]["bash"]["path"]).parent
    paths = [str(tools), str(bash_bin)]
    work = Path(plan["work"])
    env = {
        "PATH": os.pathsep.join(paths + (["/usr/bin", "/bin"] if os.name != "nt" else
                                      [str(Path(plan["toolchain"]["sh"]["path"]).parent)])),
        "HOME": str(work / "home"), "TMPDIR": str(work / "tmp"),
        "TMP": str(work / "tmp"), "TEMP": str(work / "tmp"), "LC_ALL": "C",
        "SOURCE_DATE_EPOCH": str(plan["spec"]["source_date_epoch"]),
    }
    if os.name == "nt":
        env["HOME"] = (work / "home").as_posix()
        env["TMPDIR"] = (work / "tmp").as_posix()
        system = os.environ.get("SYSTEMROOT", r"C:\Windows")
        env["SYSTEMROOT"] = system
        env["COMSPEC"] = os.environ.get("COMSPEC", str(Path(system) / "System32/cmd.exe"))
        env["PATH"] += os.pathsep + str(Path(system) / "System32")
    return env


def verify_plan_inputs(plan):
    require(all(sha256(ROOT / name) == digest for name, digest in plan["helpers"].items()),
            "Reviewed helper inputs changed")
    require(all(sha256(Path(tool["path"])) == tool["sha256"] for tool in plan["toolchain"].values()),
            "Reviewed toolchain inputs changed")


def run(args, work, env, cwd=None):
    args = [str(arg) for arg in args]
    logs = work / "commands"
    logs.mkdir(exist_ok=True)
    number = max((int(path.name.split(".")[0]) for path in logs.iterdir()), default=0) + 1
    stem = logs / f"{number:03d}"
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True)
    stem.with_suffix(".stdout.txt").write_text(result.stdout, encoding="utf-8")
    stem.with_suffix(".stderr.txt").write_text(result.stderr, encoding="utf-8")
    receipt = {"command": args, "natural_exit_code": result.returncode,
               "stdout_sha256": sha256(stem.with_suffix(".stdout.txt")),
               "stderr_sha256": sha256(stem.with_suffix(".stderr.txt"))}
    write_json(stem.with_suffix(".json"), receipt)
    if result.stdout:
        print(result.stdout, end="", flush=True)
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr, flush=True)
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, args, result.stdout, result.stderr)
    return result, receipt


def config_hashes(build):
    return {name: sha256(build / name) for name in
            ("config.h", "config_components.h", "ffbuild/config.mak")}


def pin_generated_build_identity(source, spec):
    path = source / "libswresample/redrain_build_identity.h"
    expected = (f'#define REDRAIN_SWR_PATCH_SHA256 "{spec["instrumentation"]["patch_sha256"]}"'
                "\r\n").encode("ascii")
    require(hashlib.sha256(expected).hexdigest() ==
            spec["instrumentation"]["patched_sources"]["redrain_build_identity.h"],
            "Generated build identity pin mismatch")
    actual = path.read_bytes()
    require(actual in (expected, expected.replace(b"\r\n", b"\n")),
            "Unexpected generated build identity body")
    if actual != expected:
        path.write_bytes(expected)


def verify_resume(build, receipt, plan):
    require(receipt["configure_key"] == plan["configure_key"], "Configured input key mismatch")
    require(receipt["natural_exit_code"] == 0, "No successful configure receipt")
    require(receipt["config_files"] == config_hashes(build), "Configured files changed")
    verify_config((build / "config.h").read_text())


def configure(source, build, plan, work, env):
    _, receipt = run([plan["toolchain"]["bash"]["path"], source / "configure",
                      *plan["configure_arguments"]], work, env, build)
    verify_config((build / "config.h").read_text())
    write_json(work / "configure-receipt.json", {
        **receipt, "configure_key": plan["configure_key"], "config_files": config_hashes(build),
    })


def verify_installed_headers(prefix, source, build):
    headers = [p for module in MODULES for p in (prefix / "include" / f"lib{module}").glob("*.h")]
    require(len(headers) == 100, "Incomplete or extra installed public headers")
    for header in headers:
        relative = Path(header.parent.name) / header.name
        original = (build if relative in (Path("libavutil/avconfig.h"),
                                         Path("libavutil/ffversion.h")) else source) / relative
        require(original.is_file() and sha256(header) == sha256(original),
                f"Installed public header differs from actual source/generated input: {relative}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("abi", choices=SPEC["abis"])
    parser.add_argument("--ndk", type=Path)
    parser.add_argument("--work", type=Path)
    parser.add_argument("--source-archive", type=Path)
    parser.add_argument("--bash", type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--expect-key")
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--qualified-candidate", action="store_true")
    args = parser.parse_args()
    require(args.jobs > 0, "Jobs must be positive")
    spec = android_spec(args.qualified_candidate)
    work = (args.work or (Path("/tmp/redrain-ffmpeg-swr-candidate")
                         if args.qualified_candidate else WORK)).resolve()
    require(os.name != "nt" or (args.work and args.ndk and args.source_archive),
            "Windows builds require explicit private --work, installed --ndk and cached --source-archive")
    verify_patch_inputs(spec)
    if args.source_archive:
        require(sha256(args.source_archive) == spec["source_sha256"], "Cached source SHA256 mismatch")
    plan = build_plan(args.abi, args.ndk or work / "ndk", work, spec, bash=args.bash)
    if args.expect_key:
        require(args.expect_key == plan["source_key"], "Reviewed source key mismatch")
    if args.plan_only:
        print(json.dumps(plan, indent=2, sort_keys=True))
        return
    require(os.name != "nt" or args.expect_key, "Local Windows builds require a reviewed --expect-key")
    verify_plan_inputs(plan)
    require(not work.exists() or args.resume, "Private workspace exists; use reviewed --resume, never overwrite")
    work.mkdir(parents=True, exist_ok=True)
    for name in ("home", "tmp"):
        (work / name).mkdir(exist_ok=True)
    env = build_environment(plan)
    source = work / f"ffmpeg-{spec['source_version']}"
    build = source if plan["host"] == "windows-x86_64" else work / "build"
    configured = work / "configure-receipt.json"
    stage = work / "stage" / args.abi
    identity = source_identity()
    if args.resume:
        require(source.is_dir() and (work / "build-plan.json").is_file(), "Missing original source/plan evidence")
        original_plan = json.loads((work / "build-plan.json").read_text())
        require(original_plan["spec"] == plan["spec"] and original_plan["toolchain"] == plan["toolchain"],
                "Resume cannot change source/toolchain contract")
        require(sha256(work / f"ffmpeg-{spec['source_version']}.tar.xz") == spec["source_sha256"],
                "Retained source archive changed")
        verify_patched_sources(source, spec)
        if configured.is_file():
            verify_resume(build, json.loads(configured.read_text()), plan)
        else:
            receipts = [json.loads(p.read_text()) for p in (work / "commands").glob("*.json")]
            require(any(str(source / "configure") in r["command"] and r["natural_exit_code"] != 0
                        for r in receipts), "No actual failed configure evidence to resume")
            configure(source, build, plan, work, env)
        if (stage / "manifest.json").is_file():
            metadata = json.loads((stage / "manifest.json").read_text())
            require(metadata["source_key"] == plan["source_key"], "Completed stage key mismatch")
            actual = {p.relative_to(stage).as_posix(): sha256(p) for p in stage.rglob("*")
                      if p.is_file() and p.name != "manifest.json"}
            require(actual == metadata["files"], "Completed stage integrity mismatch")
            verify_swr_contract(stage, spec)
            print(json.dumps({"abi": args.abi, "source_key": plan["source_key"], "reused_complete_stage": True}))
            return
    else:
        write_json(work / "source-inputs.json", identity)
        write_json(work / "build-plan.json", plan)
        tarball = work / f"ffmpeg-{spec['source_version']}.tar.xz"
        if args.source_archive:
            shutil.copyfile(args.source_archive, tarball)
        else:
            urllib.request.urlretrieve(spec["source_url"], tarball)
        require(sha256(tarball) == spec["source_sha256"], "FFmpeg source SHA256 mismatch")
        with tarfile.open(tarball) as archive:
            archive.extractall(work, filter="data")
        run([sys.executable, ROOT / "third_party/ffmpeg-provenance/instrument.py", source], work, env)
        pin_generated_build_identity(source, spec)
        verify_patched_sources(source, spec)
        if build != source:
            build.mkdir()
        configure(source, build, plan, work, env)
    require(not stage.exists(), "Incomplete stage exists; preserve and inspect it before resuming")
    make = plan["toolchain"]["make"]["path"]
    run([make, f"-j{args.jobs}", "libavutil/libavutil.a", "libswresample/libswresample.a"], work, env, build)
    run([make, "install-libavutil-headers", "install-libswresample-headers",
         "install-libavutil-static", "install-libswresample-static"], work, env, build)
    prefix = Path(plan["prefix"])
    shutil.copyfile(source / "libswresample/redrain_provenance.h",
                    prefix / "include/libswresample/redrain_provenance.h")
    counts = {module: verify_archive(prefix / "lib" / f"lib{module}.a",
                                     spec["abis"][args.abi]["machine"]) for module in MODULES}
    require((prefix / "include/libavutil/avconfig.h").is_file(), "Missing installed avconfig.h")
    verify_installed_headers(prefix, source, build)
    verify_swr_contract(prefix, spec)
    smoke = work / "test.so"
    result, smoke_receipt = run([
        *plan["cc"], "-shared", "-fPIC", "-DREDRAIN_SWR_CANDIDATE=1",
        "-I", prefix / "include", ROOT / "tests/smoke.c", "-Wl,--whole-archive",
        prefix / "lib/libswresample.a", prefix / "lib/libavutil.a",
        "-Wl,--no-whole-archive", "-lm", "-Wl,--no-undefined",
        "-Wl,-z,max-page-size=16384", "-Wl,-z,common-page-size=16384", "-o", smoke,
    ], work, env)
    readelf = plan["toolchain"]["readelf"]["path"]
    segments, _ = run([readelf, "-lW", smoke], work, env)
    alignments = verify_load_alignment(segments.stdout)
    symbols, _ = run([readelf, "-sW", smoke], work, env)
    exports = verify_smoke(smoke, spec["abis"][args.abi]["machine"], symbols.stdout)
    dynamic, _ = run([readelf, "-dW", smoke], work, env)
    require("libavutil.so" not in dynamic.stdout and "libswresample.so" not in dynamic.stdout,
            "Unexpected dynamic FFmpeg dependency")
    compiler, _ = run([plan["toolchain"]["clang"]["path"], "--version"], work, env)
    verify_plan_inputs(plan)
    shutil.copytree(prefix, stage)
    config_dir = stage / "config"
    config_dir.mkdir()
    for name in ("config.h", "config_components.h", "ffbuild/config.mak"):
        shutil.copyfile(build / name, config_dir / Path(name).name)
    write_json(stage / "source-inputs.json", identity)
    licenses = stage / "licenses"
    licenses.mkdir()
    for path in sorted(source.glob("COPYING*")):
        shutil.copyfile(path, licenses / path.name)
    for name in ("LICENSE.md", "CREDITS"):
        shutil.copyfile(source / name, licenses / name)
    smoke_record = {**smoke_receipt, "whole_archive": True, "no_undefined": True,
                    "load_alignments": alignments, "defined_support_functions": exports, "sha256": sha256(smoke)}
    write_json(config_dir / "producer-smoke.json", smoke_record)
    metadata = {
        "abi": args.abi, "api": spec["api"], "ndk": spec["ndk"], "stl": "none", "static": True,
        "spec": spec, "source_key": plan["source_key"], "configure_key": plan["configure_key"],
        "host": plan["host"], "work": plan["work"],
        "helper_inputs": plan["helpers"], "toolchain": plan["toolchain"],
        "configure_arguments": plan["configure_arguments"], "config_files": config_hashes(build),
        "patched_source_inputs": verify_patched_sources(source, spec),
        "elf_machine": spec["abis"][args.abi]["machine"], "compiler": compiler.stdout.splitlines()[0],
        "smoke": smoke_record, "object_counts": counts,
        "files": {p.relative_to(stage).as_posix(): sha256(p) for p in sorted(stage.rglob("*")) if p.is_file()},
    }
    write_json(stage / "manifest.json", metadata)
    print(json.dumps({"abi": args.abi, "source_key": plan["source_key"],
                      "smoke": "passed", "object_counts": counts, "stage": str(stage)}))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
