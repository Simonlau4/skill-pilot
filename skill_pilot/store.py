from .platform_support import copytree
from .platform_support import plain_path, readlink, rmtree, is_junction
"""Backed-up local migration and guarded, reversible writes."""
from .platform_support import fcntl, user_home, user_id, check_directory_links
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from . import profiles
from .scan import SKIP_CONTENT, cached_file_digest, content_digest, entry_lstat, scan_root
from .sync import reconcile, visibility

PROJECT = Path(__file__).resolve().parents[1]


def target_home():
    return Path(os.environ.get("SKILL_PILOT_HOME", Path.home())).resolve()


def write_allowed(home):
    """允许真实主目录和系统临时目录；显式只读时一律拒绝写入。"""
    home = Path(home).resolve()
    return os.environ.get("SKILL_PILOT_READ_ONLY") != "1" and (
        home == user_home() or
        home.is_relative_to(Path(tempfile.gettempdir()).resolve()))


def guard(path, home):
    home = plain_path(Path(home).resolve())
    path = Path(str(path).removeprefix('\\\\?\\')).absolute()
    if not write_allowed(home):
        raise ValueError("当前处于只读模式或目录不受管理，文件没有改动。")
    # 先换成真实路径再比较。macOS 临时目录的 /var 指向 /private/var，
    # 未展开时会和已经展开的主目录对不上，被误判成只读或越界。
    # Windows 上，另一个程序恰好在解析途中建好上级目录时，结果会多带 \\\\?\\ 前缀，比较前先去掉。
    if not plain_path(path.resolve()).is_relative_to(home):
        raise ValueError("这个位置指向主目录之外，已停止操作，文件没有改动。")
    return path


def check_links(path, home):
    """Check even broken links, and do not walk through directory links."""
    if path.is_symlink() or is_junction(path):
        if not path.resolve().is_relative_to(home):
            raise ValueError("目录中的链接指向主目录之外，已停止操作。")
    elif path.is_dir():
        for child in path.iterdir():
            check_links(child, home)


def physical_state(path, include_times=False):
    """Fingerprint bytes, modes and link text without following links."""
    rows = []

    def visit(path_str, relative, info=None):
        if info is None:
            info = os.lstat(path_str)
        st_mode = info.st_mode
        mode = stat.S_IMODE(st_mode)
        if include_times:
            rows.append((relative, "modified", info.st_mtime_ns))
        if stat.S_ISLNK(st_mode) or (os.name == 'nt' and is_junction(Path(path_str))):
            rows.append((relative, "link", mode, readlink(Path(path_str))))
        elif stat.S_ISDIR(st_mode):
            rows.append((relative, "dir", mode))
            with os.scandir(path_str) as it:
                children = sorted(it, key=lambda e: os.path.normcase(e.name))
            for child in children:
                visit(child.path, relative + "/" + child.name, entry_lstat(child))
        else:
            rows.append((relative, "file", mode, cached_file_digest(path_str, info, 'sha256').hex()))

    root_str = os.fspath(path)
    try:
        root_info = os.lstat(root_str)
    except (FileNotFoundError, NotADirectoryError):
        root_info = None
    if root_info is not None:
        visit(root_str, "", root_info)
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def git_object(kind, payload):
    return hashlib.sha1(kind.encode() + b" " + str(len(payload)).encode() + b"\0" + payload).digest()


def git_tree(path):
    """Compute git objects in memory; never create a repository in a source."""
    entries = []
    with os.scandir(os.fspath(path)) as it:
        for child in it:
            if child.name in SKIP_CONTENT:
                continue
            st = entry_lstat(child)
            st_mode = st.st_mode
            if stat.S_ISLNK(st_mode):
                mode, digest, suffix = "120000", git_object("blob", os.fsencode(readlink(Path(child.path)))), ""
            elif stat.S_ISDIR(st_mode):
                mode, digest, suffix = "40000", bytes.fromhex(git_tree(child.path)), "/"
            else:
                mode = "100755" if st_mode & 0o111 else "100644"
                digest, suffix = cached_file_digest(child.path, st, 'git_blob'), ""
            entries.append((os.fsencode(child.name + suffix), mode.encode() + b" " + os.fsencode(child.name) + b"\0" + digest))
    return git_object("tree", b"".join(value for _, value in sorted(entries))).hex()


