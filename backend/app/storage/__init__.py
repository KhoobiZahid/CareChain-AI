"""Storage adapters. `LocalStorage` is implemented and tested.
`FirebaseStorage` is an interface stub so Cloud Storage for Firebase can be
plugged in later without touching routers (see docs/FIREBASE.md)."""
from __future__ import annotations

import os
import secrets
from abc import ABC, abstractmethod
from pathlib import Path

from ..config import get_settings


class StorageBackend(ABC):
    @abstractmethod
    def save(self, data: bytes, suffix: str = "") -> str: ...
    @abstractmethod
    def read(self, key: str) -> bytes: ...
    @abstractmethod
    def delete(self, key: str) -> None: ...
    @abstractmethod
    def save_named(self, key: str, data: bytes) -> str: ...


class LocalStorage(StorageBackend):
    def __init__(self, root: str, enc_key: str = ""):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.fernet = None
        if enc_key:
            from cryptography.fernet import Fernet
            self.fernet = Fernet(enc_key.encode())

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents and p != self.root:  # path traversal guard
            raise ValueError("invalid storage key")
        return p

    def save_named(self, key: str, data: bytes) -> str:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(self.fernet.encrypt(data) if self.fernet else data)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        return key

    def save(self, data: bytes, suffix: str = "") -> str:
        key = f"docs/{secrets.token_hex(16)}{suffix}"  # random name: no patient data in file names
        return self.save_named(key, data)

    def read(self, key: str) -> bytes:
        raw = self._path(key).read_bytes()
        return self.fernet.decrypt(raw) if self.fernet else raw

    def delete(self, key: str) -> None:
        p = self._path(key)
        if p.exists():
            p.unlink()


class FirebaseStorage(StorageBackend):  # pragma: no cover - adapter stub
    """Placeholder for Cloud Storage for Firebase (not implemented/tested)."""

    def __init__(self, *a, **k):
        raise NotImplementedError("Firebase storage adapter is not implemented yet; see docs/FIREBASE.md")

    def save(self, data, suffix=""): ...
    def read(self, key): ...
    def delete(self, key): ...
    def save_named(self, key, data): ...


_storage = None


def get_storage() -> StorageBackend:
    global _storage
    if _storage is None:
        s = get_settings()
        if s.storage_backend == "local":
            _storage = LocalStorage(s.storage_dir, s.storage_encryption_key)
        elif s.storage_backend == "firebase":
            _storage = FirebaseStorage()
        else:
            raise RuntimeError(f"unknown storage backend {s.storage_backend}")
    return _storage


def reset_storage():
    global _storage
    _storage = None
