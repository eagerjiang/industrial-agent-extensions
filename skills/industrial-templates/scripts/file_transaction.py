"""Recoverable local file batches. Journals and backups stay in the business root."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import uuid

STORE = '.industrial-agent/transactions'
TERMINAL = {'committed', 'restored'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked(root, name):
    parts = Path(name).parts
    if (not isinstance(name, str) or not parts or Path(name).is_absolute()
            or '..' in parts or '\\' in name or Path(name).as_posix() != name
            or '.git' in parts):
        raise ValueError('事务路径必须是业务根内普通相对路径')
    path = root / name
    for parent in [path, *path.parents]:
        if parent == root:
            break
        if parent.is_symlink():
            raise ValueError('事务不沿符号链接读写：' + name)
    return path


def fingerprint(path):
    if not path.exists():
        return None
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('事务只接受无硬链接的普通文件：' + str(path))
    return {'sha256': digest(path.read_bytes()), 'mode': stat.S_IMODE(info.st_mode)}


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, content, mode=0o600, expected=None, stage_dir=None):
    """The caller owns the transaction lock; compare again immediately before replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.ia-write-', dir=stage_dir or path.parent)
    try:
        with os.fdopen(fd, 'wb') as file:
            os.fchmod(file.fileno(), mode)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        if expected is not None and fingerprint(path) != expected[0]:
            raise ValueError('写入前文件已变化，保留现场：' + str(path))
        os.replace(temp, path)
        sync_dir(path.parent)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def store(root):
    return checked(root, STORE)


@contextmanager
def locked(root):
    # Fail before mutation on hosts without an available process-lock implementation.
    if os.name != 'posix':
        raise ValueError('当前宿主尚未支持文件事务进程锁，未修改业务文件')
    import fcntl
    folder = store(root)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = checked(root, STORE + '/writer.lock')
    with path.open('a+b') as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('已有批量写入正在执行，请先查看事务状态') from error
        try:
            yield
        finally:
            fcntl.flock(file, fcntl.LOCK_UN)


def binding(root):
    info = root.stat()
    return {'device': info.st_dev, 'inode': info.st_ino}


def save(root, record):
    path = checked(root, f'{STORE}/{record["id"]}/state.json')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic(path, (json.dumps(record, ensure_ascii=False, indent=2) + '\n').encode())


def load(root, identity):
    if not re.fullmatch('[0-9a-f]{32}', identity):
        raise ValueError('事务编号无效')
    record = json.loads(checked(root, f'{STORE}/{identity}/state.json').read_text())
    plan = record['plan']
    if (record.get('schemaVersion') != 1 or record.get('id') != identity
            or record.get('binding') != binding(root)
            or digest(json.dumps(plan, sort_keys=True).encode()) != record['planSha256']):
        raise ValueError('事务记录或所属业务根已变化，保留现场核实')
    paths = [e['path'] for e in plan['files']]
    if len(paths) != len(set(paths)) or (plan['receipt'] and paths[-1] != plan['receipt']):
        raise ValueError('事务顺序或回执位置无效')
    for name in [*paths, *plan['guards']]:
        target(root, name)
    return record


def target(root, name):
    if name == STORE or name.startswith(STORE + '/'):
        raise ValueError('业务变更不能覆盖事务记录')
    return checked(root, name)


def records(root):
    folder = store(root)
    if not folder.exists():
        return []
    result = []
    for path in sorted(folder.iterdir()):
        if path.name == 'writer.lock':
            continue
        if path.is_symlink() or not path.is_dir():
            raise ValueError('事务目录中存在不明内容，需核实：' + path.name)
        result.append(load(root, path.name))
    return result


def assert_ready(root):
    pending = [r['id'] for r in records(root) if r['status'] not in TERMINAL]
    if pending:
        raise ValueError('存在未完成事务 ' + ', '.join(pending)
                         + '；先用 file_transaction.py status，再按任务选择 resume 或 restore')


def inspect(root, record):
    files = []
    for item in record['plan']['files']:
        actual = fingerprint(target(root, item['path']))
        position = 'before' if actual == item['before'] else 'after' if actual == item['after'] else 'conflict'
        files.append({'path': item['path'], 'position': position, 'actual': actual})
    guards = [name for name, expected in record['plan']['guards'].items()
              if fingerprint(target(root, name)) != expected]
    return {'id': record['id'], 'status': record['status'], 'files': files,
            'conflicts': [f['path'] for f in files if f['position'] == 'conflict'],
            'changedGuards': guards, 'receipt': record['plan']['receipt']}


def blob(root, record, item):
    path = checked(root, f'{STORE}/{record["id"]}/{item["sha256"]}.blob')
    data = path.read_bytes()
    if digest(data) != item['sha256']:
        raise ValueError('恢复副本摘要不匹配，未采用：' + path.name)
    return data