def attribution():
    result = {}
    for line in (PROJECT / "docs/source-attribution.md").read_text().splitlines():
        cells = [c.strip() for c in line.split("|")[1:-1]]
        if len(cells) == 5 and cells[3] in {"高", "中", "低"}:
            name = re.search(r"`([^`]+)`", cells[0])[1]
            result[name] = {"source": cells[1], "source_path": cells[2].strip("`"),
                            "confidence": cells[3], "evidence": cells[4]}
    return result


def paired_lark(home):
    evidence = json.loads((PROJECT / "docs/lark-paired-snapshot.json").read_text())
    package = home / ".local/lib/node_modules/@larksuite/cli/package.json"
    fixture = home / ".skill-pilot-fixture.json"
    version = (json.loads(package.read_text()).get("version") if package.is_file() else
               json.loads(fixture.read_text()).get("lark_cli_version") if fixture.is_file() else None)
    lock = home / ".agents/.skill-lock.json"
    if not lock.is_file():
        return {}
    rows = [[lock.name, stat.S_IMODE(lock.stat().st_mode), "file", hashlib.sha256(lock.read_bytes()).hexdigest()]]
    fingerprint = hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()
    return evidence["skills"] if version == evidence["cli_version"] and fingerprint == evidence["lock_fingerprint"] else {}


