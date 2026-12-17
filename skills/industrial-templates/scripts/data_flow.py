"""Conservative static checks for the shipped ServiceCom example."""
import re
from collections import defaultdict

from engineering_profile import parse, Source
from point_contract import REQUIRED, SEMANTICS, compare_points, validate_points


def one(project, filename):
    candidates = [s for n, s in project.files.items() if n.split('/')[-1] == filename]
    if len(candidates) != 1:
        raise ValueError(f'{project.folder} 的 {filename} 需要唯一来源')
    return candidates[0]


def strip_c(source):
    # Keep newlines for navigation. Unsupported macros still need review.
    clean = re.sub(r'/\*.*?\*/|//[^\n]*', lambda m: '\n' * m[0].count('\n'), source.text, flags=re.S)
    return Source(source.path, clean)


def declaration(rt, name, ctype):
    if not re.fullmatch(r'\w+\.\w+', name):
        return None
    obj, member = name.split('.')
    declarations, definitions = [], []
    for path, raw in rt.files.items():
        if not path.endswith(('.c', '.h')):
            continue
        file = strip_c(raw)
        if path.endswith('.c'):
            for value in re.finditer(r'^\s*(\w+)\s+' + obj + r'\s*;', file.text, re.M):
                definitions.append((value[1], file.path))
        for struct in re.finditer(r'typedef\s+struct\s*\w*\s*\{([^{}]*)\}\s*(\w+)\s*;', file.text):
            match = re.search(r'\b' + re.escape(ctype) + r'\s+' + member + r'\s*;', struct[1])
            if match:
                line = file.text.count('\n', 0, struct.start(1) + match.start()) + 1
                declarations.append((struct[2], dict(path=file.path, line=line)))
    if len(definitions) == 1:
        matches = [x for kind, x in declarations if kind == definitions[0][0]]
        if len(matches) == 1:
            return matches[0]


def table(source, js=False):
    text = source.text
    if js:
        match = re.fullmatch(r'\s*export\s+default\s+(\{.*\})\s*;?\s*', text, re.S)
        if not match:
            raise ValueError('只接受静态 JSON 对象导出 ' + source.path)
        text = match[1]
    data = parse(text)
    if not isinstance(data, dict):
        raise ValueError('无法核实对象字典 ' + source.path)
    return data


def uses(project, suffixes, regex):
    return [hit for key, file in project.files.items()
            if key.endswith(suffixes) and (hit := (strip_c(file) if key.endswith('.c') else file).find(regex))]


