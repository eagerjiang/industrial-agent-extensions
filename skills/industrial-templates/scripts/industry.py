"""Build and check a simulation plan from the current project's indexed evidence."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from records import digest, encoded, load_plan, save_plan, module_records
import industry_catalog
import industry_match
import industry_resources
import level_simulation
from industry_sources import discover, gravure_fields, inspect_source, excluded
from workspace_data import area_path, business_root, check_project, read_manifest, workspace_roots, relative_path
from workspace_data import workspace_binding, workspace_context

PLUGIN = Path(__file__).resolve().parents[1]
CATALOG = PLUGIN / 'references/industries'
PLAN = 'references/industry-plan.json'


def catalog(roots, source=None):
    installed = json.loads((CATALOG / 'registry.json').read_text(encoding='utf-8'))
    if 'distribution' not in installed:
        industry_catalog.compatible(installed, {'industries': []})
        manifest = json.loads((PLUGIN / 'extension.json').read_text(encoding='utf-8'))
        if 'packsCommit' in manifest or 'gravurePacksCommit' in manifest:
            revision = manifest.get('packsCommit', manifest.get('gravurePacksCommit'))
            if not isinstance(revision, str) or not re.fullmatch('[0-9a-f]{40}', revision):
                raise ValueError('行业资源提交号无效')
            base = 'https://raw.githubusercontent.com/eagerjiang/industrial-agent-extensions/' + revision
            return installed, {'online': base}, {'source': 'builtin', 'packsCommit': revision}
        return installed, {}, {'source': 'builtin'}
    # An explicit channel is exclusive, including if it is misconfigured.
    if not installed['distribution']:
        raise ValueError('已配置的行业分发来源无效，不能切换到公开来源')
    registry, state = industry_catalog.resolve(installed, PLUGIN, roots, source)
    channel = installed.get('distribution', {})
    origins = {name: channel[name] for name in ('intranet', 'online') if channel.get(name)}
    return registry, origins, state


def select(name, *, external=False, registry=None, origins=None):
    if not isinstance(name, str) or not name.strip():
        raise ValueError('首次规划需要指定行业')
    name = name.strip().casefold()
    if registry is None:
        registry, origins, _ = catalog(())
    for item in registry['industries']:
        if name in [alias.casefold() for alias in (item['id'], *item['aliases'])]:
            # Maintainer checkout can exercise its local generator before packaging.
            if external or item.get('manifest') != 'gravure.json' or item['id'] != 'gravure' or not (PLUGIN / 'scripts/package_industries.py').is_file():
                fields = level_simulation.FIELDS if item['id'] == 'wastewater' else {}
                return {**item, 'fields': fields, '_origins': origins or {}}
            demo = json.loads((CATALOG / item['manifest']).read_text(encoding='utf-8'))
            if demo['id'] != item['id'] or demo['mode'] != 'simulation':
                raise ValueError('行业清单不匹配')
            for resource in [demo['generator'], *demo['resources'].values()]:
                path = (PLUGIN / resource).resolve()
                if resource == demo['resources']['preparation']:
                    path = PLUGIN / 'industries/gravure/preparation/assets/starter'
                elif resource == demo['resources']['engineering']:
                    path = PLUGIN / 'industries/gravure/engineering'
                if not path.resolve().is_relative_to(PLUGIN) or not path.exists():
                    raise ValueError('行业资源缺失或路径异常：' + resource)
            return demo
    return {'id': name, 'fields': {}}


def normalize(key, value, spec, model):
    if 'min' in spec and (type(value) != int or not spec['min'] <= value <= spec['max']):
        raise ValueError(f"{key} 超出示范支持范围 {spec['min']}～{spec['max']}")
    if key == 'primaryColor':
        if not isinstance(value, str) or not re.fullmatch('#[0-9a-fA-F]{6}', value):
            raise ValueError('primaryColor 需要六位十六进制色值')
        return value.lower()
    if key == 'recipeUnits':
        installed = ['PU' + str(i + 1) for i in range(model.get('units', 0))]
        if value == 'all' or (isinstance(value, dict) and type(value.get('count')) == int
                              and value == {'count': len(installed)}):
            value = installed
        if (not isinstance(value, list) or not value or any(v not in installed for v in value)
                or len(set(value)) != len(value)):
            raise ValueError('recipeUnits 需要核实参与组身份、数量及安装范围')
    return value


def source_id(source):
    return (source['workspace'] + ':' if 'workspace' in source else '') + source['path']


def evidence_field(source, fact):
    field = fact['field']
    return source_id(source) + '#' + field if field.startswith('unparsed:') else field


def confirmation_context(industry, key, entries, sources):
    """Bind a decision to one field's evidence, not every document in the workspace."""
    evidence = sorted(entries, key=encoded)
    context = {'businessRoot': '.', 'industry': industry, 'field': key, 'evidence': evidence}
    return {**context, 'contextSha256': digest(context),
            'sourceVersions': {source_id(s): s.get('sha256') for s in sources
                               if source_id(s) in {e['source'] for e in entries}}}


