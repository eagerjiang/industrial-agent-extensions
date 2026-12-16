"""Local, conservative routing. Never send a prompt, document or project name to a mirror."""
import hashlib
import re

from industry_sources import discover, number
from workspace_data import area_path, indexed_path, read_manifest

FULL = re.compile(r'完整项目|整套|整机项目|整个项目|全套|完整应用|完整工程|整线项目|full project|项目[，, ]*(?:包含|含|包括)')
LOCAL = re.compile(r'仅|只[要需做想改加用]|单独|局部|模块|页面|功能|组件|界面|看板|部件|监测|监控|调试')
EDIT = re.compile(r'文案|标题|颜色|配色|字号|字体|样式|间距|边距|对齐|布局|按钮|错别字|改名')
CREATE = re.compile(r'生成|新建|创建|新增|开发|帮我做|帮我写|只做|仅做|做个|做一|制作|搭建|添加|复用|下载|获取|需要一个|想要一个|create|build')
PROJECT = re.compile(r'项目|工程|全套|整套|应用|示范|示例|模板|模版|三维|预设|整线|project|demo|template')
UNSUPPORTED = re.compile(r'柔印|柔版|胶印|凸版|丝网印刷|数码印刷')
LABEL = re.compile(r'^\s*(?:行业|设备类型|机型|industry)\s*[:：=]\s*(.{1,96})$', re.I | re.M)


def machine_change(request):
    """A bounded revision, never an instruction to discover or download a new pack."""
    if not isinstance(request, str):
        return None
    match = re.fullmatch(r'\s*(?:请|帮我)?(?:把|将)?机型\s*(?:改为|改成|调整为)\s*'
                         r'(\d{1,2}|十[一二三四五]?|[一二三四五六七八九])\s*色'
                         r'(?:[，, ]*\s*(?:其他|其它|其余)(?:保持)?不变)?[。！!]?\s*', request)
    return number(match[1]) if match else None


def intent(request):
    if not isinstance(request, str) or not request.strip():
        raise ValueError('请提供需要匹配的任务')
    text = request.strip().casefold()
    if machine_change(request) is not None:
        return None
    if re.search(r'不要下载|无需下载|禁止下载|不下载|只读|解释|介绍|怎么|是什么|能否|是否|[?？]|'
                 r'不写代码|不改代码|不修改|只出方案|仅出方案|项目方案|工程方案|先出方案', text):
        return {'status': 'none', 'reason': '当前任务未明确需要模板，保留本地工程'}
    if re.search(r'升级|回退|回滚', text):
        return {'status': 'review', 'reason': '先核对工程实际采用的版本和客户差异，不能按首次生成处理'}
    if not CREATE.search(text) or (EDIT.search(text) and not re.search(r'(?:生成|新建|创建).{0,32}(?:项目|应用|工程)[，,。 ]', text)):
        return {'status': 'none', 'reason': '当前任务未明确需要模板，保留本地工程'}
    if re.search(r'不要|不需要|不是|排除|除了|而非|或者|还是|不做|别用|不用', text):
        return {'status': 'clarify', 'reason': '请核实任务范围和排除项'}
    return None


def contains(text, alias):
    word = alias.strip().casefold()
    if word.isascii():
        return re.search(r'(?<![a-z0-9_])' + re.escape(word) + r'(?![a-z0-9_])', text)
    return word in text


def industries(text, registry):
    return {item['id'] for item in registry['industries']
            if any(contains(text.casefold(), name) for name in [item['id'], *item['aliases']])}


def evidence(root, roots, old, registry):
    if old.get('industry'):
        yield 'plan', industries(old['industry'], registry) or {old['industry']}
    if not root:
        return
    record = read_manifest(root, area_path(root))
    confirmed = record.get('confirmed', {}).get('industry')
    if isinstance(confirmed, str):
        yield 'confirmed', industries(confirmed, registry) or {'unknown'}
    for project in record['projects']:
        base = indexed_path(root, project, roots)
        for relative in ('src/components/gravure/GravureLine.vue', 'src/gravure/profile.json'):
            marker = base / relative
            if marker.is_file() and marker.resolve() == marker:
                yield 'code', {'gravure'}
        structure = base / 'src/machineStructure.ts'
        if (structure.is_file() and structure.resolve() == structure and structure.stat().st_size <= 16384
                and b'gravureMachineStructure' in structure.read_bytes()):
            yield 'code', {'gravure'}
    for path, source in discover(root, record, roots).items():
        if (source.get('role') in ('framework', 'excluded') or path.suffix.lower() not in ('.md', '.txt', '.rst')
                or not path.is_file() or path.is_symlink() or path.stat().st_size > 256 * 1024):
            continue
        data = path.read_bytes()
        if source.get('sha256') and hashlib.sha256(data).hexdigest() != source['sha256']:
            yield 'stale', {'unknown'}
            continue
        try:
            labels = LABEL.findall(data.decode('utf-8-sig'))
        except UnicodeError:
            continue
        for label in labels:
            matches = industries(label, registry)
            if matches or UNSUPPORTED.search(label):
                yield 'document', matches or {'unknown'}


