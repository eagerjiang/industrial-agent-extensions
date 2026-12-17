"""按需只读复查工程职责、ServiceCom 静态证据或基线。仿真适配结论仅供参考。"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import adaptation
import core_bridge
import data_flow
from engineering_profile import inventory, identify, parse, MAX_FILE
from records import digest
from workspace_data import business_root, directory_binding

VERSION = 1
NAMES = ('engineering-profile', 'development-rules', 'data-flows', 'adaptation-plan', 'validation-report')


def core_index(root, area, projects, errors):
    if area.is_symlink() or not area.is_absolute() or area.resolve() != area:
        raise ValueError('请使用独立资料区绝对路径')
    manifest = area / 'project.json'
    if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > MAX_FILE:
        raise ValueError('主档案缺失或无效')
    record = parse(manifest.read_text(encoding='utf8'))
    registered = core_bridge.projects(root, area)
    for project in projects:
        if not set(project.roles).difference({'frontend', 'unknown', 'standalone-candidate', 'auxiliary-candidate'}):
            continue
        if root / project.folder not in registered:
            errors.append('主档案漏登业务工程 ' + project.folder)
    pages = [manifest, area / record['overview'], *registered.values()]
    fingerprints = {}
    for p in pages:
        if p.stat().st_size > MAX_FILE:
            raise ValueError('主档案文件超过上限')
        fingerprints[p.relative_to(area).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return digest([directory_binding(area), fingerprints])


def inspect_engineering(path, core=None):
    """Keep scanned text and source blockers local, separate from simulation requirements."""
    root = business_root(path)
    errors, warnings = [], []
    files, hashes = inventory(root, errors)
    projects, profile = identify(files, errors)
    registered = None
    if core:
        registered = core_index(root, core, projects, errors)
    else:
        warnings.append('仅源码探查，尚未验证主工程档案')
    targets = adaptation.select(projects, errors, warnings)
    flows = data_flow.trace(targets, errors, warnings)
    source_errors = errors.copy()
    plan = adaptation.plan(projects, targets, flows, errors)
    docs = {'engineering-profile':dict(projects=profile, sources=hashes, core=registered),
            'development-rules':dict(projects={p.folder:p.rules for p in projects}),
            'data-flows':flows, 'adaptation-plan':plan,
            'validation-report':dict(errors=errors, warnings=warnings, coreCompared=bool(core),
                unverified=['实际工艺', '命令独立回读', '编译与运行', 'IDE 自动接入', '生产控制'])}
    binding = digest([str(root), directory_binding(root)])
    fingerprint = digest([hashes, registered])
    for data in docs.values():
        data.update(schemaVersion=VERSION, binding=binding, fingerprint=fingerprint)
    return docs, files, source_errors


def assess(path, core=None):
    return inspect_engineering(path, core)[0]


def compare(docs, base):
    if base.is_symlink() or not base.is_dir() or base.resolve() != base.absolute():
        raise ValueError('基线需为独立的普通目录')
    previous = {}
    for name in NAMES:
        p = base / (name + '.json')
        if p.is_symlink() or not p.is_file() or p.stat().st_size > 16 * 1024 * 1024:
            raise ValueError('基线不完整或超出限制')
        value = parse(p.read_text(encoding='utf8'))
        if not isinstance(value, dict) or value.get('schemaVersion') != VERSION:
            raise ValueError('快照版本不兼容')
        if value.get('binding') != docs[name]['binding']:
            raise ValueError('快照业务根不一致，拒绝跨工程复用')
        previous[name] = value
    old = previous['engineering-profile'].get('sources')
    new = docs['engineering-profile']['sources']
    if not isinstance(old, dict):
        raise ValueError('快照缺少输入摘要')
    return dict(added=sorted(new.keys()-old.keys()), removed=sorted(old.keys()-new.keys()),
                changed=sorted(k for k in new.keys() & old.keys() if new[k] != old[k]),
                stale=digest(docs) != digest(previous))


def review_engineering(path, core=None, baseline=None):
    """Keep CLI guidance outside the five v1 records and never serialize scanned text."""
    docs, files, source_errors = inspect_engineering(path, core)
    delta = compare(docs, baseline) if baseline else None
    if delta and delta['stale']:
        message = '快照已失效，需核实变化；未保存或覆盖基线'
        source_errors.append(message)
        docs['validation-report']['errors'].append(message)
        docs['adaptation-plan'].update(candidate=None, nextStep='重新核对输入与档案')
    guidance = dict(advisoryOnly=True, sourceErrors=source_errors, delta=delta)
    return docs, files, guidance


def save(docs, destination, root, core):
    target = destination.absolute()
    if target.resolve() != target or any(target.is_relative_to(parent.resolve())
                                         for parent in (root, core) if parent):
        raise ValueError('输出需要在业务根和主资料区之外的全新目录')
    target.mkdir(mode=0o700, exist_ok=False)
    for name in NAMES:
        with (target / (name + '.json')).open('x', encoding='utf8') as f:
            json.dump(docs[name], f, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
            f.write('\n')


def add_review_arguments(parser):
    parser.add_argument('--business-root', type=Path, required=True, help='已确认且获准扫描的单一业务根')
    parser.add_argument('--core-data', type=Path, help='已有且已核实的同工程主档案绝对路径')
    parser.add_argument('--baseline', type=Path, help='复查同一业务根的五份快照')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_review_arguments(parser)
    parser.add_argument('--output', type=Path, help='按需保存到业务根和主档案外的新目录，默认只输出到终端')
    args = parser.parse_args()
    try:
        docs, _, guidance = review_engineering(args.business_root, args.core_data, args.baseline)
        delta = guidance['delta']
        if args.output and not (delta and delta['stale']):
            save(docs, args.output, args.business_root, args.core_data)
        print(json.dumps(dict(records=docs, **guidance), ensure_ascii=False, allow_nan=False))
        return int(bool(docs['validation-report']['errors']))
    except (ValueError, TypeError, OSError, KeyError, RecursionError) as exc:
        reason = str(exc) if type(exc) is ValueError else '输入、快照或文件访问无效，请核实后重试'
        print(json.dumps(dict(error=reason), ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