def check_confirmation(root, key, value, context, decision, previous):
    """Check recorded user decisions; only the host can establish actual user authorization."""
    if not isinstance(decision, dict):
        raise ValueError(key + ' 确认值与当前资料冲突，需要本轮明确取舍及依据记录')
    if (any(decision.get(k) != context[k] for k in ('businessRoot', 'industry', 'field', 'evidence', 'contextSha256'))
            or encoded(decision.get('value')) != encoded(value)):
        raise ValueError(key + ' 确认依据或目标值已变化，请核实当前决定，不能沿用旧确认')
    if not all(isinstance(decision.get(k), str) and decision[k].strip() for k in ('by', 'at', 'reason')):
        raise ValueError(key + ' 当前取舍需要处理人、确认时点与覆盖理由')
    try:
        when = datetime.fromisoformat(decision['at'].replace('Z', '+00:00'))
        if when.utcoffset() is None:
            raise ValueError()
    except ValueError:
        raise ValueError(key + ' 确认时点需要含时区的 ISO 8601 时间') from None
    # A previously accepted decision survives changes to unrelated facts in the same file.
    # New decisions must cite the source versions actually inspected at this point.
    if decision != previous and decision.get('sourceVersions') != context['sourceVersions']:
        raise ValueError(key + ' 新确认记录的原件摘要不匹配，请核实当前资料')
    reference = decision.get('reference')
    if not isinstance(reference, dict) or not isinstance(reference.get('path'), str):
        raise ValueError(key + ' 当前取舍缺少本地决定记录')
    path = relative_path(root, reference['path'])
    if (path.relative_to(root).parts[:2] != ('.industrial-agent', 'references') or not path.is_file()
            or excluded(Path(*path.relative_to(root).parts[1:]))):
        raise ValueError(key + ' 决定记录须位于当前业务根的 .industrial-agent/references/')
    try:
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        raise ValueError(key + ' 决定记录无法读取，需复核确认') from None
    if sha != reference.get('sha256'):
        raise ValueError(key + ' 决定记录已变化或摘要不匹配，需复核确认')
    return decision


def handling_evidence(root, roots, source, fact):
    """Check local evidence bindings only. Never execute a document's commands or certify a test."""
    handling = fact.get('handling')
    if handling is None:
        return {}, None
    try:
        if (not isinstance(handling, dict) or handling.get('status') != '已实现待验'
                or not all(isinstance(handling.get(k), str) and handling[k].strip() for k in ('by', 'reason'))):
            raise ValueError('宿主承接需要处理人、依据及已实现待验状态；工具不能自动签收已实现并验')
        if handling.get('sourceSha256') != source.get('sha256') or handling.get('valueSha256') != digest(fact['value']):
            raise ValueError('宿主承接的原件或要求值已变化，需重新核实实现与验证')
        for kind in ('implementation', 'validation'):
            entries = handling.get(kind)
            if not isinstance(entries, list) or not entries:
                raise ValueError('宿主承接缺少 ' + kind + ' 文件证据')
            for item in entries:
                if not isinstance(item, dict):
                    raise ValueError('证据需要相对路径和 SHA-256')
                base = roots[item['workspace']] if 'workspace' in item else root
                path = relative_path(base, item['path'])
                relative = path.relative_to(base)
                # Local knowledge references are valid evidence; environments and keys are not.
                if relative.parts[:1] == ('.industrial-agent',) and relative.parts[1:2] not in (('references',), ('docs',)):
                    raise ValueError('知识库证据仅使用 docs 或 references 下的文件')
                checked = Path(*relative.parts[1:]) if relative.parts[:1] == ('.industrial-agent',) else relative
                if excluded(checked) or not path.is_file():
                    raise ValueError('证据文件缺失或不在可读取的业务资料范围')
                if hashlib.sha256(path.read_bytes()).hexdigest() != item.get('sha256'):
                    raise ValueError('证据文件已变化，需重新验证：' + item['path'])
        return {'status': '已实现待验', 'handledBy': handling['by'], 'reason': handling['reason'],
                'implementation': handling['implementation'], 'validation': handling['validation'],
                'evidenceState': '文件摘要匹配；工具未执行或签收业务验证'}, None
    except (ValueError, KeyError, OSError) as error:
        return {}, '宿主承接证据待复核：' + str(error)