def preview(home=None, agent_ids=None):
    home = target_home() if home is None else Path(home).resolve()
    if (home / '.skill-pilot/registry.json').is_file():
        from .agents import preview_join
        return preview_join(agent_ids or [], home)
    catalog = profiles.all_profiles(home)
    selected = (sorted(p['id'] for p in catalog if p in profiles.PROFILES or profiles.evidence(p, home))
                if agent_ids is None else sorted(set(agent_ids)))
    known = {p["id"] for p in catalog}
    if not selected or not set(selected) <= known:
        raise ValueError("请至少选择一个有接入档案的 Agent。")
    profiles.require_shared(selected, catalog, home=home)
    before = visibility(home)
    lock_path = home / ".agents/.skill-lock.json"
    lock = json.loads(lock_path.read_text()).get("skills", {}) if lock_path.exists() else {}
    origins = attribution()
    lark = paired_lark(home)
    grouped, entries, skipped, state = defaultdict(list), defaultdict(list), [], {}
    roots = sorted({r for p in catalog if p["id"] in selected for r in p["skill_roots"]})
    for relative in roots:
        root = home / relative
        state[relative] = physical_state(root, include_times=True)
        inventory = scan_root(root, profiles.root_nested(relative, catalog), excluded=profiles.exclusions(root, home))
        if inventory["errors"]:
            raise ValueError("有技能目录没能完整读取，暂时不能整理。")
        for skill in inventory["skills"]:
            if not skill["valid"]:
                skipped.append({"path": skill["path"], "reason": skill.get("warning") or "技能不可用，保留原样"})
                continue
            name = skill["name"]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
                raise ValueError("有技能名称不能安全用作文件夹名称，请先核对。")
            grouped[name].append(skill)
            entries[name].append(Path(skill["path"]).relative_to(home).as_posix())
    from .extra_sources import paths as extra_source_paths
    for relative in extra_source_paths(home):
        folder = home / relative
        if not folder.is_dir():
            continue
        state[relative] = physical_state(folder)
        for skill in scan_root(folder)["skills"]:
            if skill["valid"] and skill["name"] in grouped:
                grouped[skill["name"]].append(skill)
    state['configs'] = {r: physical_state(home / r) for r in profiles.config_paths(home, selected)}
    state["lock"] = physical_state(lock_path)
    # Include data already managed by this tool and the source evidence itself.
    for relative in (".skill-pilot/store", ".skill-pilot/bases", ".skill-pilot/registry.json", ".skill-pilot/agents.json"):
        state[relative] = physical_state(home / relative)
    state["attribution"] = physical_state(PROJECT / "docs/source-attribution.md")
    state["lark_evidence"] = physical_state(PROJECT / "docs/lark-paired-snapshot.json")
    state["lark_package"] = physical_state(home / ".local/lib/node_modules/@larksuite/cli/package.json")
    state["fixture"] = physical_state(home / ".skill-pilot-fixture.json")
    skills = []
    for name, copies in sorted(grouped.items()):
        variants = defaultdict(list)
        for copy in copies:
            variants[copy["digest"]].append(copy)
            source = Path(copy["resolved_path"])
            state[str(source)] = {"physical": physical_state(source, include_times=True),
                                  "modified": max((p.lstat().st_mtime_ns for p in source.rglob("*")
                                                   if p.is_file() and not any(x in SKIP_CONTENT for x in p.relative_to(source).parts)), default=source.stat().st_mtime_ns)}
        record = lock.get(name)
        source = ({"source": record["sourceUrl"], "source_path": record.get("skillPath", "."),
                   "confidence": "高", "evidence": "现有安装来源记录", "record": record} if record
                  else origins.get(name, {"source": "来源不明", "source_path": "", "confidence": "低", "evidence": "没有来源记录"}))
        options = []
        for digest, items in sorted(variants.items()):
            matched = False
            reason = ""
            if record and record.get("skillFolderHash"):
                matched = any(git_tree(Path(c["resolved_path"])) == record["skillFolderHash"] for c in items)
                reason = "内容与安装来源记录一致" if matched else ""
            if record and record.get("sourceType") == "well-known" and name in lark:
                matched = digest == lark[name]["digest"] and items[0].get("version") == lark[name]["version"]
                reason = "与已核实配套的飞书工具版本一致，内容也与当时记录一致" if matched else reason
            # 工作台源码只是候选副本，可能比已安装副本旧（2026-09-16 曾直接改安装副本），按最近修改比较。
            newest = max(state[c["resolved_path"]]["modified"] for c in items)
            options.append({"id": digest, "paths": sorted(c["path"] for c in items),
                            "path": sorted(c["path"] for c in items)[0], "version": items[0].get("version"),
                            "source_match": matched, "match_reason": reason, "modified": newest})
        chosen = max(options, key=lambda o: (o["source_match"], o["modified"], o["id"]))
        reason = chosen["match_reason"] or ("内容相同，直接合并" if len(options) == 1 else "未能离线证明与来源记录一致，默认选最近修改的那份")
        skills.append({"name": name, "options": options, "default": chosen["id"], "reason": reason,
                       "source": source, "source_needs_confirmation": source["confidence"] != "高",
                       "entries": sorted(set(entries[name])),
                       "assigned_agents": [a for a in selected if name in before[a]["available"]],
                       "name_mismatch": any(c["name_mismatch"] for c in copies)})
    for p in catalog:
        for relative, _ in p["readonly_roots"]:
            if (home / relative).exists():
                skipped.append({"path": str(home / relative), "reason": "内置、插件或桌面同步目录，只查看"})
        if p["id"] not in selected:
            skipped.extend({"path": str(home / r), "reason": "未选中的 Agent，保留原样"} for r in p["skill_roots"])
    for relative in profiles.readonly_roots(home) | {r for r, _ in profiles.CATALOG['classified_roots']}:
        if (home / relative).exists() and str(home / relative) not in {s['path'] for s in skipped}:
            skipped.append({"path": str(home / relative), "reason": "未接入或只读的目录，保留原样"})
    payload = {"home": str(home), "agents": selected, "state": state, "skills": skills}
    plan_id = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    after = {a: {"available": v["available"], "automatic": v["automatic"]} for a, v in before.items()}
    return {"plan_id": plan_id, "home": str(home), "agents": selected, "skills": skills,
            "conflicts": [s for s in skills if len(s["options"]) > 1], "before": before, "after": after,
            "roots": roots, "skipped": skipped, "read_only": True,
            "write_allowed": write_allowed(home), 'agent_catalog': catalog,
            'must_select_together': profiles.enrollment_groups(catalog, home=home, selected=selected)}


def remove(path, checked):
    checked(path)
    if is_junction(path):
        path.rmdir()  # Remove the entry only, never traverse its target.
    elif path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        for base, dirs, files in os.walk(path, followlinks=False):
            for name in dirs + files:
                checked(Path(base) / name)
        rmtree(path)


