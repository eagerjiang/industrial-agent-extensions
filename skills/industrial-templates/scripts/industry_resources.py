"""Verify pinned industry packages and expose only checked files."""
import hashlib
import io
import json
import stat
import zipfile
import os
from pathlib import Path
import re
import tempfile

import industry_catalog as catalog
import industry_modules as modules
import level_simulation

MAX_ARCHIVE = 32 * 1024 * 1024
MAX_BYTES = 256 * 1024


def plugin_version(plugin):
    """Legacy package field 'plugin' constrains the extension runtime, never the host."""
    record = json.loads((plugin / 'extension.json').read_text(encoding='utf-8'))
    if record.get('id') != 'industrial-agent-extensions' or record.get('contractVersion') != 1:
        raise ValueError('扩展运行时清单不兼容')
    version(record.get('version'))
    return record['version']


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}', value):
        raise ValueError('行业包或插件版本格式错误')
    return tuple(map(int, value.split('.')))


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('行业包包含重复字段')
    return obj


def validate(data, identity, requested, pin, installed):
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != pin['sha256']:
        raise ValueError('行业资源超过限制或 SHA-256 不匹配')
    try:
        pack = json.loads(data.decode('utf-8'), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError('行业资源无法解析') from error
    keys = {'id', 'version', 'mode', 'entry', 'dependencies', 'plugin', 'defaults', 'scenarios'}
    if (not isinstance(pack, dict) or pack.keys() != keys or pack['id'] != identity
            or pack['version'] != requested or pack['mode'] != 'simulation'):
        raise ValueError('行业、版本、模式或清单字段不匹配')
    bounds = pack['plugin']
    if (not isinstance(bounds, dict) or bounds != pin.get('plugin')
            or bounds.keys() != {'min', 'before'}
            or not version(bounds['min']) <= version(installed) < version(bounds['before'])):
        raise ValueError('行业包与当前插件版本不兼容')
    deps = pack['dependencies']
    if (identity != 'wastewater' or pack['entry'] != 'level-playback'
            or deps != pin.get('dependencies') or deps != {'level-playback': 1}
            or type(deps['level-playback']) is not int):
        raise ValueError('行业包入口或依赖不兼容')
    defaults = pack['defaults']
    spec = level_simulation.FIELDS['tankCount']
    if (not isinstance(defaults, dict) or defaults.keys() != {'tankCount', 'primaryColor'}
            or type(defaults['tankCount']) is not int or not spec['min'] <= defaults['tankCount'] <= spec['max']
            or not isinstance(defaults['primaryColor'], str)
            or not re.fullmatch('#[0-9a-fA-F]{6}', defaults['primaryColor'])):
        raise ValueError('行业包模拟默认值无效')
    scenarios = pack['scenarios']
    if not isinstance(scenarios, dict) or not 1 <= len(scenarios) <= 16:
        raise ValueError('缺少模拟场景或数量超限')
    for label, samples in scenarios.items():
        if (not re.fullmatch(r'(?:进水波动|出水波动|液位(?:回落|上升|平稳)|模拟场景 [0-9]{1,2})', label)
                or not isinstance(samples, list) or not 2 <= len(samples) <= 3600
                or any(type(i) is not int or not 0 <= i <= 100 for i in samples)):
            raise ValueError('液位场景名称或模拟序列无效')
    return pack


def read_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('行业包文件缺失或路径异常')
    with path.open('rb') as stream:
        return stream.read(MAX_ARCHIVE + 1)


def acquire(sources, source, offline_file):
    if source == 'offline' and sources.get(source) is True and offline_file is not None:
        return read_file(offline_file)
    url = sources.get(source)
    if source not in ('online', 'intranet') or not isinstance(url, str):
        raise ValueError('未登记该来源或未指定离线文件')
    try:
        return catalog.download(url, MAX_ARCHIVE)
    except ValueError as error:
        raise ValueError(f'{source} 获取行业资源失败：{error}') from error


def cache_path(plugin, roots, identity, requested, sha):
    if not catalog.ID.fullmatch(identity) or not catalog.DIGEST.fullmatch(sha):
        raise ValueError('行业标识或摘要异常')
    base = catalog.cache_root(plugin, roots) / 'industries'
    path = base / identity / requested / (sha + '.json')
    if path.resolve() != path or any(path.is_relative_to(root) for root in (plugin, *roots)):
        raise ValueError('行业缓存不能使用符号链接或写入插件、业务根')
    return path


def unpack(data, item, selected, pin, installed, module=None):
    """Parse only an archive pinned by the trusted plugin. Never extract arbitrary paths."""
    identity = item['id']
    if len(data) > MAX_ARCHIVE or hashlib.sha256(data).hexdigest() != pin['sha256']:
        raise ValueError('行业 ZIP 超限或 SHA-256 不匹配')
    files = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 3000 or sum(e.file_size for e in entries) > MAX_ARCHIVE:
                raise ValueError('行业包展开体积或文件数量超限')
            seen = set()
            for e in entries:
                key = e.filename
                if (not re.fullmatch(r'[a-zA-Z0-9_./-]+', key) or key.casefold() in seen
                        or any(part in ('', '.', '..') or part.endswith('.') for part in key.split('/'))
                        or not stat.S_ISREG(e.external_attr >> 16) or e.compress_type != zipfile.ZIP_STORED):
                    raise ValueError('行业包文件名、类型或重复路径异常')
                seen.add(key.casefold())
                files[key] = archive.read(e)
        meta = json.loads(files['industry.json'], object_pairs_hook=unique)
        bounds = pin['plugin']
        expected = {'gravure': 'gravure', 'wastewater': 'level-playback',
                    'transfer': 'spatial', 'campus': 'spatial'}.get(identity, 'template')
        contract = dict(id=identity, version=selected, plugin=bounds, mode='simulation', dependencies={expected: 1})
        if module:
            contract.update(module=module, requires=modules.REQUIRES.get(module, []))
        if (meta != contract or meta['dependencies'] != pin['dependencies']
                or not version(bounds['min']) <= version(installed) < version(bounds['before'])):
            raise ValueError('行业包身份、版本或依赖不兼容')
        if module:
            modules.check_files(module, files)
            return meta, files
        if expected == 'template':
            if any(k != 'industry.json' and not k.startswith('template/') for k in files):
                raise ValueError('通用示范文件超出 template 目录')
            pack = meta
            required = ['template/index.html', 'template/README.md']
        elif identity in ('gravure', 'wastewater'):
            raw = files[f'references/industries/{identity}.json']
            pack = json.loads(raw, object_pairs_hook=unique)
            if any(pack[k] != meta[k] for k in ('id', 'version', 'mode')):
                raise ValueError('行业清单与包版本不一致')
            if identity == 'wastewater':
                validate(raw, identity, selected, {**pin, 'sha256': hashlib.sha256(raw).hexdigest()}, installed)
                required = ['references/industries/level.html.in']
            else:
                required = [pack['generator'], 'scripts/gravure_demo.py',
                            'skills/hmi-development/assets/gravure-integration/gravure.c']
                for path in pack['resources'].values():
                    if path not in files and not any(k.startswith(path + '/') for k in files):
                        raise ValueError('缺失凹印资源 ' + path)
        else:
            pack = meta
            prefix = 'skills/hmi-screen-design/examples/industrial-3d/'
            required = [prefix + 'scripts/create-project.mjs', prefix + 'assets/spatial/main.js',
                        prefix + 'assets/presets/' + identity + '.js']
        if not all(k in files for k in required):
            raise ValueError('缺失行业入口或资源')
    except (zipfile.BadZipFile, KeyError, TypeError, RecursionError, RuntimeError) as error:
        raise ValueError('行业包损坏或格式不匹配') from error
    return pack, files


def materialize(path, files, writable):
    directory = path.with_suffix('.files')
    if not directory.exists() and writable:
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            stage = Path(tmp) / 'files'
            for name, data in files.items():
                dest = stage / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
            if not directory.exists():
                stage.rename(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError('行业资源目录异常或缺失，请重新同步')
    actual = set()
    for child in directory.rglob('*'):
        name = child.relative_to(directory).as_posix()
        if child.is_symlink() or not (child.is_dir() or child.is_file()):
            raise ValueError('行业资源含异常路径')
        if child.is_file():
            if name not in files or child.stat().st_size != len(files[name]) or child.read_bytes() != files[name]:
                raise ValueError('行业缓存内容已变化 ' + name)
            actual.add(name)
    if actual != files.keys():
        raise ValueError('行业缓存文件缺失')
    return directory


def auto_source(pin, filename):
    folder = os.environ.get('INDUSTRIAL_AGENT_PACKS')
    if folder:
        path = Path(folder)
        if not path.is_absolute():
            raise ValueError('离线包目录需要绝对路径')
        return 'offline', path / filename
    for channel in ('intranet', 'online'):
        if channel in pin['sources']:
            return channel, None
    raise ValueError(f'{filename} 未配置下载源，请提供已登记的离线包')


def load(item, plugin, roots, old, requested=None, source=None, offline_file=None, module=None):
    """Return the selected pack and a transient receipt. Never downgrade a pinned project."""
    identity = item['id']
    pinned = old.get('version')
    selected = requested or pinned or item['preferred']
    version(selected)
    pin = item['releases'].get(selected)
    if not isinstance(pin, dict) or not re.fullmatch('[0-9a-f]{64}', str(pin.get('sha256'))):
        raise ValueError(f'{identity} {selected} 版本或摘要未登记')
    sha = pin['sha256']
    if pinned == selected and 'resource' in old and old['resource'].get('sha256') != sha:
        raise ValueError('项目已用版本的行业包摘要发生变化，请核实来源')
    bounds = pin['plugin']
    if not version(bounds['min']) <= version(plugin_version(plugin)) < version(bounds['before']):
        raise ValueError('行业包与当前插件版本不兼容')
    if module:
        return load_modules(item, plugin, roots, selected, pin, source, offline_file, module)
    if not source and not (requested or pinned):
        file = cache_path(plugin, roots, identity, selected, sha)
        if not file.with_suffix('.zip' if pin.get('format') == 'zip' else '.json').exists():
            return None, None
    return load_file(item, plugin, roots, selected, pin, source, offline_file)


def load_file(item, plugin, roots, selected, pin, source, offline_file, module=None):
    identity = item['id']
    sha = pin['sha256']
    path = cache_path(plugin, roots, identity, selected, sha)
    zipped = pin.get('format') == 'zip'
    filename = f'{identity}-{selected}' + ('.zip' if zipped else '.json')
    if module:
        filename = f'modules/{identity}-{selected}-{module}.zip'
    if zipped:
        path = path.with_suffix('.zip')
        if path.is_symlink():
            raise ValueError('行业缓存不能使用符号链接')
    if path.exists():
        data = read_file(path)
        used = 'cache'
    elif source:
        sources = dict(pin['sources'])
        for channel, base in item.get('_origins', {}).items():
            sources.setdefault(channel, base.rstrip('/') + '/' + filename)
        if source == 'auto':
            source, offline_file = auto_source({'sources': sources}, filename)
        data = acquire(sources, source, offline_file)
        used = source
    else:
        raise ValueError(f'{identity} {selected} 行业缓存缺失，请按登记来源获取或离线导入')
    installed = plugin_version(plugin)
    if zipped:
        pack, files = unpack(data, item, selected, pin, installed, module)
    else:
        pack = validate(data, identity, selected, pin, installed)
    if used != 'cache':
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as folder:
            staged = Path(folder) / 'industry'
            staged.write_bytes(data)
            try:
                os.link(staged, path)
            except FileExistsError:
                if read_file(path) != data:
                    raise ValueError('缓存已变化，请核实后重试')
    result = {'id': identity, 'version': selected, 'sha256': sha, 'source': used,
              'pluginVersion': installed, 'dependencies': pin['dependencies']}
    if zipped and not module:
        result['directory'] = str(materialize(path, files, bool(source)))
    return (files if module else pack), result


def load_modules(item, plugin, roots, selected, pin, source, offline_file, module):
    if item['id'] != 'gravure':
        raise ValueError('该行业未登记独立模块')
    pins = pin.get('modules', {})
    order = modules.closure(module, pins)
    if offline_file and len(order) > 1:
        raise ValueError('多个模块请使用 INDUSTRIAL_AGENT_PACKS 离线目录')
    full = cache_path(plugin, roots, item['id'], selected, pin['sha256']).with_suffix('.zip')
    if full.exists():
        _, result = load_file(item, plugin, roots, selected, pin, None, None)
        return None, dict(result, module=module, requires=order[:-1], reuse='full')
    parts, files = [], {}
    for key in order:
        partial = {**pin, 'sha256': pins[key]['sha256'], 'sources': {'offline': True}}
        content, info = load_file(item, plugin, roots, selected, partial, source, offline_file, key)
        parts.append({'module': key, 'source': info['source'], 'sha256': info['sha256']})
        for name, data in content.items():
            if name == 'industry.json':
                continue
            if name in files:
                raise ValueError('模块资源路径冲突')
            files[name] = data
    digest = hashlib.sha256(json.dumps([p['sha256'] for p in parts]).encode()).hexdigest()
    path = cache_path(plugin, roots, item['id'], selected, digest)
    return None, dict(info, module=module, requires=order[:-1], parts=parts,
                      directory=str(materialize(path, files, bool(source))))
