"""Bounded, local source inventory. No imports or commands from the business tree."""
import hashlib
import json
import os
from pathlib import Path
import re
from typing import NamedTuple

from industry_sources import unique_object
from workspace_data import excluded

MAX_FILE = 2 * 1024 * 1024
SOURCE = {'.vue', '.js', '.ts', '.jsx', '.tsx', '.mjs', '.cjs', '.c', '.h', '.cpp',
          '.st', '.py', '.sql', '.json', '.toml', '.conf', '.yaml', '.yml', '.txt',
          '.md', '.csv', '.xml', '.scss', '.css', '.html', '.sh'}
IGNORE = {'vendor', 'coverage', 'venv', 'target', 'out', 'release', 'outputs', 'output',
          'third_party', 'cache', 'bower_components'}
MARKERS = {'package.json', 'CMakeLists.txt', 'Dockerfile', 'requirements.txt',
           'pyproject.toml', 'ubique-manifest.json', 'pnpm-lock.yaml', 'go.mod'}


def parse(text):
    return json.loads(text, object_pairs_hook=unique_object)


def inventory(root, errors):
    files, hashes = {}, {}
    total = 0
    def failed(_):
        raise ValueError('存在不可访问目录，不能确认扫描范围')
    for folder, dirs, names in os.walk(root, onerror=failed):
        base = Path(folder)
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in IGNORE
                         and not excluded(Path(d)))
        for d in dirs.copy():
            if (base / d).is_symlink():
                errors.append('跳过链接目录 ' + (base / d).relative_to(root).as_posix())
                dirs.remove(d)
        for name in sorted(names):
            p = base / name
            rel = p.relative_to(root)
            if (excluded(rel) or name.startswith('.') or
                    (name not in MARKERS and p.suffix.lower() not in SOURCE) or
                    re.search(r'(?i)credential|secret|password|private[_-]?key|token[.]', name)):
                continue
            key = rel.as_posix()
            if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_FILE:
                errors.append('跳过链接、特殊或过大文件 ' + key)
                continue
            with p.open('rb') as f:
                raw = f.read(MAX_FILE + 1)
            total += len(raw)
            if len(raw) > MAX_FILE or total > 64 * 1024 * 1024 or len(files) >= 8000:
                raise ValueError('超出本地分析限额，请明确较小的业务范围')
            hashes[key] = hashlib.sha256(raw).hexdigest()
            try:
                text = raw.decode('utf-8-sig')
            except UnicodeError:
                errors.append('无法按 UTF-8 解析 ' + key)
                continue
            files[key] = text
    return files, hashes


class Source(NamedTuple):
    path: str
    text: str

    def find(self, pattern):
        hit = re.search(pattern, self.text, re.M)
        if hit:
            return dict(path=self.path, line=self.text.count('\n', 0, hit.start()) + 1)


