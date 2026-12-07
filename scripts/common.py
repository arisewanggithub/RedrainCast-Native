"""Shared immutable package contract and binary validation."""

import hashlib
import json
import re
import struct
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / "package.json").read_text())
MODULES = ("avutil", "swresample")
REPOSITORY = "https://github.com/arisewanggithub/RedrainCast-Native"
SWR_FUNCTIONS = ("swr_convert", "swr_get_delay", "swr_set_compensation")
UPSTREAM_SWR_SOURCES = {
    "resample.c": "58a342e68ad69945ff8d496b4d11a7471063d198ea287f09bb03fb0f368c61ec",
    "resample.h": "0000d8e4eb1fc63e389f5351d2c33c723f2427e8aeb5d9485704be7ce0c8e375",
    "resample_template.c": "f11125dc316119cc5a7ab9654c07cc816885f92f848378e3e3401a1332ec9d42",
    "swresample.c": "160d55af438c5232de2912eb43f0cb643898ddd93ae63ccfda49ddf2b2613aec",
    "swresample_internal.h": "c4d7842c85a997ece1d5f804a5c5fa5bb5b15ba2e6c12d3e32d57bb6601f0b09",
}


def aar_filename():
    return f"{SPEC['artifact']}-{SPEC['version']}.aar"


