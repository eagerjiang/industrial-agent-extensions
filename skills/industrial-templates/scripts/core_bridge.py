"""Check for an extension index, or verify it against a preflighted core index."""
import argparse
import json
from pathlib import Path
import sys

from workspace_data import (area_path, business_root, check_project, guide_path,
                            indexed_path, read_manifest, workspace_binding, LOCAL_IGNORE)


def projects(root, core):
    if (not core.is_absolute() or core.resolve() != core or not core.is_dir()
            or root.is_relative_to(core) or core.is_relative_to(root)):
        raise ValueError('需要与业务根分开的核心资料目录绝对路径')
    path = core / 'project.json'
    if path.is_symlink() or not path.is_file():
        raise ValueError('核心清单不能为符号链接')
    data = json.loads(path.read_text(encoding='utf8'))
    if not isinstance(data, dict) or not isinstance(data.get('businessRoot'), str) or (
            core / data['businessRoot']).resolve(strict=True) != root:
        raise ValueError('上游业务根不匹配')
    if not data.get('projects') or not isinstance(data['projects'], list):
        raise ValueError('请先完成上游工程接入')
    if (core / 'docs').is_symlink():
        raise ValueError('核心资料目录不能为符号链接')
    def checked_guide(name):
        guide = guide_path(core, name)
        if core / name != guide or not guide.is_file() or not guide.stat().st_size:
            raise ValueError('请核对上游工程指南')
        return guide
    guides = {checked_guide(data.get('overview'))}
    found = {}
    for item in data['projects']:
        if not isinstance(item, dict) or 'workspace' in item:
            raise ValueError('试点只支持业务根内的实际项目')
        project = indexed_path(root, item, {})
        guide = checked_guide(item.get('guide'))
        if (root / item['path']) != project or not project.is_dir() or project in found or guide in guides:
            raise ValueError('项目缺失或指南重复')
        guides.add(guide)
        found[project] = guide
    return found


def has_index(area):
    """Host settings alone are not an index. Never treat a partial index as a clean Demo."""
    if not area.exists():
        return False
    manifest = area / 'project.json'
    if manifest.is_symlink():
        raise ValueError('扩展清单不能为符号链接')
    if manifest.is_file():
        return True
    for item in area.iterdir():
        if item.is_symlink():
            raise ValueError('请核实扩展资料区的符号链接')
        if item.name == 'python' and item.is_dir():
            continue
        if item.name in {'.gitignore', 'materials.json', 'python-runtime.json'} and item.is_file():
            continue
        raise ValueError('扩展资料区存在未核实内容但缺少 project.json，请检查索引')
    return False


def run(root, core=None, initialize=False):
    root = business_root(root)
    area = area_path(root)
    if core is None:
        if initialize or has_index(area):
            raise ValueError('建档或核对已有扩展索引需要 --core-data')
        return {'status': 'unbound', 'matchMode': 'request-only'}
    mapping = projects(root, core)
    if initialize:
        if area.exists():
            raise ValueError('已存在扩展资料，请先只读核对，保留原有资料')
        if not (root / 'documentation').is_dir() or (root / 'documentation').is_symlink():
            raise ValueError('请核实核心的资料入口')
        # Keep original guides in place. Only local relative paths enter the new index.
        record = dict(schemaVersion=1, status='ready', overview='docs/工程总览.md',
                      projects=[], sources=[])
        notes = {}
        index = ['# 扩展项目索引', '', '原始项目说明由上游核心资料区维护。', '']
        for i, (project, guide) in enumerate(mapping.items(), 1):
            name = f'project-{i}.md'
            relative = project.relative_to(root).as_posix()
            record['projects'].append(dict(path=relative, guide='docs/' + name))
            index.append(f'- [项目 {i}]({name})')
            notes[name] = (f'# 项目 {i}\n\n业务根内路径为 {json.dumps(relative, ensure_ascii=False)}。\n'
                           f'上游说明位于核心资料区的 {json.dumps(str(guide.relative_to(core)), ensure_ascii=False)}。\n')
        record['workspaceBinding'] = workspace_binding(root, record, {})
        area.mkdir(mode=0o700)
        (area / 'docs').mkdir()
        (area / 'references').mkdir()
        def create(relative, content):
            with (area / relative).open('x', encoding='utf8') as out:
                out.write(content)
        create('.gitignore', LOCAL_IGNORE)
        create(record['overview'], '\n'.join(index) + '\n')
        for name, text in notes.items():
            create('docs/' + name, text)
        create('project.json', json.dumps(record, ensure_ascii=False, indent=2) + '\n')
    if not has_index(area):
        return {'status': 'unbound', 'projects': len(mapping)}
    record = read_manifest(root, area)
    if any('workspace' in row for row in record['projects']) or {
            indexed_path(root, row, {}) for row in record['projects']} != set(mapping):
        raise ValueError('核心与扩展项目范围不一致，请人工核对')
    return check_project(root, area, [], [])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--business-root', required=True, type=Path)
    parser.add_argument('--core-data', type=Path, help='核对已有索引或建档时必填，省略时只确认未建索引')
    parser.add_argument('--initialize', action='store_true', help='仅在全新资料区创建扩展项目索引')
    args = parser.parse_args()
    try:
        result = run(args.business_root, args.core_data, args.initialize)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        # Only an explicit probe without a core index may succeed in request-only mode.
        sys.exit(int(args.core_data is not None and result['status'] != 'ready'))
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