def requirement_records(sources, specs, issues, root, roots):
    """Planning dispositions are not implementation or runtime acceptance receipts."""
    records = []
    for source in sources:
        if source['status'] in ('stale', 'missing', 'unreadable', 'unclassified'):
            records.append({'source': source_id(source), 'sha256': source.get('sha256'),
                            'at': '文件', 'field': 'source:' + source_id(source), 'value': None,
                            'status': '受阻', 'reason': source.get('reason', '待核实资料归属和内容'),
                            'affected': ['待核实影响范围'], 'handledBy': '待宿主核实原件', 'validation': []})
        for fact in source['facts']:
            key = evidence_field(source, fact)
            excluded = fact.get('disposition') == '明确排除'
            supported = key in specs
            problem = next((i['reason'] for i in issues if i.get('field') == key), fact.get('needsReview'))
            row = {
                'source': source_id(source), 'sha256': source.get('sha256'),
                'at': fact['at'], 'field': key, 'value': fact['value'],
                **({'text': fact['text']} if 'text' in fact else {}),
                'status': '明确排除' if excluded else '待澄清' if problem else '受阻' if supported else '待澄清',
                'reason': fact.get('reason', '宿主明确排除，需保留依据') if excluded else problem or (
                    '仅提取为目标，尚无本要求的实现与验证证据' if supported else
                    '适配器未支持此字段或未完整解析本段；保留原值及单位，需宿主核实语义、影响与实现'),
                'affected': [] if excluded else specs.get(key, {}).get('affects', ['待核实影响范围']),
                'handledBy': 'industry.py（工具记录，待宿主实施与验证）',
                'validation': [],
            }
            if not excluded and not problem:
                evidence, error = handling_evidence(root, roots, source, fact)
                if error:
                    row.update(status='受阻', reason=error)
                    issues.append({'field': key, 'source': source_id(source), 'reason': error,
                                   'affected': row['affected']})
                else:
                    row.update(evidence)
            records.append(row)
    return records


