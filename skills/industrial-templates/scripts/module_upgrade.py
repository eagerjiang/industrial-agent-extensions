"""Upgrade a registered HMI component from verified local templates, keeping the project pin."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import industry
import verification
import industry_modules
import industry_resources
from entry_merge import merge_lines
from workspace_data import area_path, business_root, check_project, indexed_path, read_manifest, workspace_roots
from workspace_data import workspace_context

# Only the isolated history chart has a reviewed file and dependency boundary so far.
COMPONENT = 'registration-history'
TARGET = 'src/components/RegistrationHistoryChart.vue'
PACKS = ('registration', 'history', 'preparation', 'engineering')
DEPENDENCIES = (
    'src/components/charts/HmiChart.vue', 'src/components/charts/options.ts',
    'src/components/charts/runtime.ts', 'src/domain/processEngineering.ts', 'src/i18n/index.ts',
)
CONSUMER = 'src/components/RegistrationMonitor.vue'
LIMIT = 512 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ordinary(path):
    if path.is_symlink() or path.resolve() != path:
        raise ValueError('升级路径不能包含符号链接')
    return path


def read(path):
    if not ordinary(path).is_file() or path.stat().st_size > LIMIT:
        raise ValueError('模块文件缺失或超限 ' + path.name)
    return path.read_bytes()


def context(root, project, roots):
    area = area_path(root)
    manifest = read_manifest(root, area)
    ownership = workspace_context(root, area, manifest, roots)
    if ownership['issues']:
        raise ValueError('；'.join(ownership['issues']))
    found = [p for p in manifest['projects'] if 'workspace' not in p and p['path'] == project]
    if (len(found) != 1 or project != Path(project).as_posix()
            or indexed_path(root, found[0], roots) != ordinary(root / project)):
        raise ValueError('请指定当前业务根内唯一登记的项目相对路径')
    folder = root / project
    if not folder.is_dir() or folder.is_relative_to(industry.PLUGIN):
        raise ValueError('目标项目缺失或位于插件内')
    identity = {'project': project, 'component': COMPONENT, 'path': TARGET, 'industry': 'gravure'}
    store = ordinary(area / 'upgrades' / industry.digest(identity))
    state = industry.load_plan(ordinary(store / 'state.json'))
    if state and state['identity'] != identity:
        raise ValueError('模块记录与目标工程不匹配')
    return area, folder, store, state, identity, found[0].get('revision')


def snapshot(path, data):
    if ordinary(path).exists():
        if read(path) != data:
            raise ValueError('恢复副本已变化')
        return
    with path.open('xb') as f:
        os.chmod(path, 0o600)
        f.write(data)


def replace(path, expected, content):
    """Stage beside the target. Never write through a changed path or a symlink."""
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / 'candidate'
        staged.write_bytes(content)
        staged.chmod(path.stat().st_mode & 0o777)
        if read(path) != expected:
            raise ValueError('目标文件已变化，请重新比较')
        staged.replace(path)


def compatibility(folder):
    consumer = read(folder / CONSUMER)
    if b'./RegistrationHistoryChart.vue' not in consumer or b'<RegistrationHistoryChart' not in consumer:
        raise ValueError('套准页面没有使用已登记的历史组件，请先核实实际消费者')
    deps = {name: sha(read(folder / name)) for name in DEPENDENCIES}
    return deps, sha(consumer)


def template(item, protected, old, pack, version):
    # No discovery or fetch here. Fetch each reviewed release separately through industry.py.
    if pack not in PACKS or not version:
        raise ValueError('需要已支持的来源模块和明确版本')
    _, receipt = industry_resources.load(item, industry.PLUGIN, protected, old, version, module=pack)
    base = Path(receipt['directory']) / industry_modules.PATHS[pack][0] / 'assets/starter'
    data = read(base / TARGET)
    deps, _ = compatibility(base)
    release = item['releases'][version]
    origin = {'module': pack, 'version': version, 'moduleSha256': release['modules'][pack]['sha256'],
              'fileSha256': sha(data), 'dependencies': deps}
    return origin, data


def merge(base, local, incoming):
    def lines(data):
        value = data.decode('utf-8-sig').replace('\r\n', '\n')
        if '\x00' in value or len(value.splitlines()) > 4000 or '\r' in value:
            raise ValueError('只支持有界的 UTF-8 文本组件')
        return value

    if b'\r\n' in local and b'\n' in local.replace(b'\r\n', b''):
        raise ValueError('客户文件换行符混用，请逐项核实')
    before, current, after = map(lines, (base, local, incoming))
    def imports(text):
        return re.findall(r'^\s*import\b[^;]+;', text, flags=re.M)

    if imports(before) != imports(after) or imports(before) != imports(current):
        raise ValueError('组件依赖声明发生变化，请先核对兼容性')
    merged, _, conflicts = merge_lines(before, current, after)
    if b'\r\n' in local:
        merged = merged.replace('\n', '\r\n')
    content = merged.encode('utf-8-sig' if local.startswith(b'\xef\xbb\xbf') else 'utf-8')
    if len(content) > LIMIT:
        raise ValueError('合并后文件超限')
    return content, conflicts


def recover(target, store, state, token, current):
    pending = state.get('pending')
    last = state['history'][-1] if state['history'] else None
    change = pending or (last if last and last['status'] == 'verified' else None)
    if not change or token != change['token'] or not re.fullmatch('[a-f0-9]{64}', change['before']):
        raise ValueError('没有匹配的待验收或最近成功升级记录')
    if sha(current) not in (change['after'], change['before']):
        raise ValueError('升级后客户又有修改，保留现场，需三方比较后恢复')
    backup = read(store / (change['before'] + '.blob'))
    if sha(backup) != change['before']:
        raise ValueError('恢复副本校验失败')
    if current != backup:
        replace(target, current, backup)
    event = {**change, 'status': 'restored'}
    updated = {**state, 'active': change['base'], 'pending': None, 'history': [*state['history'], event]}
    industry.save_plan(store / 'state.json', state, updated)
    return event


def run(action, root, project, *, pack=None, version=None, token=None, evidence=None, checks=None, roots=None):
    roots = roots or {}
    area, folder, store, state, identity, revision = context(root, project, roots)
    target = folder / TARGET
    local = read(target)
    journal = store / 'state.json'
    if action == 'status':
        return {'identity': identity, 'current': sha(local), 'active': state.get('active'),
                'pending': state.get('pending'), 'history': state.get('history', [])}
    if not state and action != 'record':
        raise ValueError('缺少已采用模块的基线，请从原始版本核实后登记，不能直接覆盖')
    if action == 'restore':
        # Recovery must remain possible when the server, cache or project preflight is unavailable.
        return recover(target, store, state, token, local)
    pending = state.get('pending')
    if pending and action not in ('accept', 'verify'):
        raise ValueError('上次变更尚未验收，请先核对或恢复')
    if action in ('accept', 'verify') and (not pending or token != pending['token'] or sha(local) != pending['after']):
        raise ValueError('待验收内容或凭据已变化，请核实当前文件')
    missing = check_project(root, area, [], [], roots=roots)['missing']
    if missing:
        raise ValueError('请先完成工程预检：' + '，'.join(missing))
    old = industry.load_plan(area / industry.PLAN)
    if old and old['industry'] != 'gravure':
        raise ValueError('当前工程行业与模块不匹配')
    if old:
        check = industry.run('check', root, roots)
        if check['errors']:
            raise ValueError('原有行业模型需要核实：' + '，'.join(check['errors']))
    protected = (root, *roots.values())
    registry, origins, _ = industry.catalog(protected)
    item = industry.select('gravure', external=True, registry=registry, origins=origins)
    plugin = industry_resources.plugin_version(industry.PLUGIN)
    deps, consumer = compatibility(folder)
    if action == 'record':
        if state:
            raise ValueError('已有模块记录，不覆盖原有基线')
        origin, original = template(item, protected, old, pack, version)
        if local != original or deps != origin['dependencies']:
            raise ValueError('当前文件或依赖与原始版本不符，请使用可信初始记录逐项核实')
        state = {'schemaVersion': 1, 'identity': identity, 'active': origin, 'history': [], 'pending': None,
                 'initial': {'pluginVersion': plugin, 'demoRevision': revision, 'template': origin}}
        store.mkdir(mode=0o700, parents=True, exist_ok=True)
        industry.save_plan(journal, {}, state)
        return state
    active = state['active']
    if pack and pack != active['module']:
        raise ValueError('不能跨来源模块拼接模板')
    pack = active['module']
    if action in ('accept', 'verify'):
        if (deps != pending['incoming']['dependencies'] or consumer != pending['consumer']
                or pending['pluginVersion'] != plugin or pending['demoRevision'] != revision):
            raise ValueError('验收依据已变化，请重新核对依赖及版本')
        binding = {'identity': identity, 'pending': pending}
        if action == 'verify':
            return verification.execute(root, project, binding, checks)
        receipt = verification.validate(root, project, binding, evidence)
        event = {**pending, 'status': 'verified', 'evidence': receipt}
        updated = {**state, 'active': pending['incoming'], 'pending': None, 'history': [*state['history'], event]}
        industry.save_plan(journal, state, updated)
        return event
    if action not in ('plan', 'apply') or not version or (
            industry_resources.version(version) <= industry_resources.version(active['version'])):
        raise ValueError('升级需要更高的明确版本，恢复请使用 restore')
    base, original = template(item, protected, old, pack, active['version'])
    incoming, new = template(item, protected, old, pack, version)
    if active != base or deps != base['dependencies'] or deps != incoming['dependencies']:
        raise ValueError('基线或共享依赖已变化，先核实兼容性，不自动覆盖其他功能')
    merged, conflicts = merge(original, local, new)
    plan = {'identity': identity, 'demoRevision': revision, 'pluginVersion': plugin,
            'base': base, 'incoming': incoming, 'consumer': consumer, 'before': sha(local),
            'customerModified': local != original, 'after': sha(merged) if not conflicts else None,
            'conflictLines': conflicts}
    plan['token'] = industry.digest([plan, len(state['history'])])
    if action == 'plan':
        return {**plan, 'status': 'conflict' if conflicts else 'ready'}
    if conflicts or token != plan['token']:
        raise ValueError('存在冲突或预览后文件已变化，保留客户内容，请重新比较')
    snapshot(store / (plan['before'] + '.blob'), local)
    snapshot(store / (plan['after'] + '.blob'), merged)
    pending = {**plan, 'status': 'pending'}
    staged = {**state, 'pending': pending}
    industry.save_plan(journal, state, staged)
    try:
        if local != merged:
            replace(target, local, merged)
        if read(target) != merged:
            raise ValueError('写入后内容与计划不符')
    except (OSError, ValueError):
        recover(target, store, staged, token, read(target))
        raise
    return pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status', 'record', 'plan', 'apply', 'verify', 'accept', 'restore'))
    parser.add_argument('--business-root', type=Path, required=True)
    parser.add_argument('--workspace-root', action='append', default=[])
    parser.add_argument('--project', required=True, help='已登记的业务根内项目相对路径')
    parser.add_argument('--component', required=True, choices=(COMPONENT,))
    parser.add_argument('--pack', choices=PACKS)
    parser.add_argument('--version')
    parser.add_argument('--token', help='本次 plan 返回的内容摘要')
    parser.add_argument('--evidence', help='verify 返回的本业务根内验证记录相对路径')
    parser.add_argument('--checks', help='项目内验证定义 JSON 的相对路径，仅 verify 使用')
    args = parser.parse_args()
    try:
        result = run(args.action, business_root(args.business_root), args.project,
                     roots=workspace_roots(args.workspace_root), pack=args.pack,
                     version=args.version, token=args.token, evidence=args.evidence, checks=args.checks)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(result.get('status') in ('conflict', 'failed', 'blocked'))
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