def inspect_points(hmi, rt, gateway, errors, warnings):
    session = one(rt, 'previous_session.json')
    reg = strip_c(one(rt, 'object_dictionary_generated.c'))
    export = one(rt, 'available_objects.json')
    ui = one(hmi, 'available_objects.js')
    merge = one(hmi, 'all_available_objects.ts')
    mappings = {'HMI': table(ui, js=True)}
    if gateway:
        gw = one(gateway, 'available_objects.json')
        mappings['Gateway'] = table(gw)
    points = table(export)
    issues = validate_points(points, label='RT')
    if issues or len(points) > 512:
        raise ValueError('需要非空且合法的 RT 导出，单次最多检查 512 个对象')
    od = table(session).get('object_dictionary')
    if not isinstance(od, dict) or not all(isinstance(v, dict) for v in od.values()):
        raise ValueError('无法解析 OD 会话')
    if set(points) != {k for k,v in od.items() if v.get('is_active') is True}:
        errors.append('OD 有效对象集合与 RT 导出不一致')
    if len(re.findall(r'\bObjectDictionary_Register\s*\(', reg.text)) != len(points):
        errors.append('C 注册数量与 RT 导出不一致')
    if not merge.find(r'\.\.\.available_objects\b'):
        errors.append('未核实 HMI 字典聚合')
    internal = defaultdict(list)
    for key, oid, sid in re.findall(r"""['"]([\w.]+)['"]:\s*\{\s*oid:\s*(\d+),\s*sid:\s*(\d+)""", merge.text):
        internal[int(oid), int(sid)].append(key)
    for pair, names in internal.items():
        if len(names) > 1:
            warnings.append(f'内部地址 {pair} 重复，需核实别名 ' + ', '.join(names))
    fields = (*REQUIRED, 'is_persistent', *SEMANTICS)
    expected = {key: {f: obj.get(f) for f in fields} for key, obj in points.items()}
    for role, actual in mappings.items():
        for issue in compare_points(expected, actual, complete=False):
            errors.append(f"{role} {issue['point']} {issue['field']} {issue['reason']}")
    flows = []
    for key, meta in sorted(expected.items()):
        definition = od.get(key, {})
        ctype = definition.get('var_type', '')
        if not isinstance(ctype, str):
            raise ValueError('OD 类型缺失')
        if (ctype.removesuffix('_t').upper() != meta['type'] or definition.get('alias') != key
                or any(type(meta[f]) != type(definition.get(f)) or meta[f] != definition.get(f)
                       for f in fields if f != 'type')):
            errors.append('OD 地址、类型或属性不一致 ' + key)
        if (meta['oid'], meta['sid']) in internal or re.search(r"""['"]""" + re.escape(key) + r"""['"]""", merge.text):
            errors.append('HMI 内部对象覆盖业务点 ' + key)
        register = (rf"\bObjectDictionary_Register\(\s*{meta['oid']},\s*{meta['sid']},\s*"
                    rf"\(object_dictionary_details_t\)\s*\{{\s*&{re.escape(key)},\s*"
                    rf"OD_VARTYPE_{meta['type']}\s*,")
        if len(re.findall(register, reg.text)) != 1:
            errors.append('RT 注册不唯一或与导出不符 ' + key)
        source = declaration(rt, key, ctype)
        if not source:
            errors.append('无唯一 RT 结构体定义依据 ' + key)
        quoted = r"""['"]""" + re.escape(key) + r"""['"]"""
        readers = uses(hmi, ('.vue', '.tsx', '.ts', '.js'), r'\bkey\s*:\s*' + quoted)
        gateway_reads = uses(gateway, '.py', r'\brt\.read\(\s*' + quoted) if gateway else []
        if not readers:
            warnings.append('未找到静态 HMI 绑定 ' + key)
        if gateway and not gateway_reads:
            warnings.append('未找到静态网关读取 ' + key)
        missing = [name for name in SEMANTICS if meta[name] is None]
        evidence = dict(source=source, od=session.find(quoted), registration=reg.find(register),
                        export=export.find(quoted), hmi=ui.find(quoted))
        if gateway:
            evidence['gateway'] = gw.find(quoted)
        flows.append(dict(key=key, metadata=meta, unspecified=missing, evidence=evidence,
                          hmiReferences=readers, gatewayReads=gateway_reads,
                          rtAssignments=uses(rt, '.c', re.escape(key) + r'\s*=(?!=)')))
    if any(f['unspecified'] for f in flows):
        warnings.append('部分点位单位、倍率或偏移量未声明，不推断换算关系')
    return flows


def trace(targets, errors, warnings):
    hmi, rt, gateway = (targets.get(role) for role in ('hmi', 'rt', 'gateway'))
    result = dict(objects=[], channels=[], commandFeedback='unverified', runtimeVerified=False)
    if not hmi or not rt:
        return result
    if {'wsPath', 'connection', 'subscription', 'proxy'} <= hmi.rules.keys():
        result['channels'].append(dict(client=hmi.folder, via='ServiceCom', path='/ws/', port=27001))
    else:
        errors.append('HMI 通信入口、订阅或代理仍需核实')
    if gateway and gateway.match(r'\bodld\.setup_websocket\(', '.py'):
        result['channels'].append(dict(client=gateway.folder, via='od_livedata'))
    if not {'init', 'cycle', 'initHook', 'cyclicHook', 'odInit'} <= rt.rules.keys():
        errors.append('未核实 RT 初始化、OD 或周期回调')
    try:
        result['objects'] = inspect_points(hmi, rt, gateway, errors, warnings)
    except (ValueError, TypeError, RecursionError):
        errors.append('ServiceCom 字典或源码不完整、歧义或格式不受支持，需核对实际接口')
    if 'writeApi' in hmi.rules:
        result['writeInterface'] = hmi.rules['writeApi']
    result['transportEvidence'] = {k: hmi.rules[k] for k in
        ('wsPath', 'connection', 'subscription', 'subscribeHook', 'proxy', 'readResponse',
         'writeRequest', 'writeResponse') if k in hmi.rules}
    result['rtEvidence'] = {k: rt.rules[k] for k in
        ('init', 'cycle', 'initHook', 'cyclicHook', 'odInit') if k in rt.rules}
    warnings.append('写接口与写应答不证明执行成功，命令处理及独立反馈待验')
    return result
