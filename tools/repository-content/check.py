#!/usr/bin/env python3
"""Check index or Git objects for excluded project identifiers."""
import io
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

TERM = bytes.fromhex("6d696e646c6f6f6d")
PATTERNS = [
    re.compile(encoded, re.IGNORECASE)
    for encoded in (TERM, b"\0".join(bytes([letter]) for letter in TERM))
]
ZERO = {"0" * 40, "0" * 64}


def has_match(data):
    return any(pattern.search(data) for pattern in PATTERNS)


def git(*args, **kwargs):
    return subprocess.check_output(["git", *args], **kwargs)


def inspect_container(stream, signature):
    stream.seek(0)
    if signature.startswith(b"%PDF-"):
        from pypdf import PdfReader

        document = PdfReader(stream)
        return has_match(str(document.metadata).encode()) or any(
            has_match((page.extract_text() or "").encode()) for page in document.pages
        )
    with zipfile.ZipFile(stream) as archive:
        for member in archive.infolist():
            if has_match(member.filename.encode()):
                return True
            if member.is_dir():
                continue
            with archive.open(member) as contents:
                trailing = b""
                while chunk := contents.read(1024 * 1024):
                    data = trailing + chunk
                    if has_match(data):
                        return True
                    trailing = data[-2 * len(TERM):]
    return False


def inspect_body(output, size, kind):
    overlap = b""
    matched = False
    with tempfile.SpooledTemporaryFile(max_size=4 * 1024 * 1024) as container:
        signature = b""
        while size:
            chunk = output.read(min(size, 1024 * 1024))
            if not chunk:
                raise RuntimeError("Unexpected end of Git object data")
            if not signature:
                signature = chunk[:8]
            data = overlap + chunk
            matched = matched or has_match(data)
            overlap = data[-2 * len(TERM):]
            size -= len(chunk)
            if kind == b"blob" and signature.startswith((b"%PDF-", b"PK\x03\x04")):
                container.write(chunk)
        if output.read(1) != b"\n":
            raise RuntimeError("Malformed Git object data")
        return matched or bool(container.tell() and inspect_container(container, signature))


def inspect_objects(objects):
    """Read raw Git object bytes. Tree data includes names and symlink blobs."""
    with subprocess.Popen(
        ["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as process:
        for object_id in dict.fromkeys(objects):
            process.stdin.write(object_id + b"\n")
            process.stdin.flush()
            header = process.stdout.readline().split()
            if len(header) != 3:
                raise RuntimeError(f"Git object is unavailable: {object_id.decode()}")
            kind = header[1]
            if inspect_body(process.stdout, int(header[2]), kind):
                print(f"Excluded content in {kind.decode()} {object_id.decode()}", file=sys.stderr)
                return False
        process.stdin.close()
        if process.wait():
            raise RuntimeError("Git object scan failed")
    return True


def check_index():
    objects = []
    for row in git("ls-files", "--stage", "-z").split(b"\0"):
        if not row:
            continue
        entry, name = row.split(b"\t", 1)
        if has_match(name):
            print("Excluded identifier in a staged path", file=sys.stderr)
            return False
        mode, object_id, merge_stage = entry.split()
        if merge_stage != b"0":
            raise RuntimeError("Resolve index conflicts before committing")
        if mode != b"160000":
            objects.append(object_id)
    return inspect_objects(objects)


def check_range(revisions):
    objects = git(
        "rev-list", "--objects", "--no-object-names", "--stdin",
        input=("".join(revision + "\n" for revision in revisions)).encode(),
    ).splitlines()
    return inspect_objects(objects)


def check_push(updates):
    for line in updates:
        _, local_oid, remote_ref, old_oid = line.split()
        if local_oid in ZERO:
            continue
        if has_match(os.fsencode(remote_ref)):
            print("Excluded identifier in a destination ref", file=sys.stderr)
            return False
        old_available = old_oid not in ZERO and subprocess.run(
            ["git", "cat-file", "-e", old_oid + "^{commit}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0
        revision = f"{old_oid}..{local_oid}" if old_available else local_oid
        if not check_range([revision]):
            return False
    return True


def main(args):
    if args == ["index"]:
        return check_index()
    if args == ["push"]:
        return check_push(sys.stdin)
    if len(args) == 2 and args[0] == "message":
        if has_match(Path(args[1]).read_bytes()):
            print("Excluded identifier in the commit message", file=sys.stderr)
            return False
        return True
    if len(args) == 3 and args[0] == "range":
        return check_range([f"{args[1]}..{args[2]}"])
    raise ValueError("Expected index, message PATH, push, or range BASE HEAD")


if __name__ == "__main__":
    try:
        sys.exit(0 if main(sys.argv[1:]) else 1)
    except (OSError, ValueError, RuntimeError, ImportError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        print(f"Repository content check failed: {error}", file=sys.stderr)
        sys.exit(2)
