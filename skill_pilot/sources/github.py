from ..platform_support import rmtree
from ..platform_support import fcntl, user_home, user_id, check_directory_links
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

from ..environment import tool_environment
from ..scan import content_digest, scan_root
from ..store import attribution, git_tree
from . import valid_branch


def git(directory, *args, timeout=120, input=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0')
    command = ['git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false',
               '-C', str(directory), *args]
    try:
        command[1:1] = ['-c', 'core.symlinks=true', '-c', 'core.autocrlf=false']
        binary = isinstance(input, bytes)
        result = subprocess.run(command, env=env, capture_output=True, text=not binary, timeout=timeout, input=input,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError('仓库读取超时或工具暂时不可用，请稍后重试。') from error
    stdout = result.stdout.decode('utf-8', errors='replace') if binary else result.stdout
    if result.returncode:
        stderr = result.stderr.decode('utf-8', errors='replace') if binary else result.stderr
        raise ValueError('仓库读取没能完成，请检查链接和网络后重试。') from subprocess.CalledProcessError(
            result.returncode, command, output=stdout, stderr=stderr)
    return stdout if '-z' in args else stdout.strip()


def parse_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.username or parsed.password:
        raise ValueError('请使用不带登录信息的仓库链接。')
    # Copied from the address bar: "?tab=readme-ov-file" and "#readme" only say what was on screen.
    if parsed.scheme == 'https' and parsed.netloc == 'www.github.com':
        parsed = parsed._replace(netloc='github.com')
    if parsed.scheme == 'file' and not parsed.netloc:
        return url, None, ''
    parts = urllib.parse.unquote(parsed.path).strip('/').split('/')
    if parsed.scheme != 'https' or parsed.netloc != 'github.com' or len(parts) < 2:
        raise ValueError('请粘贴 GitHub 仓库链接或技能文件夹链接。')
    if any(p in {'.', '..', ''} for p in parts):
        raise ValueError('仓库链接中的位置不正确。')
    repo = '/'.join(parts[:2]).removesuffix('.git')
    clone_url = 'https://github.com/' + repo + '.git'
    if len(parts) == 2:
        return clone_url, repo, ''
    if len(parts) < 4 or parts[2] != 'tree':
        raise ValueError('请粘贴 GitHub 仓库主页，或技能文件夹页面的链接。')
    return clone_url, repo, '/'.join(parts[3:])



def folder_link(url):
    """The link to a skill's folder: a link to its SKILL.md page means the folder it sits in."""
    url = url.strip().rstrip('/')
    parsed = urllib.parse.urlsplit(url)
    parts = parsed.path.strip('/').split('/')
    if len(parts) >= 5 and parts[2] == 'blob' and parts[-1] == 'SKILL.md':
        return urllib.parse.urlunsplit(parsed._replace(path='/' + '/'.join([*parts[:2], 'tree', *parts[3:-1]])))
    return url


def link_identifier(url):
    """Short form of a pasted GitHub skill link: "owner/repo" or "owner/repo/tree/<ref>/<folder>".

    A link to a SKILL.md file ("/blob/<ref>/<folder>/SKILL.md") means its folder. Anything else is refused,
    so the result can be put back behind "https://github.com/" and read with inspect().
    """
    if not isinstance(url, str) or len(url) > 500:
        raise ValueError('请粘贴 GitHub 仓库链接或技能文件夹链接。')
    _, repository, suffix = parse_url(folder_link(url))
    if not repository or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('请粘贴 GitHub 仓库链接或技能文件夹链接。')
    if suffix and not re.fullmatch(r'[^\s?#%\\]+', suffix):
        raise ValueError('仓库链接中的位置不正确。')
    return repository + ('/tree/' + suffix if suffix else '')


def safe_skill(path):
    root = path.resolve()
    for base, dirs, files in os.walk(path, followlinks=False):
        for name in dirs + files:
            child = Path(base) / name
            if child.is_symlink():
                try:
                    outside = not child.resolve().is_relative_to(root)
                except (OSError, RuntimeError):
                    outside = True
                if outside:
                    rel = child.relative_to(path).as_posix()
                    raise ValueError(f'「{path.name}」内的 {rel} 引用了文件夹外的文件，已停止安装。')


def inspect(url):
    clone_url, repository, suffix = parse_url(folder_link(url))
    temporary = Path(tempfile.mkdtemp(prefix='skill-pilot-install-')).resolve()
    checkout = temporary / 'repo'
    try:
        ref, subpath, branch = None, '', None
        if suffix:
            refs = git(temporary, 'ls-remote', '--heads', '--tags', clone_url)
            full = [line.split('\t')[1] for line in refs.splitlines() if '\t' in line and not line.endswith('^{}')]
            names = [r.removeprefix('refs/heads/').removeprefix('refs/tags/') for r in full]
            match = sorted((r for r in names if suffix == r or suffix.startswith(r + '/')), key=len, reverse=True)
            ref = match[0] if match else suffix.split('/')[0]
            subpath = suffix[len(ref):].lstrip('/')
            if 'refs/heads/' + ref in full:
                # Remember only a non-default branch, so later updates follow it.
                head = git(temporary, 'ls-remote', '--symref', clone_url, 'HEAD').splitlines()
                default = next((line.split('\t')[0].removeprefix('ref: refs/heads/') for line in head
                                if line.startswith('ref: ')), None)
                if ref != default and valid_branch(ref):
                    branch = ref
        args = ['clone', '--depth', '1', '--no-local', '--filter=blob:none', '--no-checkout']
        if ref and not re.fullmatch(r'[0-9a-f]{7,40}', ref):
            args += ['--branch', ref]
        git(temporary, *args, '--', clone_url, str(checkout))
        commit = 'HEAD'
        if ref and re.fullmatch(r'[0-9a-f]{7,40}', ref):
            git(checkout, 'fetch', '--depth', '1', 'origin', ref)
            commit = 'FETCH_HEAD'
        files = git(checkout, 'ls-tree', '-r', '-z', '--name-only', commit, '--', subpath or '.').split('\0')
        if not any(files):
            raise ValueError('这个仓库里没有找到指定的文件夹。')
        folders = sorted({PurePosixPath(p).parent.as_posix() for p in files if PurePosixPath(p).name == 'SKILL.md'})
        if not folders:
            return {'id': temporary.name, 'temporary': str(temporary), 'url': url, 'skills': []}
        if '.' not in folders:
            git(checkout, 'sparse-checkout', 'set', '--cone', '--stdin',
                input=''.join(json.dumps('./' + p + '/', ensure_ascii=False) + '\n' for p in folders))
        git(checkout, 'checkout', '-q', '--detach', commit)
        root = checkout / subpath
        if not root.resolve().is_relative_to(checkout) or not root.is_dir():
            raise ValueError('这个仓库里没有找到指定的文件夹。')
        skills = scan_root(root, user_root=False)
        if skills['errors']:
            raise ValueError('下载的技能没有读完整，已停止安装。')
        found = []
        for skill in skills['skills']:
            if not skill['valid']:
                continue
            name = skill['name']
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name):
                raise ValueError('下载的技能名称不能安全用作文件夹名称。')
            path = Path(skill['path'])
            safe_skill(path)
            relative = path.relative_to(checkout).as_posix()
            tree = git(checkout, 'rev-parse', 'HEAD^{tree}' if relative == '.' else 'HEAD:' + relative)
            found.append({'name': name, 'path': str(path), 'repository_path': relative,
                          'digest': content_digest(path), 'description': skill['description'],
                          'source': {'source': clone_url, 'repository': repository or clone_url,
                                     'source_path': relative, 'commit': git(checkout, 'rev-parse', 'HEAD'),
                                     'tree_sha': tree, 'confidence': '高', 'evidence': '从仓库直接读取，未执行其中的程序',
                                     **({'branch': branch} if branch else {})}})
        if len({s['name'] for s in found}) != len(found):
            raise ValueError('仓库里有多个同名技能，请粘贴具体技能文件夹的链接。')
        return {'id': temporary.name, 'temporary': str(temporary), 'url': url, 'skills': found}
    except Exception:
        rmtree(temporary)
        raise


def api(endpoint, timeout=45):
    """Ask GitHub through the signed-in gh tool. Public data needs no sign-in, so a computer
    without gh, or with gh signed out, still gets its answer from the public API."""
    path = tool_environment(user_home())['PATH']
    try:
        result = subprocess.run([shutil.which('gh', path=path) or 'gh', 'api', '--method', 'GET', endpoint],
                                capture_output=True, text=True, encoding='utf-8', timeout=timeout,
                                env={**os.environ, 'PATH': path},
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except FileNotFoundError:
        return public_api(endpoint, timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError('GitHub 来源查询超时或工具暂时不可用，请稍后重试。') from error
    if result.returncode == GH_SIGNED_OUT:
        return public_api(endpoint, timeout)
    if result.returncode:
        raise ValueError('GitHub 来源查询暂时没能完成。') from subprocess.CalledProcessError(result.returncode, result.args)
    return json.loads(result.stdout)


GH_SIGNED_OUT = 4


def public_api(endpoint, timeout=45):
    request = urllib.request.Request('https://api.github.com/' + endpoint, headers={
        'User-Agent': 'Skill-Pilot', 'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read(PUBLIC_API_BYTES))
    except (OSError, ValueError) as error:
        limited = isinstance(error, urllib.error.HTTPError) and error.code in (403, 429)
        raise ValueError('GitHub 暂时限制了查询次数，请过一小时左右再试。' if limited else
                         'GitHub 来源查询暂时没能完成，请检查网络后重试。') from error


PUBLIC_API_BYTES = 16 * 1024 * 1024


def search_code(name):
    # Cross-process throttle: never more than ten code searches in one minute.
    path = Path(tempfile.gettempdir()) / 'skill-pilot-github-search.lock'
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, 'r+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock.seek(0)
        recent = [t for t in json.loads(lock.read() or '[]') if time.time() - t < 60]
        if len(recent) >= 10:
            raise ValueError('来源搜索次数已到本分钟上限，请稍后重新统一管理。')
        recent.append(time.time())
        lock.seek(0); lock.truncate(); json.dump(recent, lock); lock.flush()
        query = urllib.parse.urlencode({'q': f'"name: {name}" filename:SKILL.md', 'per_page': 30})
        return api('search/code?' + query).get('items', [])


VERIFY_SOURCE_MAX_CANDIDATES = 12
VERIFY_SOURCE_MAX_COMMITS_PER_CANDIDATE = 20
VERIFY_SOURCE_BUDGET_SECONDS = 25.0


def _posix_path(raw):
    return PurePosixPath(str(raw).replace('\\', '/'))


def _clean_repo_name(raw):
    repo = raw.rstrip('.,;:)').removesuffix('.git').rstrip('.')
    owner, _, name = repo.partition('/')
    return repo if owner and name else None


def _frontmatter_repo_hint(path):
    """Extract an optional https://github.com/owner/repo hint from SKILL.md frontmatter."""
    skill_md = Path(path) / 'SKILL.md'
    if not skill_md.is_file():
        return None
    try:
        text = skill_md.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return None
    if not text.startswith('---\n') and not text.startswith('---\r\n'):
        return None
    lines = text.splitlines()
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == '---'), None)
    if end is None:
        return None
    frontmatter = '\n'.join(lines[1:end])
    match = re.search(r'https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)', frontmatter)
    return _clean_repo_name(match[1]) if match else None


def verify_source(
    path,
    name,
    *,
    max_candidates=VERIFY_SOURCE_MAX_CANDIDATES,
    max_commits=VERIFY_SOURCE_MAX_COMMITS_PER_CANDIDATE,
    budget_seconds=VERIFY_SOURCE_BUDGET_SECONDS,
):
    """Only attribute an identical full skill tree, within a bounded API/time budget."""
    local_tree = git_tree(path)
    candidates = sorted(search_code(name), key=lambda item: _posix_path(item['path']).parent.name != name)
    # Previously verified source hints and frontmatter repo links only prioritize a candidate;
    # attribution still requires a fresh complete-tree content match.
    fm_repo = _frontmatter_repo_hint(path)
    if fm_repo:
        fm_key = fm_repo.lower()
        matching = [item for item in candidates if item['repository']['full_name'].lower() == fm_key]
        if matching:
            rest = [item for item in candidates if item['repository']['full_name'].lower() != fm_key]
            candidates = matching + rest
        else:
            candidates.insert(0, {'repository': {'full_name': fm_repo}, 'path': 'SKILL.md'})
    hint = attribution().get(name, {})
    match = re.search(r'https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)', hint.get('source', ''))
    repo_hint = _clean_repo_name(match[1]) if match else None
    if repo_hint and hint.get('source_path'):
        path_hint = _posix_path(hint['source_path'])
        manifest_hint = path_hint.as_posix() if path_hint.name == 'SKILL.md' else (path_hint / 'SKILL.md').as_posix()
        candidates.insert(0, {'repository': {'full_name': repo_hint}, 'path': manifest_hint})
    visited = set()
    standardized = any(p.name in {'SKILL.md', 'SKILL.example.md'} and p.parent != path for p in path.rglob('*'))
    deadline = time.monotonic() + budget_seconds if budget_seconds is not None else None
    any_budget_exhausted = False
    time_exhausted = False
    for item in candidates:
        repo = item['repository']['full_name']
        manifest_path = _posix_path(item['path'])
        manifest = manifest_path.as_posix()
        folder = manifest_path.parent.as_posix()
        if (repo, folder) in visited:
            continue
        if len(visited) >= max_candidates:
            any_budget_exhausted = True
            break
        if deadline is not None and time.monotonic() >= deadline:
            time_exhausted = True
            any_budget_exhausted = True
            break
        visited.add((repo, folder))
        if standardized:
            from .update_github import Reader
            with tempfile.TemporaryDirectory(prefix='skill-pilot-attribution-') as temporary:
                row = Reader(temporary).inspect({'repository': repo, 'path': folder}, path)
                if not row['local_modified']:
                    return {'source': 'https://github.com/' + repo, 'repository': repo,
                            'source_path': folder, 'commit': row['base_commit'], 'tree_sha': row['base_tree_sha'],
                            'confidence': '高', 'evidence': '标准处理后与上游这个历史版本的全部文件一致'}
            continue
        if max_commits <= 0:
            any_budget_exhausted = True
            continue
        page = 1
        checked_commits = 0
        while checked_commits < max_commits:
            if deadline is not None and time.monotonic() >= deadline:
                time_exhausted = True
                any_budget_exhausted = True
                break
            per_page = min(100, max_commits - checked_commits)
            query = urllib.parse.urlencode({'path': manifest, 'per_page': per_page, 'page': page})
            commits = api(f'repos/{repo}/commits?' + query)
            for commit in commits:
                if deadline is not None and time.monotonic() >= deadline:
                    time_exhausted = True
                    any_budget_exhausted = True
                    break
                if checked_commits >= max_commits:
                    any_budget_exhausted = True
                    break
                checked_commits += 1
                sha = commit['sha']
                upstream = api(f'repos/{repo}/git/commits/{sha}')['tree']['sha']
                # Walk just the ancestor trees; large unrelated repository trees
                # cannot truncate the skill's content comparison.
                for component in (() if folder == '.' else manifest_path.parent.parts):
                    tree = api(f'repos/{repo}/git/trees/{upstream}')
                    if tree.get('truncated'):
                        raise ValueError('上游文件清单没有读完整，请稍后重新统一管理。')
                    upstream = next((e['sha'] for e in tree['tree'] if e['path'] == component and e['type'] == 'tree'), None)
                    if upstream is None:
                        break
                if upstream == local_tree:
                    return {'source': 'https://github.com/' + repo, 'repository': repo,
                            'source_path': folder, 'commit': sha, 'tree_sha': upstream,
                            'confidence': '高', 'evidence': '与上游这个历史版本的全部文件一致'}
            if time_exhausted:
                break
            if len(commits) < per_page:
                break
            if checked_commits >= max_commits:
                any_budget_exhausted = True
                break
            page += 1
        if time_exhausted:
            break
    if any_budget_exhausted:
        return {
            'source': '来源不明',
            'source_path': '',
            'confidence': '低',
            'evidence': '查源达到候选、历史记录或时间预算上限，未能确认上游来源，可稍后手动补记或重新查源',
        }
    return {
        'source': '自制',
        'source_path': '本机维护',
        'confidence': '高',
        'evidence': '未找到内容一致的上游版本，自制技能不检查更新',
    }
