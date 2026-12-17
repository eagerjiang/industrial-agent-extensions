"""Select candidates for the existing gravure simulation adapter, never apply."""
import re

STANDARD = {'hmi': 'hmi', 'rt': 'rt-app', 'gateway': 'edge-gateway'}


def select(projects, errors, warnings):
    result = {}
    for role in STANDARD:
        found = [p for p in projects if role in p.roles]
        if len(found) == 1:
            result[role] = found[0]
        elif found:
            errors.append('目标不唯一 ' + role + ' ' + ', '.join(p.folder for p in found))
        elif role == 'gateway':
            # An independent consumer is required by the simulator, not by HMI reads.
            warnings.append('未识别网关，未核对网关消费路径')
        else:
            errors.append('未确认目标 ' + role)
    for p in projects:
        if 'standalone-candidate' in p.roles:
            warnings.append('独立前端候选，不能自动认作业务 HMI ' + p.folder)
        if 'unknown' in p.roles or 'auxiliary-candidate' in p.roles:
            warnings.append('未确认独立业务职责 ' + p.folder)
    return result


def plan(projects, targets, flows, errors):
    chosen = {role: p.folder for role, p in targets.items()}
    gaps = []
    hmi = targets.get('hmi')
    frontends = [p for p in projects if 'frontend' in p.roles]
    alt = (not hmi and len(frontends) == 1 and 'react' in frontends[0].features)
    plc = any('plc' in p.roles for p in projects)
    if alt or (plc and 'rt' not in targets):
        level = 'C'
        gaps.append('需要按实际 UI 或控制框架重新实现')
    elif len(chosen) != len(STANDARD):
        level = None
        gaps.append('仿真适配器缺少唯一目标 ' + ', '.join(sorted(STANDARD.keys() - chosen.keys())))
    else:
        tech = hmi.features
        if chosen != STANDARD:
            gaps.append('需重新映射业务目录')
        if not {'primevue', 'vue-router'} <= tech.keys():
            gaps.append('核实组件库和路由实现')
        if tech.get('lockVersion') != '9.0' or tech.get('packageManager') != 'pnpm':
            gaps.append('核实依赖管理与锁文件')
        if not {'app', 'route', 'menu', 'connection', 'writeApi', 'readResponse', 'subscribeHook'} <= hmi.rules.keys():
            gaps.append('核实页面、菜单或通信接入点')
        if len(flows['channels']) != 2:
            gaps.append('核实 RT 数据消费者')
        objects = {row['key']: row for row in flows['objects']}
        for key in ('rt_error.error_flag', 'rt_error.error_nr'):
            obj = objects.get(key)
            if not obj or not all(obj[k] for k in ('hmiReferences','gatewayReads','rtAssignments')):
                gaps.append('核实诊断对象与读写来源 ' + key)
        for role, files in {
            'hmi': ('src/router/index.js', 'src/layout/AppSidebar.vue', 'src/views/Dashboard.vue',
                    'src/App.vue', 'src/assets/available_objects.js', 'src/assets/all_available_objects.ts'),
            'rt': ('application/rt_main.c', 'CMakeLists.txt', 'object_dictionary/previous_session.json',
                   'generated/available_objects.json', 'generated/object_dictionary_generated.c'),
            'gateway': ('src/assets/available_objects.json',)
        }.items():
            gaps.extend('映射入口 ' + role + '/' + path for path in files if path not in targets[role].files)
        if not re.match(r'^[~^]?3\.', tech.get('vue', '')):
            level = 'C'
            gaps.append('当前仿真适配器需要 Vue 3')
        elif errors:
            level = None
        else:
            level = 'B' if gaps else 'A'
    if gaps:
        errors.append('当前适配器须先处理差异')
    return dict(adapter='gravure-simulation', candidate=level, targets=chosen, gaps=gaps,
                autoApply=False, simulationOnly=True,
                nextStep='人工核对差异和工程归属' if errors else '核对主档案、工艺与定制后执行只读 plan')