def write_json(path, value, checked):
    checked(path.parent).mkdir(parents=True, exist_ok=True)
    checked(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def write_json_atomic(path, value, checked):
    target = checked(path)
    checked(target.parent).mkdir(parents=True, exist_ok=True)
    scratch = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as stream:
            scratch = checked(Path(stream.name))
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(scratch, target)
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)


def backup_kind(manifest):
    if "kind" in manifest:
        return manifest["kind"]
    paths = manifest["paths"]
    if ".skill-pilot/store" in paths and ".skill-pilot/logs" not in paths:
        return "organize"
    if ".skill-pilot/store" not in paths and ".skill-pilot/logs" not in paths:
        return "undo"
    return "operation"


def backups(home=None):
    home = target_home() if home is None else Path(home).resolve()
    root = home / ".skill-pilot/backups"
    manifests = [json.loads(p.read_text()) for p in sorted(root.glob("*/manifest.json"), reverse=True)]
    return [m for m in manifests if backup_kind(m) == "organize"]


def backup(home, plan, checked, kind="organize", *, in_progress=False):
    backup_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    directory = checked(home / ".skill-pilot/backups" / backup_id)
    directory.mkdir(parents=True)
    paths = plan["roots"] + [".skill-pilot/" + n for n in ("store", "bases", "registry.json", "agents.json", "projects.json")]
    for relative in list(paths):
        real = (home / relative).resolve()
        if real != home / relative and real.is_dir() and (kind != 'operation' or real.is_relative_to(home)):
            paths.append(real.relative_to(home).as_posix())
    protected_roots = profiles.readonly_roots(home)
    if kind == 'operation':
        protected_roots.update(plan.get('protected', []))
        protected_prefixes = tuple(p + '/' for p in protected_roots)
        # App-owned entries may live outside home. Leave both the entry and its
        # target alone, including during rollback; never archive their contents.
        def protect_external(path_str, relative):
            nonlocal protected_prefixes
            if relative in protected_roots or relative.startswith(protected_prefixes):
                return
            try:
                st = os.lstat(path_str)
            except OSError:
                return
            if stat.S_ISLNK(st.st_mode) or (os.name == 'nt' and is_junction(Path(path_str))):
                if not Path(path_str).resolve().is_relative_to(home):
                    protected_roots.add(relative)
                    protected_prefixes = tuple(p + '/' for p in protected_roots)
            elif stat.S_ISDIR(st.st_mode):
                with os.scandir(path_str) as it:
                    for child in it:
                        protect_external(child.path, relative + '/' + child.name)
        for relative in paths:
            protect_external(os.fspath(home / relative), relative)
        paths = [r for r in paths if r not in protected_roots and not r.startswith(protected_prefixes)]
    paths = sorted(set(paths))
    protected = sorted(protected_roots | {(home / p).resolve().relative_to(home).as_posix() for p in protected_roots
                                          if (home / p).resolve().is_relative_to(home)})
    protected_set = set(protected)
    protected_tar_prefixes = tuple(p + '/' for p in protected)
    manifest = {"backup_id": backup_id, "kind": kind, "home": str(home), "plan_id": plan["plan_id"], "paths": paths,
                "existing": [r for r in paths if (home / r).exists() or (home / r).is_symlink()],
                "before": plan["before"], "protected": protected}
    if in_progress:
        manifest["in_progress"] = True
        manifest["preserve"] = True  # 旧版不认识上一行，只认这个；没做完就退回旧版，也不会清掉原件
        if isinstance(plan.get("before_store_state"), str):
            manifest["before_store_state"] = plan["before_store_state"]
    with tarfile.open(checked(directory / "files.tar"), "w", dereference=False) as archive:
        def included(info):
            if info.name in protected_set or info.name.startswith(protected_tar_prefixes):
                return None
            if os.name == 'nt':
                original = home / info.name
                if is_junction(original):
                    info.type = tarfile.SYMTYPE
                    info.linkname = readlink(original)
                    info.size = 0
                    info.pax_headers['skill-pilot.junction'] = 'True'
                if info.issym():
                    info.pax_headers['skill-pilot.directory-link'] = str(bool(original.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_DIRECTORY))
            return info
        for relative in manifest["existing"]:
            archive.add(home / relative, arcname=relative, filter=included)
    write_json_atomic(directory / "manifest.json", manifest, checked)
    return manifest


