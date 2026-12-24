import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID


@dataclass(frozen=True)
class StoredFile:
    object_key: str
    sha256: str
    size_bytes: int


class StorageService:
    """Local archive. Publish completed files without overwriting existing bytes."""

    def __init__(self, root: Path):
        self.root = root.resolve()

    @staticmethod
    def generate_storage_key(order_id: UUID) -> str:
        return f"sebi/orders/{order_id}/main.pdf"

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root) or Path(key).is_absolute():
            raise ValueError("Invalid storage key")
        return path

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def save(self, key: str, content: bytes) -> StoredFile:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(content).hexdigest()
        with TemporaryDirectory(dir=path.parent) as folder:
            staged = Path(folder) / "upload"
            with staged.open("wb") as out:
                out.write(content)
                out.flush()
                os.fsync(out.fileno())
            try:
                path.hardlink_to(staged)
            except FileExistsError:
                # A previous process may have exited between publication and DB commit.
                with path.open("rb") as stored:
                    if hashlib.file_digest(stored, "sha256").hexdigest() != digest:
                        raise FileExistsError("The stored file has a different checksum") from None
        return StoredFile(key, digest, len(content))
