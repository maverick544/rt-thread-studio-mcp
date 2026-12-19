"""Compare-and-swap writes. Undo retains hashes and offsets, never a client's settings."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import tempfile

from formats import Problem, ensure
from profiles import ordinary


def digest(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


def encode(data):
    return (json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def read(path):
    ordinary(path)
    if not path.exists():
        return None
    ensure(path.is_file() and path.stat().st_size <= 12 * 1024 * 1024, f"文件类型或大小异常：{path}")
    return path.read_bytes()


def metadata(data, empty):
    if data is None:
        return empty
    try:
        value = json.loads(data)
        ensure(type(value) is type(empty), "安装记录类型不正确。")
        return value
    except (ValueError, RecursionError):
        raise Problem("无法读取安装记录，请检查安装目录。") from None


@dataclass(frozen=True)
class Change:
    path: Path
    before: bytes | None
    after: bytes | None

    def write(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            if self.after is not None:
                with tempfile.NamedTemporaryFile(delete=False, dir=self.path.parent,
                                                 prefix=".rtthread-", suffix=".tmp") as f:
                    tmp = Path(f.name)
                    f.write(self.after)
                    f.flush()
                    os.fsync(f.fileno())
            ensure(read(self.path) == self.before, f"操作期间文件已被另一程序修改：{self.path}")
            if self.after is None:
                self.path.unlink()
            elif self.before is None and os.name == "nt":
                # On Windows rename, unlike replace, refuses a new destination.
                tmp.rename(self.path)
            else:
                os.replace(tmp, self.path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)


def commit(changes):
    """If any write fails, restore this batch in reverse order without clobbering concurrent edits."""
    done = []
    try:
        for item in changes:
            if item.before != item.after:
                item.write()
                done.append(item)
                ensure(read(item.path) == item.after, f"无法确认写入结果：{item.path}")
    except BaseException as error:
        failed = []
        for item in reversed(done):
            try:
                Change(item.path, item.after, item.before).write()
            except (Problem, OSError):
                failed.append(str(item.path))
        if failed:
            raise Problem("部分文件正被使用或发生变动，请手动核查：" + "、".join(failed)) from error
        raise
    return len(done)


def receipt(change, host, key):
    """Config edits are pure insertions, so no profile content is needed to undo."""
    old, new = change.before, change.after
    row = {"host": host, "key": key, "path": str(change.path),
           "old": digest(old), "new": digest(new)}
    if old is not None:
        if key == "config":
            # A shared prefix may extend past the insertion if the strings overlap.
            n = next((i for i, (a, b) in enumerate(zip(old, new)) if a != b), len(old))
            size = len(new) - len(old)
            ensure(size > 0 and new[:n] + new[n + size:] == old, "无法生成无损撤销记录。")
            row.update(offset=n, length=size)
        else:
            # Only a previously managed, digest-checked public Skill may be updated.
            row["prior_skill"] = base64.b64encode(old).decode("ascii")
    return row


def undo_change(row, path):
    """path must be re-derived from current known destinations, never taken from a receipt."""
    ensure(path == Path(row["path"]), "客户端路径已改变。请使用与安装时相同的用户目录。")
    now = read(path)
    ensure(now is not None and digest(now) == row["new"], f"安装后文件已变动，保留原样：{path}")
    old = None
    if row["old"] is not None:
        if row["key"] == "config":
            offset, length = row["offset"], row["length"]
            ensure(isinstance(offset, int) and isinstance(length, int) and
                   0 <= offset < offset + length <= len(now), "撤销记录偏移不合法。")
            old = now[:offset] + now[offset + length:]
        else:
            old = base64.b64decode(row["prior_skill"], validate=True)
    ensure(digest(old) == row["old"], "无法无损还原原文件。")
    return Change(path, now, old)


@contextmanager
def exclusive(boot):
    import msvcrt
    lock = boot / "setup.lock"
    ordinary(lock)
    with lock.open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Problem("另一个安装任务正在运行，请稍后重试。") from None
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