class Project:
    def __init__(self, folder):
        self.folder = folder
        self.files = {}
        self.features = {}
        self.roles = []
        self.rules = {}

    def at(self, path):
        return self.files.get(path, Source('', ''))

    def match(self, pattern, suffixes):
        for name, file in self.files.items():
            if name.endswith(suffixes):
                evidence = file.find(pattern)
                if evidence:
                    return evidence

    def inspect(self, errors):
        package = self.at('package.json')
        if package.text:
            try:
                meta = parse(package.text)
                deps = {**meta.get('dependencies', {}), **meta.get('devDependencies', {})}
            except (AttributeError, TypeError, ValueError):
                errors.append('无效的项目依赖清单 ' + package.path)
                deps, meta = {}, {}
            for name in ('vue', 'react', 'vue-router', 'primevue', 'pinia', 'vite',
                         'express', 'mqtt', 'antd', 'element-plus', 'pg'):
                if name in deps:
                    version = str(deps[name])
                    self.features[name] = version if re.fullmatch(r'[~^0-9.x*-]{1,40}', version) else 'custom'
            if 'vue' in deps or 'react' in deps:
                self.roles.append('frontend')
            for task in ('build', 'dev', 'start'):
                if isinstance(meta.get('scripts'), dict) and task in meta['scripts']:
                    self.rules[task] = package.find('"' + task + '"')
            if str(meta.get('packageManager', '')).startswith('pnpm@'):
                self.features['packageManager'] = 'pnpm'
            self.rules['dependencies'] = package.find(r'\S')
        if self.at('pnpm-lock.yaml').find(r"""^lockfileVersion:\s*['"]?9\.0['"]?\s*$"""):
            self.features['lockVersion'] = '9.0'
        web = ('.vue', '.ts', '.js', '.jsx', '.tsx')
        signals = {
            'app': (r'\b(?:createApp|createRoot)\s*\(', web),
            'route': (r'\b(?:createRouter|createBrowserRouter)\s*\(', web),
            'menu': (r"""\bto:\s*['"]/""", ('.vue', '.tsx', '.jsx')),
            'subscription': (r'\buseLiveData\s*\(\s*\[', web),
            'wsPath': (r"""WS_PATH\s*=\s*['"]/ws/['"]""", web),
            'connection': (r'\bsetupTdsConnection\s*\(\s*\{', web),
            'writeApi': (r'new WriteObjects\(', web),
            'readResponse': (r'\bisReadObjectsResponse\(\w+\)', web),
            'writeResponse': (r'\bisWriteObjectsResponse\(\w+\)', web),
            'writeRequest': (r'\bwriteable:\s*true\b', ('.vue', '.tsx')),
            'subscribeHook': (r'\bsubscribe\(ids\)', web),
            'gateway': (r'\b(?:RealtimeConnector\(|import od_livedata\b)', ('.py',)),
            'modbus': (r'\bModbusTCPServer\(', ('.py',)),
            'alarmService': (r'\bclass \w+\(AlarmServer\)', ('.py',)),
            'users': (r"""app\.use\(['"]/api/users""", web),
            'userTable': (r'(?i)CREATE TABLE (?:IF NOT EXISTS )?[^\w\n]?users\b', ('.sql',)),
            'alarmTable': (r'(?i)CREATE TABLE (?:IF NOT EXISTS )?[^\w\n]?alarms\b', ('.sql',)),
            'init': (r'^\s*void\s+rt_main_init\s*\(', ('.c',)),
            'cycle': (r'^\s*void\s+rt_main_cyc\s*\(', ('.c',)),
            'cyclicHook': (r'^[ \t]*rt_main_cyc\s*\(\s*\)\s*;', ('.c',)),
            'initHook': (r'^[ \t]*rt_main_init\s*\(\s*\)\s*;', ('.c',)),
            'odInit': (r'^[ \t]*ObjectDictionary_Initialize\s*\(\s*\)\s*;', ('.c',)),
            'plc': (r'(?i)^\s*(?:PROGRAM|FUNCTION_BLOCK)\s+', ('.st',)),
            'proxy': (r'(?i)(?:svc_com_ws_port\s*=\s*27001|proxy_pass [^;\n]+:27001)', ('.cjs','.conf')),
        }
        for key, (pattern, types) in signals.items():
            hit = self.match(pattern, types)
            if hit:
                self.rules[key] = hit
        for key, role in [('gateway', 'gateway'), ('alarmService', 'alarm-server'),
                          ('users', 'user-backend'), ('userTable', 'user-database'),
                          ('alarmTable', 'alarm-database'), ('plc', 'plc'), ('cycle', 'rt')]:
            if key in self.rules:
                self.roles.append(role)
        if 'frontend' in self.roles:
            if {'subscription', 'connection'} & self.rules.keys():
                self.roles.append('hmi')
            else:
                self.roles.append('standalone-candidate')
        if not self.roles:
            self.roles.append('unknown')
        return dict(path=self.folder, roles=self.roles, features=self.features)


def identify(files, errors):
    roots = {Path(key).parent for key in files if Path(key).name in MARKERS}
    for path in map(Path, files):
        if path.suffix.lower() == '.st' and not roots.intersection(path.parents):
            roots.add(path.parent)
    projects = {folder: Project(folder.as_posix()) for folder in sorted(roots)}
    for name, text in files.items():
        for parent in Path(name).parents:
            if parent in projects:
                projects[parent].files[Path(name).relative_to(parent).as_posix()] = Source(name, text)
                break
    profile = [p.inspect(errors) for p in projects.values()]
    for folder, p in projects.items():
        if p.roles == ['unknown'] and roots.intersection(folder.parents):
            p.roles[:] = ['auxiliary-candidate']
    return list(projects.values()), profile