def build_plan(root, record, roots, demo, old, request=None):
    previous = {source_id(s): s for s in old.get('sources', [])}
    errors, sources, candidates, issues = [], [], {}, []
    blocked_fields = set()
    for path, item in discover(root, record, roots).items():
        source = inspect_source(path, item, demo['id'], previous.get(source_id(item)))
        sources.append(source)
        state = source['status']
        if state in ('stale', 'missing', 'unreadable', 'unclassified'):
            errors.append(source_id(source) + ' ' + source.get('reason', '待核实业务归属和内容'))
        for fact in source['facts']:
            if fact.get('disposition') == '明确排除':
                continue
            if fact.get('needsReview'):
                key = evidence_field(source, fact)
                blocked_fields.add(key)
                issues.append({'field': key, 'source': source_id(source), 'reason': fact['needsReview'],
                               'affected': demo['fields'].get(key, {}).get('affects', ['待核实影响范围'])})
                continue
            candidates.setdefault(evidence_field(source, fact), []).append({
                'source': source_id(source), 'at': fact['at'], 'value': fact['value']})
    sources.sort(key=source_id)
    confirmed = record.get('confirmed', {})
    if not isinstance(confirmed, dict):
        raise ValueError('confirmed 需要字段对象')
    # Industry identifies the resource. It is not a custom machine parameter.
    confirmed = {k: v for k, v in confirmed.items() if k != 'industry'}
    decisions = record.get('confirmedDecisions', {})
    if not isinstance(decisions, dict):
        raise ValueError('confirmedDecisions 需要按字段保存的决定对象')
    prior_confirmed = {k: v for k, v in old.get('basis', {}).items() if v.get('origin') == 'confirmed'}
    contexts = {k: confirmation_context(demo['id'], k, candidates.get(k, []), sources)
                for k in sorted(confirmed.keys() | prior_confirmed.keys())}
    # Preserve only normalized, supported fields. Never persist the user's prompt.
    requested = {k: v for k, v in old.get('requestFields', {}).items() if k not in confirmed}
    revision = industry_match.machine_change(request)
    override = old.get('machineRevision') if 'units' in requested else None
    if revision is not None:
        # An explicit change may supersede the previously read machine specification,
        # never a new or replaced original. Keep its evidence for subsequent checks.
        if old.get('sources') != sources or 'units' in confirmed:
            errors.append('机型资料或已确认值需要先核实，保留原模型')
        requested['units'] = revision
        override = {'previousUnits': old['model']['units'], 'units': revision,
                    'reason': 'explicit-machine-change', 'evidence': candidates.get('units', [])}
        if old.get('machineRevision', {}).get('units') == revision:
            override = old['machineRevision']
    elif request and demo['id'] == 'gravure':
        current = {}
        for key, value in gravure_fields(request):
            if key == 'review':
                errors.append(value)
            elif key in current and current[key] != value:
                errors.append(key + ' 当前话术包含冲突值，请先核实')
            else:
                current[key] = value
        requested.update(current)
    if override and override['units'] != requested.get('units'):
        override = None
    if override and override['evidence'] != candidates.get('units', []):
        errors.append('units 机型依据已变化，请核实原变更是否仍适用')
    has_data = bool(candidates or confirmed or requested or any(s['status'] not in ('framework', 'excluded') for s in sources))
    specs = demo['fields']
    if demo.get('version'):
        route = 'customize' if has_data else 'demo'
    else:
        route = 'from-requirements' if has_data else 'prototype'
    model, basis, defaults, diff = {}, {}, [], {}
    for key in [*specs, *sorted((set(confirmed) | set(candidates) | prior_confirmed.keys()) - specs.keys())]:
        if key in blocked_fields:
            continue
        spec = specs.get(key, {})
        entries = candidates.get(key, [])
        if key == 'recipeUnits' and 'units' in specs and 'units' not in model and any(i['field'] == 'units' for i in issues):
            issues.append({'field': key, 'dependsOn': ['units'], 'reason': '安装结构待核实，暂不计算首单范围；先解决 units 的问题',
                           'evidence': entries, 'affected': spec.get('affects', [])})
            continue
        try:
            if key in requested:
                value, origin = normalize(key, requested[key], spec, model), 'request'
                other = [confirmed[key]] if key in confirmed else [e['value'] for e in entries]
                if not (key == 'units' and override) and any(normalize(key, item, spec, model) != value for item in other):
                    raise ValueError(key + ' 当前话术与资料或确认值冲突，请核实并更新确认记录')
                if key in confirmed:
                    origin = 'confirmed'
            elif key in confirmed:
                value, origin = confirmed[key], 'confirmed'
            elif entries:
                values = [normalize(key, e['value'], spec, model) if spec else e['value'] for e in entries]
                if len({encoded(v) for v in values}) > 1:
                    raise ValueError(key + ' 存在资料冲突，请核实适用版本或当前要求')
                value, origin = values[0], 'source'
            elif 'default' in spec:
                value, origin = spec['default'], 'simulation'
                defaults.append(key)
            else:
                continue
            model[key] = normalize(key, value, spec, model) if spec else value
            if key in prior_confirmed and origin != 'confirmed' and (
                    prior_confirmed[key].get('decision') or encoded(model[key]) != encoded(old['model'][key])):
                raise ValueError(key + ' 既有确认已移除，需记录当前明确取舍，不能靠删除确认切换目标')
            decision = None
            if origin == 'confirmed':
                disagree = False
                for entry in entries:
                    try:
                        observed = normalize(key, entry['value'], spec, model) if spec else entry['value']
                        disagree |= encoded(observed) != encoded(model[key])
                    except ValueError:
                        disagree = True
                prior = old.get('basis', {}).get(key, {})
                lost_evidence = bool(prior.get('evidence')) and not entries
                changed_target = bool(entries) and prior.get('origin') == 'confirmed' and encoded(old['model'][key]) != encoded(model[key])
                if changed_target and key not in decisions:
                    raise ValueError(key + ' 确认目标已变化，需要本轮明确取舍及依据记录')
                if disagree or key in decisions or prior.get('decision') or lost_evidence or changed_target:
                    decision = check_confirmation(root, key, model[key], contexts[key], decisions.get(key), prior.get('decision'))
            basis[key] = {'origin': origin, 'evidence': entries,
                          'affects': spec.get('affects', ['待核实影响范围'])}
            if decision:
                basis[key]['decision'] = decision
            if spec and model[key] != spec.get('default'):
                diff[key] = {'demo': spec.get('default'), 'target': model[key]}
        except ValueError as error:
            model.pop(key, None)
            errors.append(str(error))
            issues.append({'field': key, 'reason': str(error),
                           **({'confirmedValue': confirmed.get(key, old.get('model', {}).get(key)),
                               'confirmationContext': contexts[key]} if key in contexts else {}),
                           **({'source': entries[0]['source']} if len({e['source'] for e in entries}) == 1 else {}),
                           'evidence': entries,
                           'affected': spec.get('affects', ['待核实影响范围'])})
    requirements = requirement_records(sources, specs, issues, root, roots)
    for row in requirements:
        key = row['field']
        if basis.get(key, {}).get('decision'):
            row.update(targetValue=model[key], decision=basis[key]['decision'])
            if encoded(row['value']) != encoded(model[key]):
                row.update(status='受阻', reason='按当前明确取舍采用确认目标；原件差异保留，需按当前目标核实实现和验证',
                           validation=[])
    errors.extend(i['reason'] for i in issues if not any(i['reason'] in error for error in errors))
    plan = {'schemaVersion': 1, 'industry': demo['id'], 'version': demo.get('version'),
            'workspaceBinding': workspace_binding(root, record, roots),
            'route': route, 'mode': 'simulation', 'sources': sources, 'model': model,
            'basis': basis, 'simulationDefaults': defaults, 'demoDiff': diff,
            'assumptions': ['仅模拟展示，业务对象和流程待核实'] if route == 'prototype' else [],
            'requiresEvidence': demo.get('requiresEvidence', ['生产接口、控制条件及反馈']),
            'requirements': requirements, 'issues': issues,
            'manualFields': sorted(model.keys() - specs.keys())}
    duplicates = {}
    for source in sources:
        if source.get('sha256'):
            duplicates.setdefault(source['sha256'], []).append(source_id(source))
    groups = [{'sha256': sha, 'sources': paths} for sha, paths in sorted(duplicates.items()) if len(paths) > 1]
    if groups:
        plan['duplicateSources'] = groups  # Same bytes are not proof of authority or shared ownership.
    if contexts:
        plan['confirmationContexts'] = contexts
    if requested:
        retained = {k: model[k] for k in requested if k in model and k not in confirmed}
        if retained:
            plan['requestFields'] = retained
    if override:
        plan['machineRevision'] = override
    if revision is not None and any(model.get(k) != v for k, v in old['model'].items() if k != 'units'):
        errors.append('机型变更影响其他字段，请核实首单和配置，保留原模型')
    if 'resource' in demo:
        plan['resource'] = demo['resource']
        if 'scenarios' in demo:
            plan['scenarios'] = demo['scenarios']
    if demo['id'] == 'wastewater':
        plan['assumptions'] = ['液位曲线仅用于离线模拟，未接入设备']
        if 'tankCount' in defaults:
            plan['assumptions'].append(f"模拟假设为 {model['tankCount']} 座沉淀池")
        if not plan['version']:
            plan['demoDiff'] = {}
    return plan, errors


