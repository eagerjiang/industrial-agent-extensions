"""Prepare the customer's source inbox and check their in-project engineering records."""
from datetime import datetime
import hashlib
import json
import platform
from pathlib import Path, PureWindowsPath
import re
import shutil
import sys
from urllib.parse import unquote, urlsplit

from records import load_plan

LOCAL_IGNORE = '# Industrial Agent: local by default\n*\n'


SKIP = {'.git', '.industrial-agent', '.industrial-agent-cache', '.venv', 'node_modules',
        'dist', 'build', '__pycache__', '.cache', '.DS_Store'}


def excluded(path):
    return (any(part in SKIP for part in path.parts)
            or path.name.startswith('.env') or path.suffix.lower() in {'.key', '.pem', '.p12', '.pfx'})


def directory_binding(path):
    """A local continuity signal, not a customer identity or global project number."""
    path = Path(path).resolve(strict=True)
    stat = path.stat()
    if not path.is_dir():
        raise ValueError('工程或映射根必须为目录')
    if stat.st_ino > 0:
        return {'kind': 'filesystem', 'device': stat.st_dev, 'inode': stat.st_ino}
    return {'kind': 'location-sha256', 'sha256': hashlib.sha256(str(path).encode()).hexdigest()}


def workspace_binding(root, record, roots):
    names = {item['workspace'] for item in [*record['projects'], *record['sources'], *source_directories(record)] if 'workspace' in item}
    if any(not isinstance(name, str) or name not in roots for name in names):
        raise ValueError('请核实归属并传入所需的 --workspace-root 映射，不使用旧会话的路径')
    return {'businessRoot': directory_binding(root),
            'workspaceRoots': {name: directory_binding(roots[name]) for name in sorted(names)}}


def workspace_context(root, area, record, roots):
    """Check provenance before consuming inherited facts, plans, mappings or receipts."""
    current = workspace_binding(root, record, roots)
    initial = record.get('workspaceBinding')
    previous, issues, affected = [initial], [], []
    if not isinstance(initial, dict) or initial.get('businessRoot') != current['businessRoot']:
        issues.append('知识记录的业务根归属未核实或已变化；不要沿用旧客户字段、资料和缓存')
        affected.append('businessRoot')
    elif any(current['workspaceRoots'].get(k) != v for k, v in initial.get('workspaceRoots', {}).items()):
        issues.append('已登记的外部映射发生变化，需核实对应归属')
        affected.extend(k for k, v in initial['workspaceRoots'].items() if current['workspaceRoots'].get(k) != v)
    plan = area / 'references/industry-plan.json'
    binding = None
    if plan.exists() or plan.is_symlink():
        binding = load_plan(plan).get('workspaceBinding')
        previous.append(binding)
        if binding != current:
            issues.append('已有行业模型的工程或映射绑定已变化/缺失，不能自动复用旧目标或版本')
            if isinstance(binding, dict):
                if binding.get('businessRoot') != current['businessRoot']:
                    affected.append('businessRoot')
                before = binding.get('workspaceRoots', {})
                affected.extend(k for k in before.keys() | current['workspaceRoots'].keys()
                                if before.get(k) != current['workspaceRoots'].get(k))
            else:
                affected.append('legacyPlan')
    # Read-only onboarding also needs a recorded mapping, even without an industry plan.
    initial_roots = initial.get('workspaceRoots', {}) if isinstance(initial, dict) else {}
    plan_roots = binding.get('workspaceRoots', {}) if isinstance(binding, dict) else {}
    unbound = [name for name, value in current['workspaceRoots'].items()
               if initial_roots.get(name) != value and plan_roots.get(name) != value]
    if unbound:
        issues.append('外部映射尚无匹配的归属基线，请核实后记录：' + '、'.join(unbound))
        affected.extend(unbound)
    review = record.get('workspaceReview')
    reviewed = False
    if review is not None:
        try:
            if (not isinstance(review, dict) or review.get('mode') != 'same-project'
                    or review.get('current') != current or not isinstance(review.get('previous'), list)
                    or not all(p == current or p in review['previous'] for p in previous)):
                raise ValueError('归属复核不匹配当前根或旧绑定；换客户必须隔离旧档案并重新建档')
            if not all(isinstance(review.get(k), str) and review[k].strip() for k in ('by', 'at', 'reason')):
                raise ValueError('归属复核缺少处理人、时点或依据')
            if datetime.fromisoformat(review['at'].replace('Z', '+00:00')).utcoffset() is None:
                raise ValueError('归属复核时点必须含时区')
            ref = review.get('reference')
            if not isinstance(ref, dict):
                raise ValueError('缺少本地归属复核记录')
            file = relative_path(root, ref.get('path'))
            if (file.relative_to(root).parts[:2] != ('.industrial-agent', 'references')
                    or excluded(Path(*file.relative_to(root).parts[1:])) or not file.is_file()
                    or hashlib.sha256(file.read_bytes()).hexdigest() != ref.get('sha256')):
                raise ValueError('归属复核文件缺失、越界或已变化')
            reviewed = True
            issues = []
        except (ValueError, OSError, TypeError) as error:
            issues.append('需要重新核实工程归属：' + str(error))
    return {'status': 'review-required' if issues else 'ready', 'issues': issues,
            'affected': sorted(set(affected)), 'reviewed': reviewed,
            'reviewContext': {'previous': previous, 'current': current},
            'next': '先核对宿主给出的目标、客户/设备和资料归属；只询问剩余歧义。同工程迁移可记录复核；换客户保留旧档案并建立新记录，不能改绑定来继承旧记忆'}