def _restore(home, backup_id, checked):
    if not re.fullmatch(r"[0-9T]+", backup_id):
        raise ValueError("没有找到这份备份。")
    directory = checked(home / ".skill-pilot/backups" / backup_id)
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["home"] != str(home):
        raise ValueError("这份备份属于另一个目录，不能在这里还原。")
    protected = manifest.get("protected", sorted(profiles.readonly_roots(home)))
    with tarfile.open(directory / "files.tar") as archive:
        for relative in manifest["paths"]:
            checked(home / relative)
            if any(relative == p or relative.startswith(p + "/") for p in protected):
                raise ValueError("备份涉及只读目录，已停止还原。")
        for member in archive.getmembers():
            destination = checked(home / member.name)
            if (not destination.is_relative_to(home) or ".." in Path(member.name).parts or
                    Path(member.name).is_absolute() or
                    not any(member.name == p or member.name.startswith(p + "/") for p in manifest["paths"]) or
                    any(member.name == p or member.name.startswith(p + "/") for p in protected)):
                raise ValueError("备份里有不安全的位置，已经停止还原。")
            if member.issym():
                target = Path(member.linkname)
                checked(target if target.is_absolute() else destination.parent / target)
            if member.islnk() or member.isdev() or member.isfifo():
                raise ValueError("备份里有不支持的文件，已经停止还原。")
        def remove_unprotected(path):
            relative = path.relative_to(home).as_posix()
            if any(relative == p or relative.startswith(p + '/') for p in protected):
                return
            if (any(p.startswith(relative + '/') for p in protected) and
                    path.is_dir() and not path.is_symlink() and not is_junction(path)):
                checked(path)
                for child in path.iterdir():
                    remove_unprotected(child)
                if not any(path.iterdir()):
                    path.rmdir()
            else:
                remove(path, checked)

        for relative in manifest["paths"]:
            path = checked(home / relative)
            if path.is_dir() and not path.is_symlink() and relative in manifest["existing"]:
                for child in path.iterdir():
                    remove_unprotected(child)
            else:
                remove_unprotected(path)
        # Archive links and destinations were checked above; data filter would
        # reject the intentionally absolute in-home links and change permissions.
        for member in archive.getmembers():
            checked(home / member.name)
            if os.name == 'nt' and member.issym():
                destination = home / member.name
                destination.parent.mkdir(parents=True, exist_ok=True)
                target = Path(member.linkname)
                absolute_target = target if target.is_absolute() else destination.parent / target
                if member.pax_headers.get('skill-pilot.junction') == 'True':
                    import _winapi
                    _winapi.CreateJunction(str(absolute_target), str(destination))
                    continue
                directory_link = member.pax_headers.get('skill-pilot.directory-link')
                destination.symlink_to(target, target_is_directory=(directory_link == 'True' if directory_link is not None else absolute_target.is_dir()))
            else:
                archive.extract(member, home, filter="fully_trusted")
        # Restore directory attributes after their children have been written.
        for member in reversed(archive.getmembers()):
            if member.isdir():
                path = checked(home / member.name)
                os.chmod(path, member.mode)
                os.utime(path, (member.mtime, member.mtime))
    return {"backup_id": backup_id, "restored": True, "message": "已还原到整理前。"}


def transaction(home):
    """The operation lock is outside home, so rejected writes create no state."""
    identity = hashlib.sha256(str(home).encode()).hexdigest()[:16]
    path = Path(tempfile.gettempdir()) / f"skill-pilot-write-{user_id()}-{identity}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    return os.fdopen(fd, "r+")


def restore(backup_id, home=None):
    home = target_home() if home is None else Path(home).resolve()
    checked = lambda p: guard(p, home)
    checked(home / ".skill-pilot")
    with transaction(home) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _restore(home, backup_id, checked)


