"""Run the extension workspace preflight and optional industry checks."""
import argparse
import json
import sys
from pathlib import Path

from workspace_data import area_path, business_root, check_project, prepare_area, source_inbox, workspace_roots
from records import module_records


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('inbox', 'prepare', 'check'))
    parser.add_argument('--business-root', type=Path, required=True)
    parser.add_argument('--workspace-root', action='append', default=[], help='已核实的工作区映射：名称=绝对目录')
    parser.add_argument('--task', choices=('build', 'simulation'))
    parser.add_argument('--require-platform', help='实际任务运行平台，例如 linux/x86_64')
    parser.add_argument('--require-tool', action='append', default=[])
    parser.add_argument('--require-file', action='append', default=[])
    args = parser.parse_args(argv)
    requirements = args.require_tool or args.require_file or args.require_platform
    if args.task or requirements:
        if args.action != 'check' or not (args.task and requirements):
            parser.error('构建或仿真预检需要 check、--task 和按实际工程发现的工具或文件前提')
    try:
        root = business_root(args.business_root)
        if args.action == 'inbox':
            result = {'inbox': str(source_inbox(root, create=True))}
        else:
            area = area_path(root)
            result = (prepare_area(root, area) if args.action == 'prepare'
                      else check_project(root, area, args.require_tool, args.require_file,
                                         args.require_platform, workspace_roots(args.workspace_root)))
        context_ready = result.get('context', {}).get('status', 'ready') == 'ready'
        if args.action == 'check' and context_ready and (area / 'upgrades').exists():
            result['modules'] = []
            for data in module_records(area):
                item = data['identity']
                result['modules'].append({**item, 'version': data['active']['version'],
                                          'pending': bool(data.get('pending'))})
                if data.get('pending'):
                    result['status'] = 'incomplete'
                    result['missing'].append(item['project'] + ' ' + item['component'] + ' 待回归验收或恢复')
        if args.action == 'check' and context_ready and (area / 'references/industry-plan.json').exists():
            from industry import evaluate
            old, plan, delta, errors = evaluate(root, area, workspace_roots(args.workspace_root))
            if old != plan:
                errors.append('资料或目标已变化，请核实后同步行业模型')
            result['industry'] = {'status': 'incomplete' if errors else 'ready', 'delta': delta}
            if errors:
                result['status'] = 'incomplete'
                result['missing'].extend(errors)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(bool(result.get('missing')))
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
