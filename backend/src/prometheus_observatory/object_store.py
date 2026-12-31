from __future__ import annotations

import hashlib
import os
import re
import tarfile
import tempfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import BinaryIO


@dataclass(frozen=True)
class StoredObject:
    sha256: str
    size_bytes: int
    path: Path


class ContentAddressedStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def put_stream(self, stream: BinaryIO) -> StoredObject:
        digest = hashlib.sha256()
        size = 0
        with tempfile.NamedTemporaryFile(
            dir=self.root, prefix=".incoming-", delete=False
        ) as output:
            temporary = Path(output.name)
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        sha256 = digest.hexdigest()
        destination = self.root / sha256[:2] / sha256[2:4] / sha256
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            temporary.unlink()
        else:
            os.replace(temporary, destination)
        return StoredObject(sha256=sha256, size_bytes=size, path=destination)

    def put_bytes(self, payload: bytes) -> StoredObject:
        return self.put_stream(BytesIO(payload))

    def put_directory(self, directory: Path) -> StoredObject:
        if not directory.is_dir():
            raise ValueError("directory artifact source must be a directory")
        with tempfile.NamedTemporaryFile(
            dir=self.root, prefix=".directory-", suffix=".tar", delete=False
        ) as temporary_handle:
            temporary = Path(temporary_handle.name)
        try:
            with tarfile.open(temporary, mode="w") as archive:
                for source in sorted(path for path in directory.rglob("*") if path.is_file()):
                    if source.is_symlink():
                        continue
                    relative = source.relative_to(directory)

                    def deterministic(info: tarfile.TarInfo) -> tarfile.TarInfo:
                        info.uid = 0
                        info.gid = 0
                        info.uname = ""
                        info.gname = ""
                        info.mtime = 0
                        return info

                    archive.add(
                        source,
                        arcname=str(relative),
                        recursive=False,
                        filter=deterministic,
                    )
            with temporary.open("rb") as stream:
                return self.put_stream(stream)
        finally:
            if temporary.exists():
                temporary.unlink()

    def path_for_hash(self, sha256: str) -> Path:
        if re.fullmatch(r"[0-9a-f]{64}", sha256) is None:
            raise ValueError("object hash must be a lowercase SHA-256 digest")
        return self.root / sha256[:2] / sha256[2:4] / sha256

    def open(self, sha256: str) -> BinaryIO:
        path = self.path_for_hash(sha256)
        if not path.is_file():
            raise FileNotFoundError(f"content-addressed object not found: {sha256}")
        return path.open("rb")

    def verify(self, sha256: str, *, size_bytes: int | None = None) -> StoredObject:
        digest = hashlib.sha256()
        size = 0
        path = self.path_for_hash(sha256)
        with self.open(sha256) as source:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
        if digest.hexdigest() != sha256:
            raise ValueError(f"content-addressed object checksum mismatch: {sha256}")
        if size_bytes is not None and size != size_bytes:
            raise ValueError(
                f"content-addressed object size mismatch: {size} != {size_bytes}"
            )
        return StoredObject(sha256=sha256, size_bytes=size, path=path)
