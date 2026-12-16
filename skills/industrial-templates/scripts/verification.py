"""Execute local project checks and bind raw results to the inputs they actually tested.

This is an auditable local receipt, not authentication against a writer who can forge
both records and logs. Test adequacy still requires review of the declared checks.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import uuid

SKIP = {'.git', '.industrial-agent', 'node_modules', '__pycache__', '.cache', 'coverage'}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def local(root, name):
    if not isinstance(name, str) or not name or Path(name).is_absolute() or '..' in Path(name).parts:
        raise ValueError('验证路径必须在当前工程内')
    path = root / name
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError('验证路径不能包含符号链接')
    return path


def fingerprint(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError('验证文件缺失或不是普通文件：' + path.name)
    return {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'mode': path.stat().st_mode & 0o777}


def tree(folder, excluded=()):
    result = {}
    for current, dirs, files in os.walk(folder, followlinks=False):
        parent = Path(current)
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not any(
            (parent / d).is_relative_to(folder / p) for p in excluded))
        for name in dirs:
            if (parent / name).is_symlink():
                raise ValueError('验证源码目录不能包含符号链接')
        for name in sorted(files):
            path = parent / name
            if any(path.is_relative_to(folder / p) for p in excluded):
                continue
            result[path.relative_to(folder).as_posix()] = fingerprint(path)
    return result


def definition(folder, name):
    path = local(folder, name)
    value = json.loads(path.read_text())
    checks, outputs = value.get('checks'), value.get('outputs')
    if (value.get('schemaVersion') != 1 or not isinstance(checks, list) or not checks
            or not isinstance(outputs, list) or not outputs):
        raise ValueError('验证定义需要 checks 和 outputs')
    ids = set()
    for check in checks:
        command = check.get('argv')
        if (not isinstance(check.get('id'), str) or not check['id'] or check['id'] in ids
                or check.get('kind') not in ('static', 'build', 'interaction')
                or not isinstance(command, list) or not command
                or any(not isinstance(arg, str) or not arg or '\x00' in arg for arg in command)
                or not isinstance(check.get('timeout', 180), int)
                or not 1 <= check.get('timeout', 180) <= 900):
            raise ValueError('验证命令、种类、标识或超时无效')
        ids.add(check['id'])
    kinds = [c['kind'] for c in checks]
    if 'interaction' in kinds and ('build' not in kinds or kinds.index('interaction') < max(i for i, k in enumerate(kinds) if k == 'build')):
        raise ValueError('交互验证必须在构建成功之后执行')
    for output in outputs:
        local(folder, output)
        # Only declared generated directories may be omitted from source binding.
        if output not in ('dist', 'build', 'out'):
            raise ValueError('outputs 只支持 dist/build/out 构建目录')
    return value


def outputs_snapshot(folder, outputs):
    result = {}
    for name in outputs:
        path = local(folder, name)
        files = tree(path) if path.is_dir() else {}
        if not files:
            raise ValueError('缺少实际构建产物：' + name)
        result[name] = files
    return result


def scope(root, project, context):
    stat = root.stat()
    return {'root': {'device': stat.st_dev, 'inode': stat.st_ino}, 'project': project,
            'context': context, 'manifest': fingerprint(local(root, '.industrial-agent/project.json'))}


def save(path, data):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w') as stream:
        os.chmod(tmp, 0o600)
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    tmp.replace(path)


def execute(root, project, context, checks):
    folder = local(root, project)
    spec = definition(folder, checks)
    identity = uuid.uuid4().hex
    store = local(root, '.industrial-agent/verification/' + identity)
    store.mkdir(parents=True, mode=0o700)
    path = store / 'result.json'
    record = {'schemaVersion': 1, 'id': identity, 'scope': scope(root, project, context),
              'definitionPath': checks, 'definition': spec, 'source': tree(folder, spec['outputs']),
              'startedNs': time.time_ns(), 'status': 'running', 'checks': []}
    save(path, record)
    for index, check in enumerate(spec['checks']):
        result = {**check, 'cwd': project, 'startedNs': time.time_ns(), 'status': 'running'}
        record['checks'].append(result)
        save(path, record)
        log = store / f'{index}.log'
        with log.open('wb') as stream:
            os.chmod(log, 0o600)
            try:
                process = subprocess.Popen(check['argv'], cwd=folder, stdout=stream, stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL, start_new_session=True)
                try:
                    result['exitCode'] = process.wait(timeout=check.get('timeout', 180))
                    result['status'] = 'passed' if result['exitCode'] == 0 else 'failed'
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    result.update(status='blocked', exitCode=process.returncode, reason='timeout')
            except OSError as error:
                stream.write(str(error).encode())
                result.update(status='blocked', exitCode=None, reason='command unavailable')
        result.update(finishedNs=time.time_ns(), log=log.name, logFingerprint=fingerprint(log))
        if result['status'] == 'passed' and check['kind'] == 'build':
            try:
                record['builtOutputs'] = outputs_snapshot(folder, spec['outputs'])
            except (ValueError, OSError) as error:
                result.update(status='failed', reason=str(error))
        save(path, record)
        if result['status'] != 'passed':
            break
    record.update(finishedNs=time.time_ns(), status='failed')
    try:
        record['outputs'] = outputs_snapshot(folder, spec['outputs'])
        if record.get('builtOutputs') != record['outputs'] and any(c['kind'] == 'build' for c in spec['checks']):
            raise ValueError('构建后产物在交互检查期间变化，需要重新执行')
        stable = record['source'] == tree(folder, spec['outputs']) and record['scope'] == scope(root, project, context)
        if not stable:
            record['reason'] = '测试期间工程发生变化，需要重新执行'
        elif len(record['checks']) == len(spec['checks']) and all(c['status'] == 'passed' for c in record['checks']):
            record['status'] = 'passed'
    except (ValueError, OSError) as error:
        record['reason'] = str(error)
    save(path, record)
    return {'status': record['status'], 'evidence': path.relative_to(root).as_posix(), 'checks': record['checks'],
            'reason': record.get('reason')}


def validate(root, project, context, evidence):
    if not evidence:
        raise ValueError('回归签收需要本次实际执行的验证记录路径')
    path = local(root, evidence)
    base = local(root, '.industrial-agent/verification')
    if path.parent.parent != base or path.name != 'result.json':
        raise ValueError('回归证据不是当前工程的验证记录')
    record = json.loads(path.read_text())
    folder = local(root, project)
    spec = definition(folder, record['definitionPath'])
    if (record.get('schemaVersion') != 1 or record.get('status') != 'passed'
            or record.get('scope') != scope(root, project, context) or record.get('definition') != spec
            or record.get('source') != tree(folder, spec['outputs'])
            or record.get('outputs') != outputs_snapshot(folder, spec['outputs'])):
        raise ValueError('回归证据失败、过期或不属于当前工程及版本，请重新验证')
    results = record.get('checks', [])
    if len(results) != len(spec['checks']) or not {'build', 'interaction'} <= {c['kind'] for c in spec['checks']}:
        raise ValueError('回归签收需要实际构建和交互检查，静态检查不足')
    for expected, actual in zip(spec['checks'], results):
        if (any(actual.get(k) != v for k, v in expected.items()) or actual.get('status') != 'passed'
                or actual.get('exitCode') != 0 or actual.get('cwd') != project
                or fingerprint(local(path.parent, actual['log'])) != actual['logFingerprint']):
            raise ValueError('回归命令未通过或原始日志已变化')
    return {'path': evidence, 'sha256': fingerprint(path)['sha256'], 'checks': [c['id'] for c in results]}
