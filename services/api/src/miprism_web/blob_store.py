"""Private filesystem storage for durable, content-addressed objects."""

import os
import re
import shutil
import stat
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from miprism_web.errors import Problem

HEX = re.compile(r"[a-f0-9]{64}")
VERSION = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")
SUFFIX = {"index": ".zip", "blob": ".jsonl.zst", "release": ".zip"}


def sync_directory(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise OSError("Expected a private storage directory.")
    return path


class BlobStore:
    def __init__(self, root: Path):
        self.root = root

    def initialize(self):
        directory(self.root)
        for name in ("incoming", *SUFFIX):
            directory(self.root / name)

    def temporary(self):
        return TemporaryDirectory(prefix="request-", dir=self.root / "incoming")

    def path(self, kind, key):
        token = key.removeprefix("sha256:")
        if not (VERSION if kind == "release" else HEX).fullmatch(token):
            raise ValueError("Invalid private storage key.")
        parent = self.root / kind if kind == "release" else self.root / kind / token[:2]
        return parent / (token + SUFFIX[kind])

    @contextmanager
    def open(self, kind, key):
        path = self.path(kind, key)
        base = self.root / kind
        try:
            fd = os.open(base, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                sub = fd if path.parent == base else os.open(
                    path.parent.name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd,
                )
                try:
                    handle = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=sub)
                finally:
                    if sub != fd:
                        os.close(sub)
            finally:
                os.close(fd)
        except OSError:
            raise Problem(503, "storage_integrity", "A stored publication file is unavailable.") from None
        with os.fdopen(handle, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise Problem(503, "storage_integrity", "A stored publication file is unavailable.")
            yield file

    def size(self, kind, key):
        with self.open(kind, key) as handle:
            return os.fstat(handle.fileno()).st_size

    def put(self, kind, key, source):
        target = self.path(kind, key)
        parent = directory(target.parent)
        with source.open("rb") as handle:
            os.fsync(handle.fileno())
        try:
            os.link(source, target, follow_symlinks=False)
            sync_directory(parent)
            if parent.parent != self.root:
                sync_directory(parent.parent)
        except FileExistsError:
            pass
        return self.size(kind, key)

    def free_bytes(self):
        return shutil.disk_usage(self.root).free
