"""按需只读对照凹印业务模型与源码。已包含工程检查，无需预跑 engineering_check.py。"""
import argparse
import json
from pathlib import Path
import sys

import engineering_check
from engineering_profile import MAX_FILE, parse
from industry import normalize
from gravure_mapping import DIAGNOSTICS, review_bindings, supported
from records import digest

MODEL = Path(__file__).resolve().parents[1] / 'references/gravure-model.json'


def catalog():
    model = parse(MODEL.read_text(encoding='utf8'))
    if model['schemaVersion'] != 1 or model['industry'] != 'gravure':
        raise ValueError('凹印业务模型版本不兼容')
    fields = {name + '.' + key: spec for name, feature in model['features'].items()
              for key, spec in feature['fields'].items()}
    for feature in model['features'].values():
        if set(feature['uses']) - fields.keys():
            raise ValueError('业务模型含未知字段引用')
    for name, spec in fields.items():
        feedback = spec.get('feedback', [])
        related = spec.get('requires', []) + spec.get('effect', [])
        if (spec['scope'] not in model['dimensions'] or spec['kind'] not in model['missingEvidence']
                or any(k not in fields or fields[k]['kind'] == 'request' for k in related)
                or len(feedback) != len(set(feedback))
                or (spec['kind'] == 'request') != bool(feedback)
                or bool(feedback) != bool(spec.get('completion'))
                or any(fields.get(key, {}).get('kind') not in ('state', 'record', 'setpoint', 'measurement')
                       or fields[key]['scope'] != spec['scope'] for key in feedback)):
            raise ValueError('业务对象或独立读回定义无效 ' + name)
    return model, fields


def machine(units=None, recipe=None, reference=None, unwind=None, rewind=None, sections=None):
    # Expansion budget only. Customer machine limits are not simulator limits.
    for count in (units, unwind, rewind):
        if count is not None and (type(count) is not int or not 1 <= count <= 512):
            raise ValueError('本次静态展开数量需在 1 至 512 之间')
    installed = [f'PU{i+1}' for i in range(units)] if units else None
    if recipe is not None:
        if not installed or not isinstance(recipe, list):
            raise ValueError('请核实安装数量及参与组标识')
        recipe = normalize('recipeUnits', recipe, {}, {'units': units})
    if reference is not None and (not recipe or reference not in recipe):
        raise ValueError('基准必须属于已明确的参与组')
    followers = [x for x in recipe if x != reference] if reference else None
    axes = {end: [f'{end}{i+1}' for i in range(n)] if n else None
            for end, n in [('unwind', unwind), ('rewind', rewind)]}
    if sections is not None and (not isinstance(sections, list) or not 1 <= len(sections) <= 512
            or not all(isinstance(x, str) and x.strip() == x and x.isprintable()
                       and 1 <= len(x) <= 80 for x in sections) or len(set(sections)) != len(sections)):
        raise ValueError('请核实张力区段标识及唯一性')
    return dict(units=units, installed=installed, recipeUnits=recipe, referenceUnit=reference,
                followers=followers, unwind=unwind, rewind=rewind, axes=axes, sections=sections)


def instances(target):
    """Logical target IDs only. Unknown scope is distinct from an empty set."""
    return dict(line=['line'], unit=target['installed'], follower=target['followers'],
                axis=[x for group in target['axes'].values() for x in group or []] or None,
                end=[end for end, group in target['axes'].items() if group] or None,
                section=target.get('sections'), event=None, session=None)


def locations(profile, rules):
    result = {}
    for project in profile['projects']:
        folder = project['path']
        for role in project['roles']:
            name = 'controller' if role in ('rt', 'plc') else role
            result.setdefault(name, []).append(dict(role=role, path=folder, evidence=rules[folder]))
    return result


def selection(model, fields, features, requested):
    """Include only direct dependencies. A history view never implies a trim request."""
    chosen = set(requested or [])
    for feature in features or []:
        if feature not in model['features']:
            raise ValueError('未知凹印功能 ' + feature)
        chosen.update(feature + '.' + name for name in model['features'][feature]['fields'])
    if chosen - fields.keys():
        raise ValueError('未知凹印字段')
    if not chosen:
        chosen.update(fields)
    dependencies = set()
    for key in chosen:
        dependencies.update(model['features'][key.split('.')[0]]['uses'])
        for group in ('requires', 'feedback', 'effect'):
            dependencies.update(fields[key].get(group, []))
    return sorted(chosen), {k: v for k, v in fields.items() if k in chosen or k in dependencies}


def coverage(fields, scopes, checked, target, objects):
    """Account for each concrete instance without treating a candidate as verified."""
    by_field = {}
    for key, item in checked.items():
        by_field.setdefault(item['field'], {})[item['instance']] = key
    variables, commands = {}, {}
    for field, spec in fields.items():
        scope = spec['scope']
        ids = scopes[scope]
        candidates = by_field.get(field, {})
        missing = None if ids is None else [i for i in ids if i not in candidates]
        unknown = []
        if scope in ('axis', 'end'):
            unknown = [end for end, axes in target['axes'].items() if axes is None]
        if ids is None:
            status = 'unknown-scope'
        elif not ids:
            status = 'not-applicable'
        elif not supported(spec):
            status = 'manual-review'
        elif not candidates:
            status = 'unmapped'
        elif missing or unknown:
            status = 'partial'
        else:
            status = 'candidate-only'
        variables[field] = dict(kind=spec['kind'], scope=scope, meaning=spec['meaning'],
                                type=spec['type'], quantity=spec.get('quantity'), status=status,
                                candidates=candidates, missing=missing, unknownEnds=unknown)
        if spec['kind'] != 'request':
            continue
        results = {}
        for instance in ids or []:
            reads = {k: by_field.get(k, {}).get(instance) for k in spec['feedback']}
            points = {field: candidates.get(instance), **reads}
            gaps = [k for k, point in points.items() if not point]
            units = {k: objects[p]['metadata']['unit'] for k, p in points.items()
                     if p and spec.get('quantity') and fields[k].get('quantity') == spec['quantity']}
            mismatch = len(set(units.values())) > 1
            results[instance] = dict(request=candidates.get(instance), readbacks=reads, missing=gaps,
                                     unitsToReconcile=units if mismatch else {},
                                     status='incomplete' if gaps or mismatch else 'candidate-only')
        command_status = status
        if results:
            incomplete = unknown or any(x['status'] == 'incomplete' for x in results.values())
            command_status = 'incomplete' if incomplete else 'candidate-only'
        commands[field] = dict(scope=scope, instances=results, required=spec['feedback'],
                               status=command_status, prerequisites=spec.get('requires', []),
                               effectChecks=spec.get('effect', []),
                               completion=spec['completion'], independentFeedbackVerified=False,
                               operationEnabled=False)
    return variables, commands