def business_root(path):
    root = Path(path).resolve(strict=True)
    plugin = Path(__file__).resolve().parents[1]
    if (not root.is_dir() or root == root.parent or root == Path.home() or
            root.is_relative_to(plugin) or '.industrial-agent' in root.parts):
        raise ValueError('请指定本次 Demo 的实际业务根目录')
    return root


def source_inbox(root, create=False):
    inbox = business_root(root) / 'documentation'
    if inbox.is_symlink() or (inbox.exists() and not inbox.is_dir()):
        raise ValueError('资料入口路径已被其他文件占用：' + str(inbox))
    if create:
        inbox.mkdir(exist_ok=True)
    return inbox


def area_path(root, requested=None):
    area = business_root(root) / '.industrial-agent'
    if requested is not None and Path(requested).absolute() != area:
        raise ValueError('不能使用其他业务根或外部资料区，请使用 ' + str(area))
    if area.is_symlink() or (area.exists() and not area.is_dir()):
        raise ValueError('知识库路径必须为业务根内的普通目录：' + str(area))
    return area


def validate_entries(root, area):
    area_path(root, area)
    for name in ('project.json', '.gitignore', 'docs', 'references'):
        entry = area / name
        directory = name in ('docs', 'references')
        if entry.is_symlink() or (entry.exists() and not (entry.is_dir() if directory else entry.is_file())):
            raise ValueError('保留已被占用或符号链接指向的路径：' + str(entry))