def changes(old, plan):
    before = {source_id(s): s for s in old.get('sources', [])}
    after = {source_id(s): s for s in plan['sources']}
    fields = set()
    for key in ('model', 'basis'):
        prev, curr = old.get(key, {}), plan[key]
        fields.update(k for k in prev.keys() | curr.keys() if prev.get(k) != curr.get(k))
    def dispositions(record):
        grouped = {}
        for row in record.get('requirements', []):
            grouped.setdefault(row['field'], []).append({k: v for k, v in row.items() if k not in ('sha256', 'text')})
        return grouped
    prev, curr = dispositions(old), dispositions(plan)
    fields.update(k for k in prev.keys() | curr.keys() if prev.get(k) != curr.get(k))
    changed = sorted(k for k in before.keys() & after.keys() if before[k] != after[k])
    modules = set()
    for record in (old, plan):
        for key in fields:
            modules.update(record.get('basis', {}).get(key, {}).get('affects', []))
        for row in record.get('requirements', []):
            if row['field'] in fields:
                modules.update(row['affected'])
    if old.get('resource') != plan.get('resource'):
        modules.update(['overview', 'simulation'])
    return {'added': sorted(after.keys() - before.keys()), 'removed': sorted(before.keys() - after.keys()),
            'changed': changed, 'changedFields': sorted(fields), 'affected': sorted(modules)}


def pack_baseline(area, item, module):
    pins = set()
    for data in module_records(area):
        if data['identity']['industry'] != item['id']:
            continue
        initial = data['initial']['template']
        if initial['module'] != module:
            continue
        version = initial['version']
        release = item['releases'].get(version, {})
        if release.get('modules', {}).get(module, {}).get('sha256') != initial['moduleSha256']:
            raise ValueError('原模块版本或摘要与当前索引不一致，请核实来源')
        pins.add(version)
    if len(pins) > 1:
        raise ValueError('不同项目采用的模块版本不同，请按目标项目明确指定版本')
    return next(iter(pins), None)


