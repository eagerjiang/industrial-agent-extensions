"""The gravure module ABI. Each leaf ships its complete starter, including its lockfile."""

EXAMPLES = 'skills/hmi-screen-design/examples/industrial-3d'
GENERATOR = EXAMPLES + '/scripts/create-project.mjs'
SKILLS = {
    'registration': 'registration-monitor-ui',
    'history': 'registration-history-ui',
    'preparation': 'gravure-production-preparation-ui',
    'engineering': 'gravure-process-engineering-ui',
    'configuration': 'gravure-machine-configuration',
    'metallic': 'gravure-metallic-parts',
}
PATHS = {
    **{key: ('skills/' + skill,) for key, skill in SKILLS.items()},
    'overview': (GENERATOR, EXAMPLES + '/assets/gravure'),
    'hmi': ('skills/hmi-development/scripts/create-gravure-hmi.mjs',
            'skills/hmi-development/assets/gravure-hmi', 'skills/hmi-development/assets/gravure-model-files.json'),
}
REQUIRES = {'hmi': ['preparation', 'overview']}


def closure(module, pins):
    order = []

    def visit(key):
        if key in order:
            return
        if key not in PATHS or key not in pins or pins[key].get('requires') != REQUIRES.get(key, []):
            raise ValueError('未登记模块或依赖不兼容，不能改为整包下载')
        for dep in REQUIRES.get(key, []):
            visit(dep)
        order.append(key)

    visit(module)
    return order


def check_files(module, files):
    prefixes = PATHS[module]
    for name in files.keys() - {'industry.json'}:
        if not any(name == root or name.startswith(root + '/') for root in prefixes):
            raise ValueError('模块混入额外资源')
    if module in SKILLS:
        required = [prefixes[0] + '/SKILL.md']
        if module in ('registration', 'history', 'preparation', 'engineering'):
            required.extend(prefixes[0] + '/' + path for path in (
                'assets/starter/package-lock.json', 'assets/starter/src/App.vue', 'scripts/create-project.mjs'))
        elif module == 'metallic':
            required.append(prefixes[0] + '/assets/gravure-line.glb')
        else:
            required.append(prefixes[0] + '/assets/index.html')
    elif module == 'overview':
        required = [GENERATOR, prefixes[1] + '/GravureLine.vue']
    else:
        required = [prefixes[0], prefixes[1] + '/src/main.ts', prefixes[2]]
    if any(not files.get(key) for key in required):
        raise ValueError('模块入口或依赖文件缺失')