def prepare_area(root, area):
    """Create missing entries only. Runtime and installer files can predate onboarding."""
    validate_entries(root, area)
    manifest = area / 'project.json'
    if manifest.exists():
        read_manifest(root, area)
    inbox = source_inbox(root, create=True)
    area.mkdir(exist_ok=True)
    ignore = area / '.gitignore'
    if not ignore.exists():
        # No changes to parent repositories or previously tracked team files.
        with ignore.open('x', encoding='utf-8') as stream:
            stream.write(LOCAL_IGNORE)
    for name in ('docs', 'references'):
        (area / name).mkdir(exist_ok=True)
    if not manifest.exists():
        record = {'schemaVersion': 1, 'status': 'pending', 'overview': 'docs/工程总览.md',
                  'projects': [], 'sources': [],
                  'workspaceBinding': {'businessRoot': directory_binding(root), 'workspaceRoots': {}}}
        with manifest.open('x', encoding='utf-8') as stream:
            json.dump(record, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
    policy = 'local-default' if ignore.read_bytes() == LOCAL_IGNORE.encode() else 'existing-review-required'
    return {'inbox': str(inbox), 'dataRoot': str(area), 'manifest': str(manifest), 'gitIgnore': policy,
            'recordedStatus': read_manifest(root, area)['status'], 'requiresCheck': True}


def read_manifest(root, area):
    validate_entries(root, area)
    path = area / 'project.json'
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as error:
        raise ValueError('清单无法解析，保留原文件：' + str(path)) from error
    if (not isinstance(record, dict) or type(record.get('schemaVersion')) is not int
            or record['schemaVersion'] != 1 or record.get('status') not in ('pending', 'ready')
            or not isinstance(record.get('projects'), list) or not isinstance(record.get('sources'), list)):
        raise ValueError('保留无法识别的工程清单，请核实 schemaVersion、status、projects 和 sources：' + str(path))
    return record


def relative_path(base, relative):
    if (not isinstance(relative, str) or not relative.strip() or PureWindowsPath(relative).anchor
            or '\\' in relative or '..' in Path(relative).parts):
        raise ValueError(f'需要使用不含上级跳转的相对路径：{relative!r}')
    path = (base / relative).resolve()
    if not path.is_relative_to(base):
        raise ValueError('路径越出所属目录：' + relative)
    return path


def workspace_roots(values):
    """Bind named folders only for this invocation, never store absolute paths."""
    roots = {}
    for value in values:
        name, sep, folder = value.partition('=')
        if not sep or not name.strip() or name in roots or not Path(folder).is_absolute():
            raise ValueError('工作区映射需要唯一的 名称=绝对目录')
        roots[name] = business_root(folder)
    return roots


def indexed_path(root, item, roots):
    if not isinstance(item, dict):
        raise ValueError('项目或资料索引需要对象记录')
    base = root
    if 'workspace' in item:
        name = item['workspace']
        if not isinstance(name, str) or name not in roots:
            raise ValueError(f'请核实归属并传入 --workspace-root {name}=绝对目录')
        base = roots[name]
    path = relative_path(base, item.get('path'))
    if '.industrial-agent' in path.relative_to(base).parts:
        raise ValueError('不能将知识库或安装环境作为项目或客户资料：' + str(path))
    return path


def source_directories(record):
    entries = record.get('sourceDirectories', [])
    if not isinstance(entries, list) or any(not isinstance(item, dict) or 'path' not in item for item in entries):
        raise ValueError('sourceDirectories 需要包含 path 和可选 workspace 的目录记录列表')
    return entries


def source_directory(root, item, roots):
    path = indexed_path(root, item, roots)
    base = roots[item['workspace']] if 'workspace' in item else root
    if excluded(Path(item['path'])) or excluded(path.relative_to(base)):
        raise ValueError('不能扫描本机环境、缓存或密钥目录')
    return path


def guide_path(area, relative):
    path = relative_path(area, relative)
    if area / 'docs' not in path.parents or path.suffix.lower() != '.md':
        raise ValueError('工程说明必须位于知识库 docs/ 下：' + relative)
    return path


def local_links(page):
    # Ignore code samples. Angle brackets allow spaces in an inline link destination.
    content = re.sub(r'^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^\s*\1\s*$', '',
                     page.read_text(encoding='utf-8'), flags=re.M | re.S)
    content = re.sub(r'(`+)[^`\n]*?\1', '', content)
    destination = r'(?:<([^>\n]+)>|((?:[^()\s]|\([^()\n]*\))+))'
    inline = re.finditer(r'\]\(\s*' + destination, content)
    definitions = re.finditer(r'^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*' + destination,
                              content, flags=re.M)
    for match in (*inline, *definitions):
        url = urlsplit(match.group(1) or match.group(2))
        if url.scheme == 'file' or (url.scheme and len(url.scheme) == 1):
            raise ValueError('文档中的文件链接请使用相对路径：' + str(page))
        if url.scheme or url.netloc or not url.path:
            continue
        relative = unquote(url.path)
        if PureWindowsPath(relative).anchor:
            raise ValueError('文档中的文件链接请使用相对路径：' + str(page))
        yield (page.parent / relative).resolve()


def check_project(root, area, tools, files, required_platform=None, roots=None):
    roots = roots or {}
    record = read_manifest(root, area)
    missing = []
    context = workspace_context(root, area, record, roots)
    if context['status'] != 'ready':
        return {'status': 'incomplete', 'onboarding': 'incomplete', 'projects': 0, 'documents': 0,
                'sources': 0, 'missing': context['issues'], 'context': context}
    if record['status'] != 'ready':
        missing.append('工程接入待完成，请核实清单、总览和项目说明后将 status 设为 ready')
    if not source_inbox(root).is_dir():
        missing.append('客户原件目录 documentation/')
    for name in ('docs', 'references'):
        path = area / name
        if path.is_symlink() or not path.is_dir():
            raise ValueError('资料区子目录缺失或无效：' + str(path))
    overview = guide_path(area, record.get('overview'))
    if not overview.is_file() or not overview.read_text(encoding='utf-8').strip():
        missing.append(str(overview))
    projects = record['projects']
    if not projects:
        missing.append('请按已识别的实际项目填写 project.json 的 projects')
    guides, sources = set(), set()
    for project in projects:
        source = indexed_path(root, project, roots)
        guide = guide_path(area, project.get('guide'))
        if source in sources or guide in guides or guide == overview:
            raise ValueError('项目或指南重复：' + str(project))
        sources.add(source)
        guides.add(guide)
        if not source.is_dir():
            missing.append('项目目录：' + str(source))
        if not guide.is_file() or not guide.read_text(encoding='utf-8').strip():
            missing.append('项目指南：' + str(guide))

    for item in record['sources']:
        source = indexed_path(root, item, roots)
        if not source.is_file():
            missing.append('客户资料：' + str(source))
        if 'reference' in item:
            target = relative_path(area, item['reference'])
            if area / 'references' not in target.parents:
                raise ValueError('业务参考必须位于 references/ 下：' + str(target))
            if not target.is_file():
                missing.append('业务参考：' + str(target))

    for item in source_directories(record):
        if not source_directory(root, item, roots).is_dir():
            missing.append('已登记资料目录不存在或不是目录：' + item['path'])

    graph = {}
    for name in ('docs', 'references'):
        for page in (area / name).rglob('*.md'):
            if page.is_symlink() or area not in page.resolve().parents:
                raise ValueError('生成文档需要位于资料区：' + str(page))
            links = set(local_links(page))
            if any(not link.is_relative_to(root) for link in links):
                raise ValueError('文档链接越出业务根，跨根资料请使用 sources 工作区映射：' + str(page))
            graph[page.resolve()] = links
            missing.extend(f'{page.relative_to(area)} → {link}' for link in links if not link.exists())
    reachable = set()
    pending = [overview]
    while pending:
        page = pending.pop()
        if page not in reachable:
            reachable.add(page)
            pending.extend(link for link in graph.get(page, ()) if link in graph)
    missing.extend('总览未链接到项目指南：' + str(path) for path in sorted(guides - reachable) if path.is_file())
    onboarding = 'incomplete' if missing else 'ready'
    if required_platform:
        actual = sys.platform + '/' + platform.machine().lower()
        if actual != required_platform.lower():
            missing.append(f'运行平台：需要 {required_platform}，当前为 {actual}')
    for program in tools:
        if not shutil.which(program):
            missing.append('命令：' + program)
    for filename in files:
        if not relative_path(root, filename).is_file():
            missing.append('环境前提文件：' + filename)
    return {'status': 'incomplete' if missing else 'ready', 'onboarding': onboarding,
            'projects': len(projects), 'documents': len(graph),
            'sources': len(record['sources']), 'missing': missing, 'context': context}