def evaluate(root, area, roots, name=None, *, resource_version=None, source=None, offline_file=None,
             receipt=None, registry=None, origins=None, request=None):
    record = read_manifest(root, area)
    context = workspace_context(root, area, record, roots)
    if context['issues']:
        raise ValueError('；'.join(context['issues']))
    old = load_plan(area / PLAN)
    if registry is None:
        registry, origins, _ = catalog((root, *roots.values()), source)
    demo = select(name or old.get('industry'), external=bool(source or resource_version or old.get('resource')),
                  registry=registry, origins=origins)
    confirmed = record.get('confirmed', {})
    if isinstance(confirmed, dict) and 'industry' in confirmed:
        label = confirmed['industry']
        if not isinstance(label, str) or industry_match.industries(label, registry) != {demo['id']}:
            raise ValueError('已确认行业与目标不一致，请核实归属')
    if old and old['industry'] not in (demo['id'], *demo.get('aliases', [])):
        raise ValueError('已有其他行业模型，请先核实业务归属，保留当前定制')
    if 'releases' in demo:
        # Existing no-pack workspaces must not change when another project populates the cache.
        if not old or old.get('version') or resource_version or source:
            try:
                pack, info = industry_resources.load(demo, PLUGIN, (root, *roots.values()), old,
                                                     resource_version, source, offline_file)
            except (OSError, ValueError) as error:
                raise ValueError(f"{demo['id']} 外置模拟资源不可用，保留工程原模型：{error}") from error
            if pack:
                if demo['id'] == 'wastewater':
                    demo['fields'] = {key: {**spec, 'default': pack['defaults'][key]}
                                      for key, spec in demo['fields'].items()}
                    demo['scenarios'] = pack['scenarios']
                elif demo['id'] == 'gravure':
                    demo.update(pack)
                demo.update(version=pack['version'],
                            resource={key: info[key] for key in ('sha256', 'dependencies')})
                if receipt is not None:
                    receipt.update(info)
    elif resource_version or source or old.get('resource'):
        raise ValueError('当前行业未登记外置资源，保留原模型')
    plan, errors = build_plan(root, record, roots, demo, old, request)
    if any(s['status'] in ('stale', 'unreadable', 'missing', 'unclassified') for s in plan['sources']):
        plan['reviewRequired'] = True
    for key, info in old.get('basis', {}).items():
        if info['origin'] != 'simulation' and plan['basis'].get(key, {}).get('origin') in (None, 'simulation'):
            if any(i.get('field') == key for i in plan.get('issues', [])):
                continue  # A specific unresolved issue already explains why this field is unavailable.
            # Explicit host review may retire an opaque/nonbusiness item, never a supported
            # machine parameter. Require the same original, value, actor and explanation.
            exclusions = [r for r in plan['requirements'] if r['field'] == key and r['status'] == '明确排除']
            if key in old.get('manualFields', []) and exclusions and all(
                    any(s['status'] == 'reviewed' and source_id(s) == r['source']
                        and s.get('reviewedBy') and r['reason'] and
                        any(source_id(p) == r['source'] and p.get('sha256') == r['sha256'] for p in old['sources'])
                        for s in plan['sources']) and r['value'] == old['model'][key] for r in exclusions):
                continue
            errors.append(key + ' 的客户依据失效，请先确认目标，不能自动恢复示范值')
    return old, plan, changes(old, plan), errors


def continuation(plan, errors):
    """Describe dependencies for the host; this is neither authorization nor a task executor."""
    blocked = list(plan.get('issues', []))
    for source in plan['sources']:
        if source['status'] in ('stale', 'missing', 'unreadable', 'unclassified'):
            # Field-specific diagnostics already locate a partially parsed source.
            if any(i.get('source') == source_id(source) for i in blocked):
                continue
            blocked.append({'source': source_id(source), 'reason': source.get('reason', '资料需要复核'),
                            'affected': ['待核实影响范围']})
    for error in errors:
        if not any(i['reason'] in error for i in blocked):
            blocked.append({'reason': error, 'affected': ['待核实影响范围']})
    return {'blocked': blocked,
            'confirmationContexts': plan.get('confirmationContexts', {}),
            'hostWork': [r for r in plan['requirements'] if r['field'] in plan['manualFields']],
            'next': '先核对问题对应原件、当前实现和已有决定，仅询问仍阻塞的语义；保留最后有效模型',
            'continue': ['只读查看原件、工程与现有实现', '已授权且经依赖核对不涉及这些字段/资料的独立任务'],
            'boundary': '仅暂停依赖问题的生成/验证；未知影响须先定位。此输出不新增写入权限，也不等于全工程失败'}


def check_artifact(target, model):
    """Read only the known generator's actual source declarations and their consumers."""
    src = target / 'src'
    defaults = (src / 'domain/machineDefaults.ts').read_text(encoding='utf-8')
    config = (src / 'domain/config.ts').read_text(encoding='utf-8')
    process = (src / 'domain/process.ts').read_text(encoding='utf-8')
    actual, errors = {}, []
    structure = re.findall(r'^export const defaultStructure: Structure = (.+);$', defaults, re.M)
    recipe = re.findall(r'^export const firstRecipeUnits = (.+);$', defaults, re.M)
    if (len(structure) == 1 and 'structure: { ...defaultStructure },' in config
            and "import { defaultStructure } from './machineDefaults'" in config):
        values = json.loads(structure[0])
        if isinstance(values, dict) and values.keys() == {'units', 'unwind', 'rewind'}:
            actual.update(values)
    if (len(recipe) == 1 and re.search(r"id: 'recipe-standard',[^{}]*?units: \[\.\.\.firstRecipeUnits\],", process)
            and "import { firstRecipeUnits } from './machineDefaults'" in process
            and "activeRecipeId: 'recipe-standard'," in process
            and 'this.state.recipes.find((r) => r.id === this.state.activeRecipeId)' in process):
        actual['recipeUnits'] = json.loads(recipe[0])
    palette = (src / 'palette.css').read_text(encoding='utf-8')
    color = re.search(r'\.unified-console\.press-shell\[data-background\] \{ --ui-primary: (#[a-f0-9]{6}); --ui-accent: \1; \}', palette)
    if (color and '.press-shell .brand > span { background: var(--ui-primary); }' in palette
            and "import './palette.css'" in (src / 'main.ts').read_text(encoding='utf-8')):
        actual['primaryColor'] = color[1]
    for key in model.keys() | actual.keys():
        if key not in model or key not in actual or encoded(actual[key]) != encoded(model[key]):
            errors.append(f'{key} 产物与目标不一致')
    return actual, sorted(errors)


