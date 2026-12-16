"""Public, signed catalog snapshots. Only the installed extension defines trusted origins and key."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request

import industry_modules as modules

LIMIT = 1024 * 1024
INDEX = 'catalog.signed.json'
ID = re.compile(r'[a-z][a-z0-9-]{0,63}')
VERSION = re.compile(r'[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}')
DIGEST = re.compile(r'[0-9a-f]{64}')


class Unavailable(ValueError):
    """Only transport unavailability permits a previously verified offline snapshot."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def check_url(url):
    if not isinstance(url, str) or any(c.isspace() for c in url) or '\\' in url:
        raise ValueError('请提供有效的 HTTPS 地址')
    parts = urllib.parse.urlsplit(url)
    if (not parts.hostname or parts.username is not None or parts.query or parts.fragment
            or not (parts.scheme == 'https' or (parts.scheme == 'http' and parts.hostname == '127.0.0.1'))):
        raise ValueError('来源需要受信 HTTPS 直链或本机回环测试地址')
    return parts


def check_channel(channel):
    if (not isinstance(channel, dict) or channel.keys() - {'publicKey', 'online', 'intranet'}
            or not isinstance(channel.get('publicKey'), str) or not DIGEST.fullmatch(channel['publicKey'])
            or not ('online' in channel or 'intranet' in channel)):
        raise ValueError('核心分发配置仅允许验签公钥和已登记的公开或内网来源')
    for name in ('online', 'intranet'):
        if name in channel:
            check_url(channel[name])


def _read_zip(opener, url, maximum):
    """Resume a short HTTP body in memory. The caller still checks the pinned SHA-256."""
    data = bytearray()
    total = None
    for _ in range(16):
        start = len(data)
        request = urllib.request.Request(url)
        if start:
            request.add_header('Range', f'bytes={start}-')
        with opener.open(request, timeout=12) as reply:
            if not start:
                if reply.status != 200:
                    raise ValueError('公开资源响应异常')
                length = reply.headers.get('Content-Length')
                if length is None:
                    return reply.read(maximum + 1)
                if not re.fullmatch(r'[0-9]{1,10}', length) or not 0 < int(length) <= maximum:
                    raise ValueError('公开资源长度异常或超限')
                total = int(length)
            elif (reply.status != 206 or
                  reply.headers.get('Content-Range') != f'bytes {start}-{total - 1}/{total}'):
                raise ValueError('行业包续传范围不一致')
            try:
                while len(data) < total:
                    block = reply.read(min(65536, total - len(data)))
                    if not block:
                        break
                    data.extend(block)
            except (OSError, http.client.IncompleteRead):
                if len(data) == start:
                    raise
        if len(data) == total:
            return bytes(data)
        if len(data) == start:
            break
    raise Unavailable('行业包传输中断，请稍后重试')


def download(url, maximum):
    parts = check_url(url)
    handlers = [NoRedirect()]
    if parts.hostname == '127.0.0.1':
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    try:
        if parts.path.endswith('.zip'):
            data = _read_zip(opener, url, maximum)
        else:
            with opener.open(url, timeout=12) as reply:
                if reply.status != 200:
                    raise ValueError('公开资源响应异常')
                data = reply.read(maximum + 1)
    except urllib.error.HTTPError as error:
        error.close()
        kind = Unavailable if error.code in (502, 503, 504) else ValueError
        raise kind(f'资源获取失败 HTTP {error.code}') from error
    except (OSError, http.client.HTTPException) as error:
        raise Unavailable('资源服务不可用') from error
    if len(data) > maximum:
        raise ValueError('公开资源超限')
    return data