def decide(request, registry, root, roots, old):
    stopped = intent(request)
    if stopped:
        return stopped
    text = request.strip().casefold()
    named = industries(text, registry)
    if UNSUPPORTED.search(text) and not any(UNSUPPORTED.search(alias) and contains(text, alias)
            for item in registry['industries'] for alias in item['aliases']):
        return {'status': 'clarify' if named else 'unsupported', 'reason': '印刷工艺不匹配，不能套用凹印包'}
    facts = list(evidence(root, roots, old, registry))
    options = named.union(*(keys for _, keys in facts))
    if machine_change(request) is not None:
        if not root or old.get('industry') != 'gravure' or not old.get('version') or options != {'gravure'}:
            return {'status': 'clarify', 'reason': '变更机型前需核实已有凹印工程和锁定版本'}
        return {'status': 'matched', 'industry': 'gravure', 'module': None, 'scope': 'update',
                'evidence': sorted({key for key, _ in facts})}
    if len(options) > 1 or 'unknown' in options or (not named and options and '印刷' in text and 'gravure' not in options):
        return {'status': 'clarify', 'reason': '需求与工程依据冲突或存在多个行业，请确认目标'}
    whole = FULL.search(text) or re.search(r'(?:生成|创建|新建|搭建)[^，。；,;]{0,48}(?:带|包含|包括)[^，。；,;]{1,40}的[^，。；,;]{0,20}(?:项目|工程)(?:$|[，。；,; ])', text)
    local = LOCAL.search(text)
    if not options:
        ambiguous = local or '印刷' in text or '设备' in text
        return {'status': 'clarify' if ambiguous else 'unsupported', 'reason': '没有唯一匹配，请核对行业或按无包流程开发'}
    identity = next(iter(options))
    item = next((item for item in registry['industries'] if item['id'] == identity), None)
    if not item:
        return {'status': 'unsupported', 'reason': '当前行业没有已登记的资源'}
    matches = [key for key, names in item.get('modules', {}).items() if any(contains(text, name) for name in names)]
    if (identity == 'gravure' and not matches and not whole
            and re.search(r'(?:凹版印刷机|凹版机|凹印机)[。！! ]*$', text) and not PROJECT.search(text)):
        matches = ['hmi']
    if whole and re.search(r'只[要需做想改加用]|仅|单独|局部', text):
        return {'status': 'clarify', 'reason': '请核实需要整套项目还是指定模块'}
    if identity == 'gravure' and not whole:
        if 'history' in matches and 'registration' in matches and not re.search(r'和|以及|、|同时', text):
            matches.remove('registration')
        if not matches and re.search(r'(?:三维|3d)\s*(?:模型|总览|整线|场景|示范|项目|界面|展示|可视化)?[。！! ]*$', text):
            matches = ['overview']
    # A spatial or level demo is a single template, with no separately packaged pages.
    standalone = ((identity in ('transfer', 'campus') and re.search(r'三维|3d|场景|仿真|示范', text))
                  or (identity == 'wastewater' and re.search(r'液位|回放|模拟|示范', text)))
    if standalone and named and not matches and not item.get('modules'):
        return {'status': 'matched', 'industry': identity, 'module': None,
                'scope': 'full', 'evidence': sorted({key for key, _ in facts} | {'request'})}
    if not whole and (len(matches) > 1 or (local and not matches)):
        return {'status': 'clarify', 'reason': '请核实需要的模块，不自动扩大为整包'}
    module = matches[0] if matches and not whole else None
    if not module and (not named or not (whole or PROJECT.search(text))):
        return {'status': 'clarify', 'reason': '请核实行业和完整项目范围'}
    return {'status': 'matched', 'industry': identity, 'module': module, 'scope': 'module' if module else 'full',
            'evidence': sorted({key for key, _ in facts} | ({'request'} if named else set()))}