def run(action, root, roots, name=None, artifact=None, *, resource_version=None, source=None,
        offline_file=None, request=None, module=None):
    if (source == 'offline') != (offline_file is not None):
        raise ValueError('离线导入需同时指定 --source offline 和 --offline-file')
    if resource_version == '':
        raise ValueError('资源版本不能为空')
    if source and action not in ('fetch', 'sync'):
        raise ValueError('仅 sync 和 fetch 可获取资源，其他操作只读缓存')
    if module is not None and (action != 'fetch' or not module):
        raise ValueError('仅 fetch 可选择独立模块')
    if action == 'match' and not request:
        raise ValueError('match 需要 --request')
    if request is not None:
        if name or module or action not in ('fetch', 'match', 'sync'):
            raise ValueError('自然语言匹配请单独使用 --request')
        stopped = industry_match.intent(request)
        if stopped:
            return {'decision': stopped, 'errors': []}
    revision = industry_match.machine_change(request)
    if revision is not None and (action == 'fetch' or source or resource_version):
        raise ValueError('机型调整只使用工程已锁定的本地资源，不获取或切换版本')
    if revision is None and (action == 'fetch' or (request and action == 'sync')):
        source = source or 'auto'
    if action not in ('match', 'fetch') and not root:
        raise ValueError('需要 --business-root')
    protected = tuple(p for p in (root, *roots.values()) if p)
    area = area_path(root) if root else None
    if area:
        # An explicit root selects indexed mode, including fetch by module ID.
        record = read_manifest(root, area)
        if action in ('match', 'fetch') and (record['status'] != 'ready' or not record['projects']):
            raise ValueError('扩展索引尚未就绪，请先核对工程范围')
        context = workspace_context(root, area, record, roots)
        if context['issues']:
            return {'errors': context['issues'], 'context': context,
                    'decision': {'status': 'clarify', 'reason': context['next']},
                    'workflow': {'blocked': context['issues'],
                                 'continue': ['可继续与旧记忆无关的只读定位；核实当前目标和资料归属']}}
    old = load_plan(area / PLAN) if area and (source or request) else {}
    if action not in ('match', 'fetch'):
        missing = check_project(root, area, [], [], roots=roots)['missing']
        if source and missing:
            raise ValueError('获取行业包前需完成工程预检：' + '，'.join(missing))
    # A pinned release already present locally needs no discovery request.
    pinned = source == 'auto' and old.get('resource') and not (request or resource_version)
    # Resolve ambiguous requests locally before a signed catalog refresh can use the network.
    registry, origins, channel = catalog(protected, None if pinned or request else source)
    if pinned:
        has_pin = any(item['id'] == old['industry'] and old['version'] in item['releases']
                      for item in registry['industries'])
        if not has_pin:
            registry, origins, channel = catalog(protected, source)
    result = {'catalog': channel, 'errors': []}
    if request:
        other_names = json.loads((PLUGIN / 'extension.json').read_text(encoding='utf-8')).get('otherIndustryNames', [])
        if any(industry_match.contains(request.casefold(), name) for name in other_names):
            status = 'clarify' if industry_match.industries(request, registry) else 'unsupported'
            result['decision'] = {'status': status, 'reason': '需求涉及当前技能之外的行业，请核对范围'}
            return result
        decision = industry_match.decide(request, registry, root, roots, old)
        if (source and origins and 'packsCommit' not in channel
                and decision['status'] in ('matched', 'unsupported')):
            updated, origins, result['catalog'] = catalog(protected, source)
            if updated != registry:
                refreshed = industry_match.decide(request, updated, root, roots, old)
                if decision['status'] == 'matched' and any(
                        decision.get(k) != refreshed.get(k) for k in ('industry', 'scope', 'module')):
                    refreshed = {'status': 'clarify', 'reason': '行业索引更新后匹配范围变化，请重新核实'}
                registry, decision = updated, refreshed
        result['decision'] = decision
        if action == 'match' or decision['status'] != 'matched':
            return result
        name, module = decision['industry'], decision['module']
        if action == 'sync' and module:
            raise ValueError('局部任务请用 fetch 获取模块，保留工程模型')
    if action == 'fetch':
        item = select(name, external=True, registry=registry, origins=origins)
        if 'releases' not in item:
            raise ValueError('该行业尚无已登记的资源包')
        if old and old['industry'] not in (item['id'], *item['aliases']):
            raise ValueError('工程行业不匹配，保留现有资源')
        if area and module and not resource_version:
            resource_version = pack_baseline(area, item, module)
        _, info = industry_resources.load(item, PLUGIN, protected, old, resource_version, source, offline_file, module)
        result['resource'] = info
        return result
    receipt = {}
    old, plan, delta, errors = evaluate(root, area, roots, name, resource_version=resource_version,
                                        source=source, offline_file=offline_file, receipt=receipt,
                                        registry=registry, origins=origins, request=request)
    if action != 'scan':
        errors.extend(missing)
    if action in ('check', 'generate') and old != plan:
        errors.append('资料或目标已变化，请核实后同步行业模型')
    if action == 'generate' and not artifact:
        raise ValueError('需要指定全新的隔离示范目录 --artifact')
    result.update(plan=plan, delta=delta, errors=errors)
    if receipt:
        result['resource'] = receipt
    if artifact:
        if action not in ('generate', 'check'):
            raise ValueError('仅生成或检查使用 --artifact')
        water = plan['industry'] == 'wastewater'
        generic = plan.get('resource', {}).get('dependencies') == {'template': 1}
        supported = (generic or water or (plan['industry'] == 'gravure' and plan['version'])) and not plan['manualFields']
        assets = Path(receipt.get('directory', PLUGIN))
        if not supported:
            errors.append('当前示范适配器无法验收此行业或扩展字段，请按需求单独实施验证')
        elif action == 'generate' and not errors:
            target = artifact.resolve()
            if any(target.is_relative_to(base) for base in (PLUGIN, assets, root, *roots.values())):
                raise ValueError('隔离示范请使用插件和业务工程之外的新临时目录')
            if generic:
                shutil.copytree(assets / 'template', target)
            elif water:
                level_simulation.generate(target, plan, assets)
            else:
                generate_gravure(target, plan['model'], assets)
        if supported and not errors:
            if generic:
                result['actual'], mismatch = check_template(assets / 'template', artifact)
            elif water:
                result['actual'], mismatch = level_simulation.check(artifact, plan, assets)
            else:
                result['actual'], mismatch = check_artifact(artifact, plan['model'])
            errors.extend(mismatch)
    if action == 'sync' and not errors and old != plan:
        save_plan(area / PLAN, old, plan)
    result['workflow'] = continuation(plan, errors)
    return result