def message(revision, registry):
    return json.dumps({'revision': revision, 'registry': registry}, ensure_ascii=False,
                      allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def compatible(registry, previous):
    if (registry.keys() != {'schemaVersion', 'industries'} or registry['schemaVersion'] != 1
            or not isinstance(registry['industries'], list)):
        raise ValueError('行业索引格式不兼容')
    entries, aliases = {}, set()
    for item in registry['industries']:
        key = item['id']
        if not ID.fullmatch(key) or item['preferred'] not in item['releases']:
            raise ValueError('行业标识或首选版本无效')
        if (not isinstance(item['aliases'], list)
                or item.keys() - {'id', 'aliases', 'preferred', 'releases', 'modules', 'manifest'}
                or ('manifest' in item and (key != 'gravure' or item['manifest'] != 'gravure.json'))):
            raise ValueError('行业别名需要列表')
        for name in [key, *item['aliases']]:
            if not name or name.strip() != name or len(name) > 96 or name.casefold() in aliases:
                raise ValueError('行业名称或别名冲突')
            aliases.add(name.casefold())
        module_aliases = set()
        for module, words in item.get('modules', {}).items():
            if (key != 'gravure' or module not in modules.PATHS or not isinstance(words, list)
                    or not words or module not in item['releases'][item['preferred']].get('modules', {})):
                raise ValueError('模块未登记')
            for word in words:
                if not word.strip() or len(word) > 96 or word.strip().casefold() in module_aliases:
                    raise ValueError('模块别名无效或有歧义')
                module_aliases.add(word.strip().casefold())
        for version, pin in item['releases'].items():
            if not VERSION.fullmatch(version) or not DIGEST.fullmatch(pin['sha256']):
                raise ValueError('版本或摘要无效')
            if not all(VERSION.fullmatch(pin['plugin'][k]) for k in ('min', 'before')):
                raise ValueError('插件兼容范围无效')
            if pin.get('sources') != {'offline': True}:
                raise ValueError('独立索引不能重定义下载地址')
            expected = {'gravure': 'gravure', 'wastewater': 'level-playback',
                        'transfer': 'spatial', 'campus': 'spatial'}.get(key, 'template')
            legacy = key == 'wastewater' and version == '1.0.0'
            if (pin.get('dependencies') != {expected: 1} or (not legacy and pin.get('format') != 'zip')
                    or (key != 'gravure' and 'modules' in pin)):
                raise ValueError('索引声明了不支持的行业包依赖或格式')
            for module, info in pin.get('modules', {}).items():
                if not ID.fullmatch(module) or not DIGEST.fullmatch(info['sha256']):
                    raise ValueError('模块标识或摘要无效')
                modules.closure(module, pin['modules'])
        entries[key] = item
    for old in previous['industries']:
        newer = entries.get(old['id'])
        if not newer or not set(old['aliases']).issubset(newer['aliases']):
            raise ValueError('行业索引缺少历史条目')
        for version, pin in old['releases'].items():
            if newer['releases'].get(version) != pin:
                raise ValueError('不能删除或替换已登记的版本，请增加版本号')


def verify(raw, public_key, previous):
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as error:
        raise ValueError('行业索引验签需要 cryptography，请检查插件隔离环境') from error
    try:
        if len(raw) > LIMIT:
            raise ValueError('行业索引超限')
        envelope = json.loads(raw)
        revision, registry = envelope['revision'], envelope['registry']
        if type(revision) is not int or not 1 <= revision < 10**18:
            raise ValueError('索引修订号无效')
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))
        key.verify(bytes.fromhex(envelope['signature']), message(revision, registry))
        compatible(registry, previous)
        return revision, registry
    except InvalidSignature as error:
        raise ValueError('行业索引签名不匹配，未启用') from error
    except (KeyError, TypeError, AttributeError, RecursionError) as error:
        raise ValueError('行业索引结构异常') from error


def cache_root(plugin, roots):
    base = Path(os.environ.get('INDUSTRIAL_AGENT_CACHE', Path.home() / '.cache/industrial-agent'))
    if not base.is_absolute() or base.is_symlink():
        raise ValueError('请指定独立的行业缓存绝对目录')
    base = base.resolve()
    if any(base.is_relative_to(root) for root in (plugin, *roots)):
        raise ValueError('行业缓存不能使用符号链接或写入插件、业务根')
    return base


def _latest(folder, key, installed):
    candidates = sorted(folder.glob('*.json'))
    if not candidates:
        return 0, installed
    path = candidates[-1]
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError('索引缓存路径或大小异常')
    revision, registry = verify(path.read_bytes(), key, {'industries': []})
    if path.name != f'{revision:018d}.json':
        raise ValueError('缓存索引修订号不匹配')
    # An updated core can include releases newer than this machine's last snapshot.
    builtin = {k: v for k, v in installed.items() if k != 'distribution'}
    try:
        compatible(registry, builtin)
    except ValueError:
        compatible(builtin, registry)
        return revision, builtin
    return revision, registry


def _store(folder, revision, raw):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp) / 'snapshot'
        stage.write_bytes(raw)
        try:
            os.link(stage, folder / f'{revision:018d}.json')
        except FileExistsError:
            pass  # A concurrent writer won. Verify the winning snapshot below.


def resolve(installed, plugin, roots, source=None):
    channel = installed.get('distribution')
    if not channel:
        return installed, {'source': 'builtin'}
    check_channel(channel)
    key = channel['publicKey']
    folder = cache_root(plugin, roots) / 'catalogs' / hashlib.sha256(key.encode()).hexdigest()
    if folder.resolve() != folder or any(folder.is_relative_to(root) for root in (plugin, *roots)):
        raise ValueError('索引缓存不能使用符号链接或写入插件、业务根')
    revision, registry = _latest(folder, key, installed)
    state = 'cache' if revision else 'builtin'
    if source in ('auto', 'online', 'intranet'):
        mirror = os.environ.get('INDUSTRIAL_AGENT_PACKS') if source == 'auto' else None
        selected = source if source != 'auto' else ('intranet' if channel.get('intranet') else 'online')
        try:
            if mirror:
                path = Path(mirror) / INDEX
                if not path.is_absolute() or path.is_symlink():
                    raise ValueError('离线索引需要普通文件和绝对目录')
                if not path.exists():
                    return registry, {'source': state, 'revision': revision}
                if not path.is_file() or path.stat().st_size > LIMIT:
                    raise ValueError('离线索引异常')
                raw, selected = path.read_bytes(), 'offline'
            else:
                if not channel.get(selected):
                    raise ValueError('未登记该索引来源')
                raw = download(channel[selected].rstrip('/') + '/' + INDEX, LIMIT)
        except Unavailable:
            return registry, {'source': state, 'revision': revision, 'offline': True}
        number, updated = verify(raw, key, registry)
        if number < revision or (number == revision and updated != registry):
            raise ValueError('拒绝索引回退或同一修订号内容冲突')
        if number > revision:
            _store(folder, number, raw)
            revision, registry = _latest(folder, key, installed)
            if revision < number or (revision == number and registry != updated):
                raise ValueError('索引并发更新冲突')
        state = selected
    return registry, {'source': state, 'revision': revision}