def apply(plan_id, home=None, agent_ids=None, choices=None, sources=None):
    home = target_home() if home is None else Path(home).resolve()
    if (home / '.skill-pilot/registry.json').is_file():
        from .agents import join
        return join(agent_ids or [], plan_id, home=home, choices=choices)
    checked = lambda p: guard(p, home)
    checked(home / ".skill-pilot")
    check_directory_links()
    with transaction(home) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        plan = preview(home, agent_ids)
        if plan["plan_id"] != plan_id:
            raise ValueError("目录内容已经变了，请重新预览并核对后再整理。")
        choices, sources = choices or {}, sources or {}
        if not isinstance(choices, dict) or not isinstance(sources, dict):
            raise ValueError("核对结果的格式不对，请重新打开核对页。")
        if not set(choices) <= {s["name"] for s in plan["skills"]} or not set(sources) <= {s["name"] for s in plan["skills"]}:
            raise ValueError("核对页包含未知技能，请重新预览。")
        chosen = {}
        for skill in plan["skills"]:
            option_id = choices.get(skill["name"], skill["default"])
            option = next((o for o in skill["options"] if o["id"] == option_id), None)
            if option is None:
                raise ValueError("所选版本不在本次预览中，请重新核对。")
            chosen[skill["name"]] = option
            check_links(Path(option["path"]).resolve(), home)
        for relative in plan["roots"]:
            checked(home / relative)
            check_links(home / relative, home)
        snapshot = backup(home, plan, checked)
        try:
            registry = {"schema_version": 1, "skills": {}}
            for skill in plan["skills"]:
                name, option = skill["name"], chosen[skill["name"]]
                destination = checked(home / ".skill-pilot/store" / name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                copytree(option["path"], destination, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_CONTENT))
                from . import normalization
                processing = normalization.apply(destination)
                check_links(destination, home)
                source = skill["source"]
                if skill["source_needs_confirmation"]:
                    confirmed = sources.get(name)
                    source = ({**source, "confirmed": True} if confirmed is True else
                              {"source": confirmed, "confidence": "用户确认", "confirmed": True} if isinstance(confirmed, str) and confirmed.strip() else
                              {"source": "来源不明", "confidence": "未确认", "confirmed": False})
                base = checked(home / ".skill-pilot/bases" / name)
                base.parent.mkdir(parents=True, exist_ok=True)
                copytree(destination, base, symlinks=True)
                registry["skills"][name] = {"source": source, "base_digest": content_digest(destination),
                                            "requires": [], "assigned_agents": skill["assigned_agents"],
                                            "entries": skill["entries"], "installed_at": source.get("record", {}).get("installedAt", datetime.now(timezone.utc).isoformat()),
                                            "normalization": processing}
            write_json(home / ".skill-pilot/registry.json", registry, checked)
            write_json(home / ".skill-pilot/agents.json", {**profiles.state(home), 'onboarded': plan['agents']}, checked)
            changed = reconcile(registry, home, checked)
            store = checked(home / ".skill-pilot/store")
            store.mkdir(parents=True, exist_ok=True)
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
            for arguments in (["init", "-q"], ["add", "."],
                              ["-c", "user.name=Skill Pilot", "-c", "user.email=local@skill-pilot.invalid", "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "首次收进技能库"]):
                # Detached git housekeeping would still be changing files while the next operation backs them up.
                subprocess.run(["git", "-c", "maintenance.autoDetach=false", "-c", "gc.autoDetach=false",
                                "-C", str(store), *arguments], env=env, check=True, capture_output=True)
            after = visibility(home)
            for agent, original in plan["before"].items():
                if any(after[agent][k] != original[k] for k in ("available", "automatic")):
                    raise ValueError("整理后有 Agent 能看到的技能名单变了")
                for name in original["available"]:
                    expected = ([registry['skills'][name]['base_digest']] if name in chosen and agent in plan["agents"]
                                else original["versions"][name])
                    if after[agent]["versions"][name] != expected:
                        raise ValueError("整理后的内容与核对页选择不一致")
            return {"backup_id": snapshot["backup_id"], "message": "整理完成，各 Agent 的技能名单已核对一致。",
                    "changed_entries": len(changed), "after": after,
                    "normalization": {n: s['normalization'] for n, s in registry['skills'].items()}}
        except Exception as error:
            try:
                _restore(home, snapshot["backup_id"], checked)
            except Exception as rollback:
                raise ValueError(f"整理没能完成，自动还原也未完成；请用备份 {snapshot['backup_id']} 还原。") from rollback
            raise ValueError("整理没能完成，已经自动恢复原样。") from error