def check_template(template, target):
    expected = {p.relative_to(template): p for p in template.rglob('*') if p.is_file()}
    actual = {}
    if target.is_symlink() or not target.is_dir():
        return {}, ['隔离示范目录异常']
    for path in target.rglob('*'):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            return {}, ['隔离示范包含异常路径']
        if path.is_file():
            actual[path.relative_to(target)] = path
    if actual.keys() != expected.keys() or any(
            actual[k].stat().st_size != p.stat().st_size or actual[k].read_bytes() != p.read_bytes()
            for k, p in expected.items()):
        return {}, ['隔离示范与已校验模板不一致']
    return {'verifiedFiles': len(expected)}, []


def generate_gravure(target, model, assets):
    if assets == PLUGIN:
        # A maintainer checkout stores the common starter once. Rebuild its delivery layout.
        from package_industries import inputs
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary)
            for name, content in inputs('gravure'):
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            return generate_gravure(target, model, stage)
    manifest = json.loads((assets / 'references/industries/gravure.json').read_text(encoding='utf-8'))
    args = ['node', str(assets / manifest['generator']), str(target)]
    for key in ('units', 'unwind', 'rewind'):
        args.extend(['--' + key, str(model[key])])
    args.extend(['--recipe', ','.join(model['recipeUnits'])])
    if 'primaryColor' in model:
        args.extend(['--primary', model['primaryColor']])
    subprocess.run(args, check=True, stdout=subprocess.PIPE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('scan', 'sync', 'generate', 'check', 'fetch', 'match'))
    parser.add_argument('--business-root', type=Path)
    parser.add_argument('--workspace-root', action='append', default=[])
    parser.add_argument('--industry')
    parser.add_argument('--request', help='仅在本地匹配需求，歧义时不获取模板')
    parser.add_argument('--module', help='按需获取指定模块及其依赖')
    parser.add_argument('--artifact', type=Path)
    parser.add_argument('--resource-version', help='指定清单中登记的行业包版本')
    parser.add_argument('--source', choices=('auto', 'online', 'intranet', 'offline'))
    parser.add_argument('--offline-file', type=Path)
    args = parser.parse_args()
    try:
        result = run(args.action, business_root(args.business_root) if args.business_root else None, workspace_roots(args.workspace_root),
                     args.industry, args.artifact, resource_version=args.resource_version,
                     source=args.source, offline_file=args.offline_file, request=args.request, module=args.module)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(bool(result['errors']))
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
