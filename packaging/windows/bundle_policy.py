"""Fail-closed policy for the reviewed internal 158-file runtime configuration."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import zipfile


EXCLUDED = (
    "_internal/VCRUNTIME140.dll",
    "_internal/VCRUNTIME140_1.dll",
    "_internal/PySide6/MSVCP140.dll",
    "_internal/PySide6/MSVCP140_1.dll",
    "_internal/PySide6/MSVCP140_2.dll",
    "_internal/PySide6/VCRUNTIME140.dll",
    "_internal/PySide6/VCRUNTIME140_1.dll",
    "_internal/shiboken6/MSVCP140.dll",
    "_internal/shiboken6/VCRUNTIME140.dll",
    "_internal/shiboken6/VCRUNTIME140_1.dll",
    "_internal/PySide6/opengl32sw.dll",
    "_internal/PySide6/plugins/imageformats/qpdf.dll",
    "_internal/PySide6/Qt6Pdf.dll",
)
PACKAGING_INPUTS = (
    "packaging/windows/build_poc.py",
    "packaging/windows/bundle_policy.py",
    "packaging/windows/payload-reference.json",
    "packaging/windows/music-renamer.spec",
    "packaging/windows/entry.py",
    "packaging/windows/runtime_diagnostics.py",
    "packaging/windows/requirements-build.txt",
    "packaging/windows/README.md",
    "packaging/windows/smoke_poc.py",
    "scripts/build-windows.ps1",
    "tests/test_windows_packaging.py",
)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def normalized(path):
    value = str(path).replace("\\", "/")
    parts = value.split("/")
    if any(p in {"", ".", ".."} or ":" in p for p in parts):
        raise RuntimeError(f"Unsafe bundle path: {value}")
    return PurePosixPath(value).as_posix()


def filter_binaries(binaries):
    """Validate the complete removal set before returning any filtered TOC."""
    expected = {p.casefold(): p for p in EXCLUDED}
    names = {PurePosixPath(p).name.casefold() for p in EXCLUDED}
    removed, kept, seen = [], [], set()
    for dest, source, kind in binaries:
        path = "_internal/" + normalized(dest)
        key = path.casefold()
        if PurePosixPath(path).name.casefold() in names:
            if key not in expected or key in seen or path != expected[key]:
                raise RuntimeError(f"Unexpected exclusion path/copy: {path}")
            seen.add(key)
            removed.append(dict(path=path, source=str(source), sha256=sha(source),
                                bytes=Path(source).stat().st_size, kind=kind))
        else:
            kept.append((dest, source, kind))
    if seen != set(expected):
        raise RuntimeError(f"Missing expected exclusions: {sorted(set(expected) - seen)}")
    return kept, removed


def manifest(root):
    root = Path(root)
    rows, seen = [], set()
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
            raise RuntimeError(f"Reparse point in bundle: {path}")
        if not path.is_file():
            continue
        relative = normalized(path.relative_to(root))
        if relative.casefold() in seen:
            raise RuntimeError(f"Duplicate Windows path: {relative}")
        seen.add(relative.casefold())
        rows.append(dict(path=relative, bytes=path.stat().st_size, sha256=sha(path)))
    return rows


def check_layout(rows, reference):
    paths = [normalized(r["path"]) for r in rows]
    expected = [normalized(r["path"]) for r in reference]
    if len(set(paths)) != len(paths) or len(set(expected)) != len(expected):
        raise RuntimeError("Duplicate manifest paths")
    if len(expected) != 158 or len(paths) != 158 or set(paths) != set(expected):
        raise RuntimeError(f"Unexpected payload layout: added={sorted(set(paths)-set(expected))}; "
                           f"missing={sorted(set(expected)-set(paths))}; count={len(paths)}")
    forbidden = {PurePosixPath(p).name.casefold() for p in EXCLUDED}
    if any(PurePosixPath(p).name.casefold() in forbidden for p in paths):
        raise RuntimeError("Excluded basename reappeared in payload")


def pe_image_digest(path):
    """Compare all PE bytes except checksum and an end-of-file certificate table.

    This is a content comparison, NOT Authenticode validation or code equivalence.
    No section/header/debug/timestamp/overlay changes are normalized away.
    """
    import pefile
    data = bytearray(Path(path).read_bytes())
    pe = pefile.PE(data=data, fast_load=True)
    security = pe.OPTIONAL_HEADER.DATA_DIRECTORY[4]
    if security.Size:
        section_end = max(s.PointerToRawData + s.SizeOfRawData for s in pe.sections)
        if security.VirtualAddress < section_end or security.VirtualAddress + security.Size != len(data):
            raise RuntimeError("Cannot normalize non-terminal/overlapping PE certificate")
        del data[security.VirtualAddress:]
    offset = pe.OPTIONAL_HEADER.get_field_absolute_offset("CheckSum")
    data[offset:offset + 4] = b"\0" * 4
    offset = security.get_file_offset()
    data[offset:offset + 8] = b"\0" * 8
    pe.close()
    return hashlib.sha256(data).hexdigest()


def compare_payload(root, rows, reference):
    check_layout(rows, reference)
    previous = {r["path"]: r for r in reference}
    differences = []
    for row in rows:
        path, before = row["path"], previous[row["path"]]
        if row["sha256"] == before["sha256"]:
            continue
        record = dict(path=path, reference_sha256=before["sha256"],
                      actual_sha256=row["sha256"], status="REVIEW_REQUIRED")
        if path == "MusicRenamer.exe":
            record.update(status="EXPECTED_BUILD_OUTPUT", reason="New source wheel/PYZ/bootloader assembly; smoke still required")
        elif path.startswith("_internal/music_renamer_core-0.5.0.dist-info/"):
            record.update(status="EXPECTED_BUILD_METADATA", reason="New non-editable wheel metadata; archive and wheel hashes recorded")
        elif "pe_image_sha256" in before and pe_image_digest(Path(root) / path) == before["pe_image_sha256"]:
            record.update(status="PE_CERTIFICATE_OR_CHECKSUM_ONLY", reason="All other PE bytes match; no historical DLL restoration")
        elif "zip_members" in before:
            with zipfile.ZipFile(Path(root) / path) as archive:
                names = archive.namelist()
                members = {n: hashlib.sha256(archive.read(n)).hexdigest() for n in names}
            if len(names) == len(members) and members == before["zip_members"]:
                record.update(status="ZIP_CONTAINER_ONLY", reason="Every member name and uncompressed content hash matches")
        differences.append(record)
    return differences


def fresh_output(path, repo, build_prefix):
    path, repo, build_prefix = Path(path), Path(repo).resolve(), Path(build_prefix).resolve()
    if not path.is_absolute():
        raise RuntimeError("Output root must be absolute")
    for node in (path, *path.parents):
        if node.exists() and (node.is_symlink() or getattr(node.lstat(), "st_file_attributes", 0) & 0x400):
            raise RuntimeError(f"Refusing reparse point: {node}")
    path = path.resolve()
    if (path == repo or repo in path.parents or path == build_prefix or build_prefix in path.parents
            or path in repo.parents or path in build_prefix.parents):
        raise RuntimeError("Output overlaps repository or build environment")
    if path.exists():
        raise RuntimeError("Output root must not already exist")
    return path


def check_changes(tracked, untracked, staged):
    if staged:
        raise RuntimeError("Staging must be empty")
    unexpected = (set(tracked) | set(untracked)) - set(PACKAGING_INPUTS)
    if unexpected:
        raise RuntimeError(f"Changes outside Packaging R1 scope: {sorted(unexpected)}")
