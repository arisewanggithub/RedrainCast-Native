"""Create corresponding-source materials, deterministic compliance and actual checksums."""

import argparse
import gzip
import hashlib
import io
import json
import shutil
import tarfile
import zipfile
from pathlib import Path

from common import ROOT, SPEC, SWR_FUNCTIONS, aar_filename, require, sha256, source_identity
from common import verify_standard_entries


def tar_bytes(contents):
    compressed = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=compressed,
                       mtime=SPEC["source_date_epoch"]) as gz:
        with tarfile.open(fileobj=gz, mode="w") as archive:
            for name, data in sorted(contents.items()):
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                entry.mode = 0o755 if name.endswith(".sh") else 0o644
                entry.mtime = SPEC["source_date_epoch"]
                archive.addfile(entry, io.BytesIO(data))
    return compressed.getvalue()


def assemble(dist, identity, root=ROOT):
    source = dist / f"ffmpeg-{SPEC['source_version']}.tar.xz"
    require(sha256(source) == SPEC["source_sha256"], "Release source checksum mismatch")
    aar_path = dist / aar_filename()
    aar_hash = sha256(aar_path)
    results = json.loads((dist / "consumer-validation.json").read_text())
    require(set(results) == set(SPEC["abis"]), "Missing consumer validations")
    require(all(r["prefab_cmake_link"] == "passed" and r["natural_exit_code"] == 0
                and r["api"] == SPEC["api"] and r["ndk"] == SPEC["ndk"]
                and r["aar_sha256"] == aar_hash
                and r["defined_swr_functions"] == list(SWR_FUNCTIONS)
                and r["load_alignments"] and all(a >= 16384 for a in r["load_alignments"])
                for r in results.values()), "Consumer validation failed or belongs to different package")
    contents = {
        "NOTICE": (root / "NOTICE").read_bytes(),
        "provenance.json": (dist / "provenance.json").read_bytes(),
        "consumer-validation.json": (dist / "consumer-validation.json").read_bytes(),
    }
    with zipfile.ZipFile(aar_path) as aar:
        verify_standard_entries(aar.namelist())
        provenance = json.loads(aar.read("META-INF/provenance.json"))
        require(provenance == json.loads(contents["provenance.json"]), "AAR/sidecar provenance mismatch")
        require(set(aar.namelist()) == set(provenance["files"]) | {"META-INF/provenance.json"}
                and len(aar.namelist()) == len(set(aar.namelist())), "AAR inventory mismatch")
        for name, digest in provenance["files"].items():
            data = aar.read(name)
            require(hashlib.sha256(data).hexdigest() == digest, "AAR integrity mismatch")
            if name.startswith(("META-INF/licenses/", "META-INF/build/")):
                contents[name] = data
    if "local_source" in provenance:
        require(provenance["local_source"] == identity, "Local assembly source inventory changed")
    else:
        require(provenance["build_commit"] == identity["base_commit"] and not identity["dirty_scope"],
                "Official source materials require the genuine clean assembly commit")
    materials = {}
    for name, expected in identity["files"].items():
        path = Path(name)
        require(not path.is_absolute() and ".." not in path.parts, "Unsafe source material path")
        data = (root / path).read_bytes()
        require(hashlib.sha256(data).hexdigest() == expected, "Producer source input changed")
        materials[name] = data
    return tar_bytes(contents), tar_bytes(materials)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--source-archive", type=Path)
    args = parser.parse_args()
    dist = args.dist
    source = dist / f"ffmpeg-{SPEC['source_version']}.tar.xz"
    if args.source_archive:
        require(not source.exists(), "Preserving existing corresponding source")
        require(sha256(args.source_archive) == SPEC["source_sha256"], "Cached source checksum mismatch")
        shutil.copyfile(args.source_archive, source)
    compliance_path = dist / f"{SPEC['tag']}-compliance.tar.gz"
    materials_path = dist / f"{SPEC['tag']}-build-materials.tar.gz"
    require(not compliance_path.exists() and not materials_path.exists()
            and not (dist / "SHA256SUMS").exists(), "Preserving existing release-input evidence")
    compliance, materials = assemble(dist, source_identity())
    compliance_path.write_bytes(compliance)
    materials_path.write_bytes(materials)
    assets = sorted(p for p in dist.iterdir() if p.is_file() and p.name != "SHA256SUMS")
    (dist / "SHA256SUMS").write_text(
        "".join(f"{sha256(p)}  {p.name}\n" for p in assets), encoding="utf-8")


if __name__ == "__main__":
    main()
