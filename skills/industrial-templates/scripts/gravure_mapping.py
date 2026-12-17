"""Read-only ServiceCom binding hypotheses. No control or runtime verification."""
import re
from pathlib import PurePosixPath

from data_flow import strip_c
from engineering_profile import Source
from point_contract import REQUIRED, SEMANTICS, compare_points

DIAGNOSTICS = {'rt_error.error_nr', 'rt_error.error_flag'}
SCALARS = {'number', 'boolean', 'action', 'enum', 'id'}
ROW_FIELDS = {'field', 'instance', 'key', 'expected', 'basis'}


def supported(spec):
    return spec['type'] in SCALARS and spec['kind'] in ('measurement', 'state', 'setpoint', 'request')


def source_line(files, ref):
    if not isinstance(ref, dict) or set(ref) != {'path', 'line'}:
        raise ValueError('映射缺少业务依据位置')
    path, line = ref['path'], ref['line']
    if not isinstance(path, str) or path not in files or type(line) is not int or line < 1:
        raise ValueError('业务依据必须来自本次扫描范围')
    lines = files[path].splitlines()
    if line > len(lines) or not lines[line-1].strip():
        raise ValueError('业务依据行不存在或为空')
    return lines[line-1]


def check_basis(files, basis, point, key, instance, handler):
    line = source_line(files, basis)
    sources = [*point['evidence'].values(), *point['hmiReferences'], *point['rtAssignments']]
    if handler is not None:
        source_line(files, handler)
        sources.append(handler)
    if any(ref and ref['path'] == basis['path'] for ref in sources):
        raise ValueError('不能以被核对的源码或点表导出作为独立业务依据')
    token = r'(?<![\w.])' + re.escape(key) + r'(?![\w.])'
    remaining, count = re.subn(token, ' ', line, flags=re.ASCII)
    if not count:
        raise ValueError('业务依据行缺少该点名')
    if instance is not None and not re.search(
            r'(?<![\w.-])' + re.escape(instance) + r'(?![\w.-])', remaining, re.ASCII):
        raise ValueError('业务依据行缺少独立的对象标识，需核实实例归属')


def matches_type(spec, kind):
    if spec['type'] == 'number':
        return kind not in ('STRING', 'BOOL')
    if spec['type'] in ('action', 'boolean'):
        return kind == 'BOOL'
    return spec['type'] in ('enum', 'id') and kind.startswith(('INT', 'UINT'))


def request_sites(key, point, files, flows, rt, handler):
    """Require a point-specific write declaration and a separate controller reference."""
    pattern = r"""\bkey\s*:\s*['"]""" + re.escape(key) + r"""['"]"""
    writes = []
    for ref in point['hmiReferences']:
        line = source_line(files, ref)
        for obj in re.findall(r'\{[^{}]*\}', line):
            if re.search(pattern, obj) and re.search(r'\bwriteable\s*:\s*true\b', obj):
                writes.append(ref)
    if not writes or not flows.get('writeInterface'):
        raise ValueError('缺少该点的 HMI 可写声明或写接口')
    path = handler['path']
    if (not path.endswith('.c') or not PurePosixPath(path).is_relative_to(rt)
            or path == point['evidence']['registration']['path']):
        raise ValueError('请求处理位置必须属于本次 RT')
    lines = strip_c(Source(path, files[path])).text.splitlines()
    code = lines[handler['line']-1] if handler['line'] <= len(lines) else ''
    if not re.search(r'(?<![\w.])' + re.escape(key) + r'\b(?!\s*=(?!=))', code):
        raise ValueError('未核实 RT 对请求点的读取')
    return dict(writeDeclarations=writes, writeInterface=flows['writeInterface'], handler=handler)


def check_readback(key, point, files, excluded):
    if not point['rtAssignments'] or not point['hmiReferences']:
        raise ValueError('未发现 RT 赋值或 HMI 静态引用')
    # Reject direct echoes and constants. This cannot establish runtime independence.
    dynamic = False
    pattern = r'(?<![\w.])' + re.escape(key) + r'\s*=(?!=)\s*([^;]+);'
    for ref in point['rtAssignments']:
        path = ref['path']
        code = strip_c(Source(path, files[path])).text
        for rhs in re.findall(pattern, code):
            expr = re.sub(r'\s*\.\s*', '.', rhs)
            if set(re.findall(r'\b\w+\.\w+\b', expr)) & excluded:
                raise ValueError('读回引用了请求、设定或诊断点，不能作为独立反馈')
            if re.search(r'\b[A-Za-z_]\w*\s*(?:\(|\.[A-Za-z_])', expr):
                dynamic = True
    if not dynamic:
        raise ValueError('仅有常量或未识别动态赋值，需核实读回来源')


def review_bindings(review, context, files, scopes, fields, flows, rt):
    legacy = isinstance(review, dict) and 'measurements' in review
    collection = 'measurements' if legacy else 'bindings'
    if (not isinstance(review, dict) or set(review) != {'context', collection}
            or review['context'] != context):
        raise ValueError('映射上下文不一致，需重新核对工程、证据和目标')
    rows = review[collection]
    objects = {item['key']: item for item in flows['objects']}
    if not isinstance(rows, list) or not 1 <= len(rows) <= len(objects):
        raise ValueError('映射需与本次对象范围相符')
    checked, seen = {}, set()
    for row in rows:
        if not isinstance(row, dict) or not ROW_FIELDS <= row.keys():
            raise ValueError('映射字段不完整')
        field, instance, key = row['field'], row['instance'], row['key']
        if not all(isinstance(v, str) for v in (field, instance, key)):
            raise ValueError('字段、实例和点名必须是字符串')
        spec = fields.get(field)
        if (not spec or not supported(spec) or (legacy and spec['kind'] != 'measurement')
                or instance not in (scopes[spec['scope']] or [])):
            raise ValueError('字段或实例超出本次已明确的标量核对范围')
        write = spec['kind'] == 'request'
        if set(row) != (ROW_FIELDS | {'handler'} if write else ROW_FIELDS) or (write and not row['handler']):
            raise ValueError('请求需提供 handler，映射不能含额外字段')
        if key in DIAGNOSTICS or key not in objects:
            raise ValueError('诊断点或未知对象不能用作凹印变量')
        if (field, instance) in seen or key in checked:
            raise ValueError('实例字段或源点重复，不能复用请求与反馈')
        point = objects[key]
        basis = row['basis']
        check_basis(files, basis, point, key, None if spec['scope'] == 'line' else instance, row.get('handler'))
        expected = row['expected']
        numeric = spec['type'] == 'number'
        if (not isinstance(expected, dict) or set(expected) != set(REQUIRED + (SEMANTICS if numeric else ()))
                or compare_points({key: expected}, {key: point['metadata']}, complete=numeric)
                or not matches_type(spec, expected['type']) or expected['is_read_only'] == write):
            raise ValueError('类型、地址、读写方向、单位或换算未核实或与工程不一致')
        sites = request_sites(key, point, files, flows, rt, row['handler']) if write else {}
        seen.add((field, instance))
        checked[key] = dict(field=field, instance=instance, basis=basis, status='candidate-only', **sites)
    excluded = DIAGNOSTICS | {k for k, obj in objects.items() if not obj['metadata']['is_read_only']}
    targets = {k for k, row in checked.items() if fields[row['field']]['kind'] == 'setpoint'}
    for key, row in checked.items():
        if fields[row['field']]['kind'] != 'request':
            check_readback(key, objects[key], files, excluded | targets | {key})
    return checked