def resume_locked(root, record):
    if record['status'] == 'restored':
        raise ValueError('事务已经恢复，继续任务需重新规划')
    report = inspect(root, record)
    if report['conflicts'] or report['changedGuards']:
        record['status'] = 'conflict'; save(root, record)
        return inspect(root, record)
    # Verify every recovery/input blob before making another business write.
    for item in record['plan']['files']:
        blob(root, record, item['after'])
        if item['before']:
            blob(root, record, item['before'])
    record['status'] = 'applying'; save(root, record)
    try:
        for item in record['plan']['files']:
            path = target(root, item['path'])
            actual = fingerprint(path)
            if actual == item['after']:
                continue
            if actual != item['before']:
                raise ValueError('写入前客户文件变化：' + item['path'])
            if item['path'] == record['plan']['receipt']:
                latest = inspect(root, record)
                if latest['conflicts'] or latest['changedGuards'] or any(
                        f['position'] != 'after' for f in latest['files'][:-1]):
                    raise ValueError('回执前核对失败，不能标记完成')
            if path.exists() and not path.stat().st_mode & 0o222:
                raise PermissionError('目标文件不可写：' + item['path'])
            atomic(path, blob(root, record, item['after']), item['after']['mode'], [actual],
                   checked(root, f'{STORE}/{record["id"]}'))
            record['lastWritten'] = item['path']; save(root, record)
        final = inspect(root, record)
        if final['changedGuards'] or any(f['position'] != 'after' for f in final['files']):
            raise ValueError('写入后内容发生变化，未标记完成')
        record['status'] = 'committed'; save(root, record)
    except (OSError, ValueError):
        record['status'] = 'interrupted'
        try:
            save(root, record)
        except OSError:
            pass  # The last durable record still says applying, never success.
        raise
    return inspect(root, record)


def apply(root, changes, *, receipt=None, guards=None, expected=None):
    root = Path(root).resolve()
    if not changes:
        return {'status': 'unchanged', 'files': []}
    with locked(root):
        assert_ready(root)
        if receipt is not None and receipt not in changes:
            raise ValueError('回执必须包含在本次变更内')
        entries, contents = [], {}
        names = [n for n in changes if n != receipt] + ([receipt] if receipt else [])
        for name in names:
            path = target(root, name); before = fingerprint(path)
            if expected is not None and (name not in expected or before != expected[name]):
                raise ValueError('预览后文件已变化，未写入：' + name)
            parent = path.parent
            while not parent.exists():
                parent = parent.parent
            if parent.stat().st_dev != store(root).stat().st_dev:
                raise ValueError('跨文件系统事务暂不支持，未写入：' + name)
            data = changes[name].encode() if isinstance(changes[name], str) else changes[name]
            after = {'sha256': digest(data), 'mode': before['mode'] if before else 0o644}
            if before == after:
                continue
            if before:
                previous = path.read_bytes()
                if digest(previous) != before['sha256']:
                    raise ValueError('准备备份时文件变化：' + name)
                contents[before['sha256']] = previous
            contents[after['sha256']] = data
            entries.append({'path': name, 'before': before, 'after': after})
        if not entries:
            return {'status': 'unchanged', 'files': []}
        if receipt and entries[-1]['path'] != receipt:
            raise ValueError('回执没有变化，不能代表本次事务')
        fixed_guards = {n: fingerprint(target(root, n)) for n in (guards or []) if n not in names}
        if isinstance(guards, dict) and any(fixed_guards[n] != guards[n] for n in fixed_guards):
            raise ValueError('预览后业务依据已变化，未写入')
        plan = {'files': entries, 'receipt': receipt, 'guards': fixed_guards}
        record = {'schemaVersion': 1, 'id': uuid.uuid4().hex, 'binding': binding(root),
                  'status': 'preparing', 'createdNs': time.time_ns(), 'plan': plan,
                  'planSha256': digest(json.dumps(plan, sort_keys=True).encode())}
        save(root, record)
        for sha, data in contents.items():
            atomic(checked(root, f'{STORE}/{record["id"]}/{sha}.blob'), data)
        record['status'] = 'prepared'; save(root, record)
        return resume_locked(root, record)


def recover(root, identity, action):
    root = Path(root).resolve()
    with locked(root):
        record = load(root, identity)
        other = [r for r in records(root) if r['id'] != identity and r['status'] not in TERMINAL]
        if other:
            raise ValueError('还有其他未完成事务，先核实写入归属')
        paths = {item['path'] for item in record['plan']['files']}
        if any(r['createdNs'] > record['createdNs'] and r['status'] != 'restored'
               and paths.intersection(i['path'] for i in r['plan']['files']) for r in records(root)):
            raise ValueError('后续事务已使用这些文件，不能恢复旧事务')
        if action == 'resume':
            return resume_locked(root, record)
        if action != 'restore':
            raise ValueError('不支持的恢复动作')
        # Newer customer edits are conflicts; restore only paths still at our after image.
        report = inspect(root, record)
        for item, observed in zip(record['plan']['files'], report['files']):
            if observed['position'] == 'after' and item['before']:
                blob(root, record, item['before'])
        record['status'] = 'restoring'; save(root, record)
        for item in reversed(record['plan']['files']):
            path = target(root, item['path']); actual = fingerprint(path)
            if actual == item['before'] or actual != item['after']:
                continue
            if item['before']:
                atomic(path, blob(root, record, item['before']), item['before']['mode'], [actual],
                       checked(root, f'{STORE}/{record["id"]}'))
            elif fingerprint(path) == item['after']:
                path.unlink(); sync_dir(path.parent)
        final = inspect(root, record)
        record['status'] = 'conflict' if final['conflicts'] else 'restored'
        save(root, record)
        return inspect(root, record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['status', 'resume', 'restore'])
    parser.add_argument('--business-root', type=Path, required=True)
    parser.add_argument('--transaction')
    args = parser.parse_args()
    try:
        root = args.business_root.resolve()
        if args.action == 'status':
            data = [inspect(root, r) for r in records(root)
                    if not args.transaction or r['id'] == args.transaction]
            print(json.dumps({'transactions': data}, ensure_ascii=False, indent=2))
            return 0
        if not args.transaction:
            raise ValueError('恢复或续接需要明确 --transaction 编号')
        result = recover(root, args.transaction, args.action)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(result['status'] == 'conflict')
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
