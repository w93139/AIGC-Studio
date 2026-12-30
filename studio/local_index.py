"""Read two fixed, inert local indexes. Neither paths nor instructions come from entries."""
from __future__ import annotations

import json
import os
import stat
import unicodedata


def text(value, limit):
    return (isinstance(value, str) and len(value) <= limit and bool(value.strip())
            and all(unicodedata.category(c) not in {"Cc", "Cs", "Cf"} for c in value))


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


def parse(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


def _stamp(info):
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError()
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


def read(path, limit):
    """Read anew on every request, even if parsing the same bytes can be cached."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    directory = os.open(path.parent, flags | os.O_DIRECTORY)
    try:
        _stamp(os.fstat(directory))
        fd = os.open(path.name, flags, dir_fd=directory)
        try:
            info = os.fstat(fd)
            before = _stamp(info)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
                raise ValueError()
            with os.fdopen(fd, "rb", closefd=False) as stream:
                raw = stream.read(limit + 1)
            if (len(raw) != info.st_size or _stamp(os.fstat(fd)) != before
                    or _stamp(os.stat(path.name, dir_fd=directory, follow_symlinks=False)) != before):
                raise ValueError()
            return raw
        finally:
            os.close(fd)
    finally:
        os.close(directory)
