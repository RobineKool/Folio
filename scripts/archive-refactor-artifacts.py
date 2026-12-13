"""Create and fully verify local ZIP archives before a separate cleanup step.

The private plan lists exact source files, sizes and modification times. This
program never removes sources, runs archived programs, or uploads anything.
"""

import argparse
import hashlib
import json
from pathlib import Path
import stat
import zipfile


MANIFEST = "_archive_manifest.json"


def inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def plain_path(path: Path) -> None:
    for part in (path, *path.parents):
        if part.exists() and (part.is_symlink() or part.is_junction()):
            raise ValueError(f"Linked path is not permitted: {part}")


def digest_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sources(plan: dict, group: dict) -> dict:
    root = Path(plan["repository_root"]).absolute()
    if root.resolve() != root:
        raise ValueError("Repository path is not canonical")
    allowed = [root / "tmp", root / "outputs"]
    protected = [Path(p).absolute() for p in plan["protected_paths"]]
    result = {}
    for unit in group["units"]:
        target = Path(unit["path"]).absolute()
        plain_path(target)
        if not any(target != p and inside(target, p) for p in allowed):
            raise ValueError("Source must be a child of tmp or outputs")
        if any(inside(target, p) or inside(p, target) for p in protected):
            raise ValueError("Source overlaps a protected path")
        for entry in unit["files"]:
            source = target / entry["relative"] if unit["kind"] == "directory" else target
            plain_path(source)
            if not inside(source, target):
                raise ValueError("Source file escapes its unit")
            name = source.relative_to(root).as_posix()
            if name in result or name == MANIFEST:
                raise ValueError("Duplicate archive entry")
            result[name] = (source, entry)
    return result


def verify(path: Path, expected: dict) -> dict:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or set(names) != {*expected, MANIFEST}:
            raise ValueError("Archive file list differs from plan")
        manifest = json.loads(archive.read(MANIFEST))
        if set(manifest["files"]) != set(expected):
            raise ValueError("Archive manifest differs from plan")
        for name, (_, entry) in expected.items():
            record = manifest["files"][name]
            if record["bytes"] != entry["bytes"] or record["mtime_ns"] != entry["mtime_ns"]:
                raise ValueError("Manifest metadata differs from plan")
            if archive.getinfo(name).file_size != entry["bytes"]:
                raise ValueError("Archive file size differs from plan")
            with archive.open(name) as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            if actual != record["sha256"]:
                raise ValueError("Archive content verification failed")
    return manifest


def create(path: Path, expected: dict, group: dict) -> None:
    partial = path.with_suffix(path.suffix + ".partial")
    if path.exists() or partial.exists():
        raise FileExistsError("Archive already exists; use --verify-only to verify it")
    records = {}
    with zipfile.ZipFile(partial, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6,
                         allowZip64=True, strict_timestamps=False) as archive:
        for name, (source, entry) in expected.items():
            before = source.stat()
            if before.st_size != entry["bytes"] or before.st_mtime_ns != entry["mtime_ns"]:
                raise ValueError("Source changed since inventory")
            checksum = hashlib.sha256()
            info = zipfile.ZipInfo.from_file(source, name, strict_timestamps=False)
            info.compress_type = zipfile.ZIP_DEFLATED
            with source.open("rb") as stream, archive.open(info, "w", force_zip64=True) as output:
                while chunk := stream.read(1024 * 1024):
                    checksum.update(chunk)
                    output.write(chunk)
            after = source.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("Source changed while archiving")
            records[name] = {**entry, "sha256": checksum.hexdigest(),
                             "mode": stat.S_IMODE(before.st_mode)}
        archive.writestr(MANIFEST, json.dumps({"schema": 1, "category": group["category"],
                          "directories": {u["prefix"]: u.get("directories", [])
                                          for u in group["units"]},
                          "files": records}, ensure_ascii=False, indent=2))
    verify(partial, expected)
    partial.rename(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    if plan["schema"] != 1:
        raise ValueError("Unsupported plan schema")
    repository = Path(plan["repository_root"]).absolute()
    destination = Path(plan["archive_root"]).absolute()
    plain_path(destination)
    if inside(destination, repository) or inside(repository, destination):
        raise ValueError("Archives must be outside the repository")
    destination.mkdir(parents=True, exist_ok=True)
    results = []
    for group in plan["archives"]:
        path = destination / group["archive"]
        if not inside(path, destination) or path.parent != destination:
            raise ValueError("Invalid archive filename")
        expected = sources(plan, group)
        if args.verify_only:
            verify(path, expected)
        else:
            create(path, expected, group)
        row = {"archive": path.name, "sha256": digest_file(path),
               "archive_bytes": path.stat().st_size, "source_files": len(expected),
               "source_bytes": sum(entry["bytes"] for _, entry in expected.values())}
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    result_path = destination / "verification.json"
    if not args.verify_only:
        result_path.write_text(json.dumps({"schema": 1, "archives": results}, indent=2), encoding="utf-8")
        (destination / "SHA256SUMS.txt").write_text(
            "".join(f"{r['sha256']}  {r['archive']}\n" for r in results), encoding="utf-8")
    print(json.dumps({"fully_verified": True, "archives": len(results),
                      "archive_bytes": sum(r["archive_bytes"] for r in results),
                      "source_bytes": sum(r["source_bytes"] for r in results)}), flush=True)


if __name__ == "__main__":
    main()
