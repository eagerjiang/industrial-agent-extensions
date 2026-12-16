"""Local checksummed plans and module receipts."""
import hashlib
import json
import tempfile
from pathlib import Path


def encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(data):
    return hashlib.sha256(encoded(data).encode()).hexdigest()


def load_plan(path):
    if path.is_symlink():
        raise ValueError('模型路径不能使用符号链接')
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding='utf-8'))
    checksum = data.pop('checksum', None) if isinstance(data, dict) else None
    if not checksum or checksum != digest(data) or data.get('schemaVersion') != 1:
        raise ValueError('保留已有文件，行业模型已被手工编辑或格式不匹配')
    return data


def save_plan(path, old, plan):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False) as stream:
        json.dump({**plan, 'checksum': digest(plan)}, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    if load_plan(path) != old:
        raise ValueError('模型已变化，请重新核实')
    Path(stream.name).replace(path)


def module_records(area):
    """Only read local receipts, never enumerate customer source or recovery snapshots."""
    folder = area / 'upgrades'
    if folder.resolve() != folder:
        raise ValueError('模块记录目录不能使用符号链接')
    records = []
    if folder.is_dir():
        for path in sorted(folder.glob('*/state.json')):
            if path.resolve() != path:
                raise ValueError('模块记录路径异常')
            data = load_plan(path)
            if (digest(data.get('identity')) != path.parent.name
                    or not all(isinstance(data.get(k), dict) for k in ('identity', 'initial', 'active'))):
                raise ValueError('请核对工程模块记录')
            records.append(data)
    return records
