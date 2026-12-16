"""Read-only semantic comparison of host-normalized point metadata, independent of industry."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from workspace_data import business_root, relative_path, area_path, read_manifest, workspace_context, workspace_roots
from industry_sources import unique_object, MAX_BYTES, excluded

REQUIRED = ('oid', 'sid', 'type', 'is_read_only')
SEMANTICS = ('unit', 'multiplier', 'offset')
TYPES = {'BOOL', 'INT8', 'UINT8', 'INT16', 'UINT16', 'INT32', 'UINT32', 'INT64', 'UINT64',
         'FLOAT', 'DOUBLE', 'FLOAT32', 'FLOAT64', 'STRING'}


def finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def validate_points(points, *, complete=False, label='点表'):
    issues, identities = [], {}
    def issue(name, field, reason):
        issues.append({'source': label, 'point': name, 'field': field, 'reason': reason})
    if not isinstance(points, dict) or not points:
        issue('', '', '需要非空对象名到元数据的映射')
        return issues
    for name, fields in points.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(fields, dict):
            issue(str(name), '', '对象名或元数据格式无效')
            continue
        for field in (*REQUIRED, *(SEMANTICS if complete else ())):
            if field not in fields or fields[field] is None:
                issue(name, field, '语义未给出，不能当作完整核验或自行补默认值')
        for field in ('oid', 'sid'):
            if field in fields and (type(fields[field]) is not int or fields[field] < 0):
                issue(name, field, '标识需要非负整数，布尔值不是标识')
        identity = (fields.get('oid'), fields.get('sid'))
        if all(type(value) is int and value >= 0 for value in identity):
            if identity in identities:
                issue(name, 'oid/sid', '标识与 ' + identities[identity] + ' 重复')
            identities[identity] = name
        for field in ('is_read_only', 'is_persistent'):
            if field in fields and type(fields[field]) is not bool:
                issue(name, field, '读写/持久属性需要布尔值，不能用字符串或数字代替')
        kind = fields.get('type')
        if kind is not None and (not isinstance(kind, str) or kind not in TYPES):
            issue(name, 'type', '类型未在本校验器声明范围；由宿主核实厂商定义，不猜测映射')
        unit = fields.get('unit')
        if unit is not None and not isinstance(unit, str):
            issue(name, 'unit', '单位需要字符串，不能用数字代替')
        elif complete and isinstance(unit, str) and not unit.strip():
            issue(name, 'unit', '单位为空，需核实是否无量纲或缺失')
        for field in ('multiplier', 'offset'):
            value = fields.get(field)
            if value is not None and not finite_number(value):
                issue(name, field, '换算需要有限数值，布尔值不是数值')
            elif field == 'multiplier' and value == 0:
                issue(name, field, '零倍率不能作为有效的可逆线性换算')
    return issues


def compare_points(expected, actual, *, complete=True, exact=True):
    issues = validate_points(expected, complete=complete, label='点表')
    issues += validate_points(actual, label='消费者')
    if issues:
        return issues
    for name in sorted(expected):
        if name not in actual:
            issues.append({'point': name, 'field': '', 'reason': '消费者缺少该对象'})
            continue
        for field, value in expected[name].items():
            other = actual[name].get(field)
            if field in ('multiplier', 'offset') and type(value) in (int, float) and type(other) in (int, float) and value == other:
                continue
            # Missing and null are equivalent only for explicitly unset optional vendor metadata.
            if field in SEMANTICS and value is None and other is None:
                continue
            if field not in actual[name] or json.dumps(value, sort_keys=True) != json.dumps(other, sort_keys=True):
                issues.append({'point': name, 'field': field, 'expected': value, 'actual': other,
                               'reason': '语义不一致；核实来源或提供独立的显示/写入换算证据'})
    if exact:
        for name in sorted(actual.keys() - expected.keys()):
            issues.append({'point': name, 'field': '', 'reason': '消费者存在点表范围外对象，需核实覆盖'})
    return issues


def describe(issues):
    return '；'.join(f"{item.get('source', '点表')} {item['point']}.{item['field']} {item['reason']}" for item in issues)


def read_points(root, name):
    path = relative_path(root, name)
    if excluded(Path(name)) or excluded(path.relative_to(root)):
        raise ValueError('不能读取环境、缓存、密钥或知识库作为点表原件')
    with path.open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('点表超过读取上限')
    def invalid_constant(value):
        raise ValueError('JSON 含非有限数值')
    return json.loads(data, object_pairs_hook=unique_object, parse_constant=invalid_constant), hashlib.sha256(data).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--business-root', type=Path, required=True)
    parser.add_argument('--expected', required=True, help='当前有效点表的根内相对 JSON 路径')
    parser.add_argument('--actual', required=True, help='由实际消费者回读/静态解析的根内相对 JSON 路径')
    parser.add_argument('--workspace-root', action='append', default=[])
    args = parser.parse_args(argv)
    try:
        root = business_root(args.business_root)
        area = area_path(root)
        if (area / 'project.json').exists():
            context = workspace_context(root, area, read_manifest(root, area), workspace_roots(args.workspace_root))
            if context['issues']:
                raise ValueError('；'.join(context['issues']))
        expected, expected_sha = read_points(root, args.expected)
        actual, actual_sha = read_points(root, args.actual)
        issues = compare_points(expected, actual)
        print(json.dumps({'status': 'incomplete' if issues else 'consistent', 'issues': issues,
            'expected': {'path': args.expected, 'sha256': expected_sha},
            'actual': {'path': args.actual, 'sha256': actual_sha},
            'scope': '仅核对具名元数据；不证明真实消费者已加载、公式正确、控制完成或设备反馈'}, ensure_ascii=False, indent=2))
        return int(bool(issues))
    except (ValueError, OSError) as error:
        print(json.dumps({'status': 'incomplete', 'error': str(error)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
