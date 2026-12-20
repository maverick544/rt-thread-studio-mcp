"""Project-bound snapshots of editable source bytes. No IDE or board registrations are restored."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time

import project_source as source
import studio_core as core


_MAX_FILES = 512
_MAX_TOTAL = 8 * 1024 * 1024
_MAX_ARCHIVE = 12 * 1024 * 1024
_ID = re.compile(r"[0-9a-f]{64}")
_SKIP_DIRS = {"debug", "release", "build", "__pycache__"}


def _json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _directory(path):
    if (path.is_symlink() or path.is_junction() or
            (os.path.lexists(path) and not path.is_dir()) or path.resolve() != path):
        raise ValueError("Expected an ordinary local snapshot or source directory.")
    return path


def _folder(project):
    # Reuse the edit history root. Both project generators already refuse names with such history.
    path = core.HERE
    for part in ("state", "source-history", project, "snapshots"):
        path = _directory(path/part)
    return path


def _project(project):
    _directory(core.PROJECTS)
    info = core.project_info(project)
    base = _directory(Path(info["path"]))
    stat = base.stat()
    identity = dict(project=project, path=str(base), device=stat.st_dev, directory_id=stat.st_ino,
                    created_ns=stat.st_birthtime_ns)
    return base, identity


def _scope(base):
    generated = (base/"Kconfig").is_file() and (base/".config").is_file()
    return dict(areas=sorted(source.EDIT_AREAS), extensions=sorted(source.SOURCE_TYPES),
                rtconfig_h="generated_excluded" if generated else "editable",
                excluded_directories=sorted(_SKIP_DIRS),
                excludes=["IDE metadata", "board registration", "board/profile.json", "build outputs",
                          "RT-Thread kernel", "drivers", "packages", "non-source files"],
                extra_files="retained", missing_files="restore_in_existing_directories",
                max_file_bytes=source.MAX_BYTES, max_bytes=_MAX_TOTAL, max_files=_MAX_FILES,
                encoding="UTF-8", preserves_bom_and_line_endings=True)


def _enforce_limits(files, total):
    if len(files) > _MAX_FILES or total > _MAX_TOTAL:
        raise ValueError("Source snapshot exceeds 512 files or 8 MiB. No partial snapshot was saved.")


def _collect(base, scope):
    files = {}
    total = 0

    def read(relative):
        nonlocal total
        path = source.checked_path(base, relative, edit=True)
        files[relative] = source.get_text(path)[0]
        total += len(files[relative])
        _enforce_limits(files, total)

    def fail(exc):
        raise exc

    for area in scope["areas"]:
        folder = _directory(base/area)
        if not folder.exists():
            continue
        for current, dirs, names in os.walk(folder, followlinks=False, onerror=fail):
            here = Path(current)
            dirs[:] = sorted(d for d in dirs if source.SEGMENT.fullmatch(d) and d.casefold() not in _SKIP_DIRS)
            for directory in dirs:
                _directory(here/directory)
            for name in sorted(names):
                path = here/name
                if path.suffix.lower() in source.SOURCE_TYPES:
                    read(path.relative_to(base).as_posix())
    if scope["rtconfig_h"] == "editable" and os.path.lexists(base/"rtconfig.h"):
        read("rtconfig.h")
    return files


def _hashes(files):
    return {name:source.digest(raw) for name, raw in files.items()}


def _temporary(folder, data):
    with NamedTemporaryFile(dir=folder, prefix=".rtt-snapshot-", suffix=".tmp", delete=False) as f:
        path = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            path.unlink(missing_ok=True)
            raise
    return path


def _load(identity, snapshot_id):
    folder = _folder(identity["project"])
    path = folder/(snapshot_id + ".json")
    if (not _ID.fullmatch(snapshot_id) or path.is_symlink() or path.is_junction()
            or not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > _MAX_ARCHIVE
            or core.under(path, folder) != path):
        raise ValueError("No ordinary snapshot with this ID belongs to the selected project.")
    with path.open("rb") as file:
        encoded = file.read(_MAX_ARCHIVE+1)
    if len(encoded) > _MAX_ARCHIVE or source.digest(encoded) != snapshot_id:
        raise ValueError("Snapshot integrity check failed.")
    doc = json.loads(encoded)
    if (not isinstance(doc, dict) or doc.get("schema") != 1 or doc.get("identity") != identity
            or doc.get("purpose") not in ("create", "before_restore")
            or type(doc.get("created_ns")) is not int or not 0 < doc["created_ns"] < 2**63
            or not isinstance(doc.get("files"), dict) or _json(doc) != encoded):
        raise ValueError("Snapshot is invalid or belongs to another project.")
    files, seen, total = {}, set(), 0
    for name, value in doc["files"].items():
        parts = source.source_parts(name, edit=True)
        if (not isinstance(value, str) or len(value) > source.MAX_BYTES*2 or "\\" in name
                or name.casefold() in seen or any(part.casefold() in _SKIP_DIRS for part in parts[:-1])):
            raise ValueError("Ambiguous or invalid snapshot entry.")
        seen.add(name.casefold())
        raw = base64.b64decode(value, validate=True)
        if not raw or len(raw) > source.MAX_BYTES or b"\0" in raw:
            raise ValueError("Unexpected snapshot source size or content.")
        raw.decode("utf-8-sig")
        files[name] = raw
        total += len(raw)
        _enforce_limits(files, total)
    summary = dict(snapshot_id=snapshot_id, purpose=doc["purpose"], file_count=len(files),
                   bytes=total, created_at=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(doc["created_ns"]/1e9)))
    return summary, files


def _save(identity, files, purpose):
    # The ID covers the complete package, including project binding and file names.
    data = _json(dict(schema=1, identity=identity, purpose=purpose, created_ns=time.time_ns(),
                      files={name:base64.b64encode(raw).decode("ascii") for name, raw in files.items()}))
    snapshot_id = source.digest(data)
    folder = _folder(identity["project"])
    folder.mkdir(parents=True, exist_ok=True)
    temp = _temporary(folder, data)
    try:
        if _folder(identity["project"]) != folder or core.file_sha256(temp) != snapshot_id:
            raise RuntimeError("Snapshot changed before publication.")
        temp.rename(folder/(snapshot_id + ".json"))  # Windows refuses an existing destination.
    finally:
        temp.unlink(missing_ok=True)
    if _load(identity, snapshot_id)[1] != files:
        raise RuntimeError("Snapshot did not verify.")
    return snapshot_id


def _list(identity, offset, limit):
    folder = _folder(identity["project"])
    rows = []
    for entry in folder.glob("*.json"):
        if _ID.fullmatch(entry.stem):
            rows.append((entry.lstat().st_mtime_ns, entry.stem))
    page = []
    for _, snapshot_id in sorted(rows, reverse=True)[offset:offset+limit]:
        try:
            meta, _ = _load(identity, snapshot_id)
            page.append(dict(meta, verified=True))
        except (OSError, ValueError, OverflowError, RecursionError):
            page.append(dict(snapshot_id=snapshot_id, verified=False))
    return dict(snapshots=page, total=len(rows), more=offset+len(page)<len(rows))


def _review(current, saved, offset, limit):
    def normalized(raw):
        return raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")

    changed = sorted(name for name, data in saved.items() if current.get(name) != data)
    retained = sorted(set(current) - set(saved))
    items = []
    # Text excerpts are for review only. The plan always includes all bytes, including other pages.
    budget = 16000
    for name in (changed + retained)[offset:offset+limit]:
        old, new = current.get(name), saved.get(name)
        status = "retained" if new is None else ("missing" if old is None else "modified")
        row = dict(path=name, status=status, before=source.digest(old) if old is not None else None,
                   after=source.digest(new if new is not None else old))
        if new is not None:
            available = min(budget, 2400)
            if available and len(old or b"")+len(new) <= 48000:
                patch = source._diff(name, normalized(old or b""), normalized(new))
                row.update(diff=patch[:available], diff_truncated=len(patch)>available)
                budget -= len(row["diff"])
            else:
                row.update(diff="", diff_truncated=True)
        items.append(row)
    total = len(changed) + len(retained)
    return changed, dict(diff_direction="current_to_snapshot", changes=items,
                         change_count=len(changed), retained_count=len(retained),
                         retained_files=[r["path"] for r in items if r["status"] == "retained"],
                         total=total, more=offset+len(items)<total, unchanged=not changed)


def _expect(base, name, before):
    path = source.checked_path(base, name, edit=True)
    if before is None:
        if os.path.lexists(path):
            raise ValueError("A new file appeared during restoration: "+name)
    elif (not path.is_file() or path.stat().st_size != len(before)
          or core.file_sha256(path) != source.digest(before)):
        raise ValueError("Source changed during restoration: "+name)
    return path


def _replace(base, name, before, after):
    path = _expect(base, name, before)
    if after is None:
        # Rollback only, and only for a newly created file whose bytes we still recognize.
        path.unlink()
        return
    temp = _temporary(path.parent, after)
    try:
        if core.file_sha256(temp) != source.digest(after) or _expect(base, name, before) != path:
            raise ValueError("Restore staging changed.")
        if before is None:
            temp.rename(path)
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _verify_state(identity, scope, expected):
    base, fresh = _project(identity["project"])
    if (identity != fresh or _scope(base) != scope or _collect(base, scope) != expected):
        raise ValueError("Project changed. Preview this snapshot operation again.")


def _restore(identity, scope, current, saved, changed, snapshot_id, before_id):
    base = Path(identity["path"])
    done = []
    try:
        _verify_state(identity, scope, current)
        if _load(identity, snapshot_id)[1] != saved or _load(identity, before_id)[1] != current:
            raise ValueError("Restore inputs changed.")
        for name in changed:
            _replace(base, name, current.get(name), saved[name])
            done.append(name)
            _expect(base, name, saved[name])
        _verify_state(identity, scope, {**current, **saved})
    except BaseException as exc:
        conflicts = []
        for name in reversed(done):
            try:
                _replace(base, name, saved[name], current.get(name))
                _expect(base, name, current.get(name))
            except (ValueError, RuntimeError, OSError):
                conflicts.append(name)
        outcome = ("Rollback incomplete. Inspect "+", ".join(conflicts[:8]) if conflicts
                   else "Rolled back changes made by this operation.")
        raise RuntimeError(f"Restore failed. {outcome} before_snapshot_id={before_id}") from exc


def _board_status(project):
    registry = core.HERE/"state"/"board-projects"/(project+".json")
    if not os.path.lexists(registry):
        return "not_registered"
    import studio_board
    try:
        studio_board.identify(project)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        return "mismatch"
    return "matched"


def snapshot(project: str, action: str = "list", snapshot_id: str = "", apply: bool = False,
             expected_sha256: str = "", limit: int = 30, offset: int = 0):
    """Preview and commit under the same interprocess lock using an action-specific content plan."""
    if (type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0
            or type(apply) is not bool or not isinstance(expected_sha256, str)
            or not isinstance(project, str) or not core.SAFE_NAME.fullmatch(project)
            or action not in ("list", "create", "diff", "restore") or not isinstance(snapshot_id, str)):
        raise ValueError("Invalid snapshot arguments. Use limit=1..100 and offset>=0.")
    if action in ("list", "diff") and (apply or expected_sha256):
        raise ValueError("List and diff are read-only.")
    if not (_ID.fullmatch(snapshot_id) if action in ("diff", "restore") else snapshot_id == ""):
        raise ValueError("Use a complete snapshot_id for diff/restore only.")
    _directory(core.HERE/"state")
    with core.exclusive():
        base, identity = _project(project)
        scope = _scope(base)
        result = dict(ok=True, project=project, action=action, applied=False, scope=scope, limit=limit, offset=offset)
        if action == "list":
            return dict(result, **_list(identity, offset, limit))
        current = _collect(base, scope)
        hashes = _hashes(current)
        if action == "create":
            if not current:
                raise ValueError("No editable project sources to snapshot.")
            names = sorted(current)
            result.update(files=[dict(path=n, sha256=hashes[n], bytes=len(current[n]))
                                 for n in names[offset:offset+limit]], total=len(current),
                          file_count=len(current), bytes=sum(map(len, current.values())), more=offset+limit<len(current))
        else:
            summary, saved = _load(identity, snapshot_id)
            for name in saved:
                # The archive is data. Even a correctly hashed archive cannot expand the project's edit scope.
                source.checked_path(base, name, edit=True)
            changed, review = _review(current, saved, offset, limit)
            result.update(snapshot_id=snapshot_id, snapshot=summary, **review)
            if action == "diff":
                return result
        plan = source.digest(_json(dict(schema=1, action=action, identity=identity, scope=scope,
                                        snapshot_id=snapshot_id, current=hashes)))
        if (apply or expected_sha256) and expected_sha256 != plan:
            raise ValueError("Preview the exact action again and supply its plan_sha256 as expected_sha256.")
        result.update(plan_sha256=plan, can_apply=not result.get("unchanged", False))
        if not apply or not result["can_apply"]:
            return result

        _verify_state(identity, scope, current)
        if action == "create":
            return dict(result, applied=True, snapshot_id=_save(identity, current, "create"))
        before_id = _save(identity, current, "before_restore")
        _restore(identity, scope, current, saved, changed, snapshot_id, before_id)
        board = _board_status(project)
        note = ("板级关键文件与登记不符，实板操作仍禁用。请先检查原工程登记与板级文件。"
                if board == "mismatch" else "刷新编辑器并重新编译。实板操作仍须单独校验登记、固件与设备。")
        return dict(result, applied=True, before_snapshot_id=before_id, rebuild_required=True,
                    board_registration=board, hardware_authorized=False, next_step=note)