def verify_upstream_sources(source):
    for name, digest in UPSTREAM_SWR_SOURCES.items():
        require(sha256(source / "libswresample" / name) == digest,
                f"Unmodified upstream source mismatch: {name}")
    return dict(UPSTREAM_SWR_SOURCES)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def json_sha256(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def ndk_revision(ndk):
    revisions = [line.split("=", 1)[1].strip()
                 for line in (Path(ndk) / "source.properties").read_text().splitlines()
                 if line.startswith("Pkg.Revision =")]
    require(len(revisions) == 1, "Missing or ambiguous NDK revision")
    return revisions[0]


def source_identity(root=ROOT):
    def git(*args):
        return subprocess.run(["git", *args], cwd=root, check=True,
                              capture_output=True).stdout.decode("utf-8")

    names = sorted(set(git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
                       .rstrip("\0").split("\0")))
    dirty = [{"status": line[:2], "path": line[3:]}
             for line in git("status", "--porcelain=v1", "-uall").splitlines()]
    deleted = {entry["path"] for entry in dirty if "D" in entry["status"]}
    files = {}
    for name in names:
        path = root / name
        if not path.is_file():
            require(name in deleted, f"Missing or non-file source input without Git deletion: {name}")
            continue
        files[name] = sha256(path)
    return {
        "repository": REPOSITORY, "base_commit": git("rev-parse", "HEAD").strip(),
        "dirty_scope": dirty, "base_commit_contains_dirty_changes": not dirty,
        "files": files, "source_input_key": json_sha256(files),
    }


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def archive_objects(path):
    data = Path(path).read_bytes()
    require(data.startswith(b"!<arch>\n"), f"Not a regular static archive: {path.name}")
    offset, count = 8, 0
    while offset < len(data):
        header = data[offset:offset + 60]
        require(len(header) == 60 and header[58:60] == b"`\n", "Invalid ar header")
        size = int(header[48:58].decode("ascii").strip())
        name = header[:16].decode("ascii").strip()
        body = data[offset + 60:offset + 60 + size]
        require(len(body) == size, "Truncated ar member")
        if name not in ("/", "//", "/SYM64/"):
            require(body.startswith(b"\x7fELF") and len(body) >= 20, "Non-ELF archive object")
            require(body[5] == 1, "Expected little-endian ELF")
            require(struct.unpack_from("<H", body, 16)[0] == 1, "Expected relocatable ELF")
            count += 1
            yield body
        offset += 60 + size + size % 2
    require(offset == len(data) and count > 0, "Empty or malformed static archive")


def verify_archive(path, machine):
    """Verify every ELF object, not just the first member of an ar archive."""
    count = 0
    for body in archive_objects(path):
        require(struct.unpack_from("<H", body, 18)[0] == machine, "Wrong ELF machine")
        require(body[4] == (1 if machine == 40 else 2), "Wrong ELF class")
        count += 1
    return count


def defined_functions(body):
    """Read ELF symbol tables; undefined references and strings are not exports."""
    require(body[4] in (1, 2), "Unsupported ELF class")
    is64 = body[4] == 2
    require(len(body) >= (64 if is64 else 52), "Truncated ELF header")
    offset = struct.unpack_from("<Q" if is64 else "<I", body, 40 if is64 else 32)[0]
    width, count = struct.unpack_from("<HH", body, 58 if is64 else 46)
    section_format = "<IIQQQQIIQQ" if is64 else "<IIIIIIIIII"
    require(width == struct.calcsize(section_format) and count > 0
            and offset + width * count <= len(body), "Invalid ELF section table")
    sections = [struct.unpack_from(section_format, body, offset + i * width)
                for i in range(count)]
    functions = set()
    for section in sections:
        if section[1] != 2:
            continue
        start, size, link, entry_size = section[4], section[5], section[6], section[9]
        symbol_format = "<IBBHQQ" if is64 else "<IIIBBH"
        require(entry_size == struct.calcsize(symbol_format) and size % entry_size == 0
                and start + size <= len(body) and link < count, "Invalid ELF symbol table")
        strings = sections[link]
        require(strings[1] == 3 and strings[4] + strings[5] <= len(body),
                "Invalid ELF string table")
        names = body[strings[4]:strings[4] + strings[5]]
        for position in range(start, start + size, entry_size):
            symbol = struct.unpack_from(symbol_format, body, position)
            name = symbol[0]
            info, visibility, index = symbol[1:4] if is64 else symbol[3:6]
            require(name < len(names) and names.find(b"\0", name) >= 0, "Invalid ELF symbol name")
            if info == 0x12 and (visibility & 3) in (0, 3) and 0 < index < count:
                functions.add(names[name:names.index(b"\0", name)].decode("ascii"))
    return functions


def verify_standard_entries(names):
    for name in names:
        path = Path(name)
        require(not path.name.startswith(("redrain_provenance", "redrain_build_identity"))
                and path.name != "redrain-swr.json" and "ffmpeg-provenance" not in path.parts,
                f"Custom SWR extension entry: {name}")


def verify_swr_contract(stage):
    verify_standard_entries(p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file())
    functions = set()
    for body in archive_objects(stage / "lib/libswresample.a"):
        functions.update(defined_functions(body))
    require(set(SWR_FUNCTIONS) <= functions, "Missing defined standard SWR exports")
    require(not any(name.startswith("redrain_swr_") for name in functions),
            "Custom SWR extension exports")


def verify_smoke(path, machine, symbols):
    data = Path(path).read_bytes()
    require(data[:6] == b"\x7fELF" + bytes([1 if machine == 40 else 2, 1]),
            "Wrong smoke ELF class/endianness")
    require(len(data) >= 20 and struct.unpack_from("<HH", data, 16) == (3, machine),
            "Wrong smoke ELF type/machine")
    functions = set()
    for line in symbols.splitlines():
        fields = line.split()
        if len(fields) == 8 and fields[3:6] == ["FUNC", "GLOBAL", "DEFAULT"] and fields[6].isdigit():
            functions.add(fields[7])
    require(set(SWR_FUNCTIONS) <= functions, "Missing defined standard smoke SWR exports")
    require(not any(name.startswith("redrain_swr_") for name in functions),
            "Custom smoke SWR extension exports")
    return list(SWR_FUNCTIONS)


def verify_load_alignment(output):
    loads = [line.split() for line in output.splitlines() if line.strip().startswith("LOAD ")]
    require(loads, "No ELF LOAD segments found")
    alignments = [int(fields[-1], 16) for fields in loads]
    require(all(value >= 16384 for value in alignments), "ELF LOAD alignment is below 16 KiB")
    return alignments


def verify_config(text):
    expected = {
        "CONFIG_GPL": 0, "CONFIG_NONFREE": 0, "CONFIG_VERSION3": 0,
        "CONFIG_AVCODEC": 0, "CONFIG_AVFORMAT": 0, "CONFIG_AVDEVICE": 0,
        "CONFIG_AVFILTER": 0, "CONFIG_SWSCALE": 0, "CONFIG_POSTPROC": 0,
        "CONFIG_NETWORK": 0, "CONFIG_SHARED": 0, "CONFIG_STATIC": 1,
        "CONFIG_AVUTIL": 1, "CONFIG_SWRESAMPLE": 1,
        "CONFIG_FFMPEG": 0, "CONFIG_FFPLAY": 0, "CONFIG_FFPROBE": 0,
    }
    for key, value in expected.items():
        require(re.search(rf"^#define {key} {value}$", text, re.MULTILINE),
                f"Unexpected configuration: {key}")
    require('#define FFMPEG_LICENSE "LGPL version 2.1 or later"' in text,
            "Unexpected FFmpeg license")
    # --disable-asm clears architecture implementations, not compiler capability probes.
    architectures = re.findall(r"^#define (ARCH_\w+) (\d+)$", text, re.MULTILINE)
    require(architectures, "Missing architecture configuration")
    for key, value in architectures:
        require(value == "0", f"Assembly architecture enabled: {key}")
    require(not re.search(r"^#define HAVE_X86ASM 1$", text, re.MULTILINE),
            "Standalone x86 assembly enabled")