def assess(root, target, *, core=None, baseline=None, review=None, features=None, requested=None):
    model, fields = catalog()
    selected, fields = selection(model, fields, features, requested)
    scopes = instances(target)
    docs, files, guidance = engineering_check.review_engineering(root, core, baseline)
    source_errors = guidance['sourceErrors']
    validation = docs['validation-report']
    plan = docs['adaptation-plan'].copy()
    profile = docs['engineering-profile']
    roles = locations(profile, docs['development-rules']['projects'])
    if len(roles.get('controller', [])) > 1:
        source_errors.append('多个控制侧候选，需核实各自职责和数据归属')
        validation['errors'].append(source_errors[-1])
        plan.update(candidate=None, nextStep='复核控制器归属')
    flows = docs['data-flows']
    objects = {item['key']: item for item in flows['objects']}
    context = digest([model, target, selected, docs])
    checked = {}
    if review is not None:
        if source_errors:
            validation['errors'].append('工程存在阻塞，未采纳变量映射')
        else:
            checked = review_bindings(review, context, files, scopes, fields, flows, plan['targets']['rt'])
    variables, commands = coverage(fields, scopes, checked, target, objects)
    measurements = {k: v for k, v in checked.items() if fields[v['field']]['kind'] == 'measurement'}
    feature_reports = {}
    for name, feature in model['features'].items():
        ids = [name + '.' + key for key in feature['fields'] if name + '.' + key in fields]
        if not ids:
            continue
        requests = [key for key in ids if fields[key]['kind'] == 'request']
        by_scope = {}
        for key in ids:
            by_scope.setdefault(fields[key]['scope'], []).append(key)
        feature_reports[name] = dict(
            title=feature['title'], rule=feature['rule'], uses=[key for key in feature['uses'] if key in fields],
            roleCandidates={role: [item['path'] for item in roles.get(role, [])] for role in feature['roles']},
            needsEvidence=by_scope,
            commandFeedback={key: fields[key]['feedback'] for key in requests},
            completionChecks={key: fields[key]['completion'] for key in requests},
            measurementCandidates=[key for key, item in measurements.items() if item['field'] in ids])
    return dict(schemaVersion=1, industry='gravure', modelDigest=digest(model),
                binding=profile['binding'], fingerprint=profile['fingerprint'], context=context,
                target=target, instances=scopes, unknown=[k for k, value in target.items() if value is None],
                roles=roles, dataFlows=flows, simulationAdapter=plan, validation=validation, **guidance,
                diagnosticOnly=sorted(objects.keys() & DIAGNOSTICS),
                unclassified=sorted(objects.keys() - DIAGNOSTICS - checked.keys()),
                selected=selected, variables=variables, commandChecks=commands, bindingReview=checked,
                missingEvidence=model['missingEvidence'], measurementReview=measurements,
                features=feature_reports, contracts=model['contracts'],
                autoApply=False, productionReady=False, runtimeVerified=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    engineering_check.add_review_arguments(parser)
    for name in ('units', 'unwind', 'rewind'):
        parser.add_argument('--' + name, type=int)
    parser.add_argument('--recipe-units', help='首单明确的参与组，例如 PU2,PU5')
    parser.add_argument('--reference-unit')
    parser.add_argument('--section', action='append', help='已核实的张力区段标识，可重复')
    parser.add_argument('--feature', action='append', help='只核对指定功能和直接依赖，可重复')
    parser.add_argument('--field', action='append', help='只核对指定字段和直接依赖，可重复')
    parser.add_argument('--review-stdin', action='store_true', help='从标准输入读取本次变量候选 JSON')
    args = parser.parse_args()
    try:
        recipe = None if args.recipe_units is None else [s.strip() for s in args.recipe_units.split(',')]
        target = machine(args.units, recipe, args.reference_unit, args.unwind, args.rewind, args.section)
        review = None
        if args.review_stdin:
            raw = sys.stdin.buffer.read(MAX_FILE + 1)
            if len(raw) > MAX_FILE:
                raise ValueError('变量候选超过读取上限')
            review = parse(raw.decode('utf8'))
            if not isinstance(review, dict):
                raise ValueError('变量候选需要 JSON 对象')
        result = assess(args.business_root, target, core=args.core_data, baseline=args.baseline, review=review,
                        features=args.feature, requested=args.field)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True))
        return int(bool(result['validation']['errors']))
    except (ValueError, TypeError, OSError, KeyError, RecursionError, OverflowError) as exc:
        reason = str(exc) if type(exc) is ValueError else '模型、映射、工程或基线输入无效'
        print(json.dumps(dict(error=reason), ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
