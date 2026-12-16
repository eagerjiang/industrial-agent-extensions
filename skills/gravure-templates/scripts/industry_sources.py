"""Read bounded, local customer evidence without running document code."""
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import zipfile

from workspace_data import excluded, indexed_path, source_directories, source_directory

MAX_BYTES = 16 * 1024 * 1024
EXTRACTOR_VERSION = 7


def discover(root, record, roots):
    """Explicit entries win; scan only registered projects and declared source folders."""
    files = {}
    for item in record['sources']:
        path = indexed_path(root, item, roots)
        base = roots[item['workspace']] if 'workspace' in item else root
        if excluded(Path(item['path'])) or excluded(path.relative_to(base)):
            raise ValueError('不能索引本机环境、缓存或密钥文件')
        if path in files:
            metadata = lambda entry: {k: v for k, v in entry.items() if k not in ('path', 'workspace')}
            if metadata(files[path]) != metadata(item):
                raise ValueError('同一原件登记信息冲突，需核实版本、归属或提取记录：' + item['path'])
            continue
        files[path] = item

    directories = []
    for project in [{'path': '.'}, *record['projects']]:
        folder = indexed_path(root, project, roots)
        for name in ('documentation', 'document', 'docs'):
            directory = folder / name
            if not directory.is_dir() or directory.is_symlink():
                continue
            directories.append((directory, project))
    for item in source_directories(record):
        directory = source_directory(root, item, roots)
        if not directory.is_dir():
            raise ValueError('已登记资料目录不存在或不是目录：' + item['path'])
        directories.append((directory, item))
    visited = set()
    for directory, scope in directories:
        base = roots[scope['workspace']] if 'workspace' in scope else root
        pending = [directory]
        while pending:
            folder = pending.pop()
            if folder in visited:
                continue
            visited.add(folder)
            for path in sorted(folder.iterdir()):
                if path.is_symlink() or excluded(path.relative_to(base)):
                    continue
                if path.is_dir():
                    pending.append(path)
                elif path.is_file():
                    item = {'path': path.relative_to(base).as_posix()}
                    if 'workspace' in scope:
                        item['workspace'] = scope['workspace']
                    files.setdefault(path, item)
    return files


class SourceFormatError(ValueError):
    """A safe diagnostic that contains no raw document values."""


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SourceFormatError('JSON 存在重复键，不能静默选择后值；需核实原件')
        result[key] = value
    return result


def json_location(*keys):
    if all(key.isidentifier() for key in keys):
        return '.'.join(keys)
    return 'JSON Pointer ' + ''.join('/' + key.replace('~', '~0').replace('/', '~1') for key in keys)


def _sheets(data):
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in book:
            if (sheet.max_row or 0) * (sheet.max_column or 0) > 200000:
                raise ValueError('工作表过大，请按需读取')
            for row in sheet.iter_rows():
                cells = [cell for cell in row if cell.value is not None]
                if cells:
                    yield f'{sheet.title}!{cells[0].coordinate}:{cells[-1].coordinate}', ' '.join(str(c.value) for c in cells)
    finally:
        book.close()


def lines(path, data):
    ext = path.suffix.lower()
    if ext in ('.xlsx', '.docx'):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_BYTES * 4:
                raise ValueError('展开体积超限，请按需读取')
        if ext == '.xlsx':
            yield from _sheets(data)
        else:
            from docx import Document
            doc = Document(io.BytesIO(data))
            for i, paragraph in enumerate(doc.paragraphs, 1):
                yield f'段落 {i}', paragraph.text
            for i, table in enumerate(doc.tables, 1):
                for n, row in enumerate(table.rows, 1):
                    yield f'表 {i} 行 {n}', ' '.join(c.text for c in row.cells)
    elif ext == '.pdf':
        from pypdf import PdfReader
        for i, page in enumerate(PdfReader(io.BytesIO(data)).pages, 1):
            yield f'页 {i}', page.extract_text() or ''
    elif ext in ('.md', '.txt', '.csv', '.json', '.rst', '.tsv'):
        text = data.decode('utf-8-sig')
        if ext in ('.csv', '.tsv'):
            reader = csv.reader(io.StringIO(text), delimiter=',' if ext == '.csv' else '\t', strict=True)
            previous = 0
            for row in reader:
                first, last = previous + 1, reader.line_num
                previous = last
                yield f'行 {first}' + (f'–{last}' if last != first else ''), ' '.join(row)
        elif ext == '.json':
            obj = json.loads(text, object_pairs_hook=unique_object)
            if not isinstance(obj, dict):
                raise ValueError('需要核实 JSON 结构')
            for key, value in obj.items():
                if key in ('machine', 'recipe', 'design') and isinstance(value, dict):
                    for field, val in value.items():
                        yield json_location(key, field), (field, val)
                else:
                    yield json_location(key), (key, value)
        else:
            for n, line in enumerate(text.splitlines(), 1):
                yield f'行 {n}', line
    else:
        raise ValueError('需要宿主对应格式的读取工具')


NUMBERS = dict(zip('一二三四五六七八九十', range(1, 11)))
NUMBERS.update({'十一': 11, '十二': 12, '十三': 13, '十四': 14, '十五': 15, '单': 1, '双': 2})
NUMBER = r'(?:[+-]?\d{1,6}(?:\.\d{1,6})?|[一二三四五六七八九十单双]{1,4})'
SEP = r'[\s:：=|]*'


def number(token):
    return NUMBERS.get(token, int(token) if token.isdecimal() else token)


def gravure_fields(line, *, retain_unparsed=False):
    """Only explicit simulation/profile facts. No controller addresses or commands."""
    if isinstance(line, tuple):
        key, value = line
        field = {'色组数': 'units', '放卷轴数': 'unwind', '收卷轴数': 'rewind',
                 '首单参与组': 'recipeUnits', '企业主色': 'primaryColor'}.get(key, key)
        if field in ('units', 'unwind', 'rewind', 'recipeUnits', 'primaryColor'):
            yield field, value
        return
    line = re.sub(r'(?<=\d)[,，]\s*(?=PU\d)', '、', line)
    for part in re.split('[。；;，,]', line):
        covered = []
        if re.search(r'示例|可选|原为|不采用|支持范围|例如', part):
            continue
        if re.search(r'待确认|不确定|取消|不要|不参与|并非|不是|改为|或', part):
            if re.search('色|放卷|收卷|首单|PU|参与|单放|双放|单收|双收', part):
                yield 'review', '需核实适用范围或排除条件'
            continue
        unit_range = re.search(r'PU(\d{1,2})\s*[-至~～—]\s*PU(\d{1,2})', part)
        if not unit_range and re.search(r'[至~～]|\d\s*[-—]\s*\d', part):
            if re.search('色|首单|参与|放卷|收卷', part):
                yield 'review', '需核实范围内的具体值'
            continue
        # A recipe count describes participation, not the installed structure.
        recipe = re.search('首单|首个配方|第一单', part) and re.search('参与|参加|启用|投入', part)
        for field, label, suffix in [('units', '色组数(?:量)?|安装色组|印刷色数', '色'),
                                     ('unwind', r'放卷轴数|放卷(?=[:：=\s|])', '放'),
                                     ('rewind', r'收卷轴数|收卷(?=[:：=\s|])', '收')]:
            for match in re.finditer(rf'(?:{label}){SEP}({NUMBER})', part):
                covered.append(match.span())
                yield field, number(match[1])
            for match in re.finditer(rf'(?<![\d.])({NUMBER})\s*{suffix}', part):
                if field == 'units' and recipe and re.match('组', part[match.end():]):
                    continue
                covered.append(match.span())
                yield field, number(match[1])
        match = re.search(rf'(?:主色(?:调)?|品牌色){SEP}(#[a-fA-F0-9]{{6}})(?![a-fA-F0-9])', part)
        if match:
            covered.append(match.span())
            yield 'primaryColor', match[1].lower()
        elif re.search('主色|品牌色', part):
            yield 'review', '需核实企业色值'
        if recipe:
            count = re.search(rf'(?<!首)({NUMBER})\s*(?:个)?(?:色)?组', part)
            if unit_range and part.count('PU') == 2:
                units = ['PU' + str(i) for i in range(int(unit_range[1]), int(unit_range[2]) + 1)]
            elif 'PU' in part and not unit_range:
                units = re.findall(r'PU\d+', part)
            else:
                units = None
            if units is not None:
                if count and number(count[1]) != len(units):
                    yield 'review:recipeUnits' if retain_unparsed else 'review', '首单参与组数量与清单矛盾'
                else:
                    yield 'recipeUnits', units
            elif count:
                yield 'recipeUnits', {'count': number(count[1])}
            elif re.search('全部|所有|全色组|全组', part):
                yield 'recipeUnits', 'all'
            else:
                yield 'review:recipeUnits' if retain_unparsed else 'review', '需核实参与组身份'
        if retain_unparsed:
            remaining = list(part)
            for start, end in covered:
                remaining[start:end] = ' ' * (end - start)
            remaining = ''.join(remaining)
            if recipe:
                remaining = re.sub(r'首单|首个配方|第一单|只有|仅|全部|所有|全色组|全组|全(?=参与|参加|启用|投入)|'
                                   r'参与|参加|启用|投入|PU\d+|' + NUMBER + r'\s*(?:个)?(?:色)?组', '', remaining)
            # Only grammatical wrappers are discarded, never arbitrary business text.
            remaining = re.sub(r'企业|印刷机|凹印机|机|卷|[\s、:：=|（）()至~～—-]', '', remaining)
            if remaining:
                yield 'unparsed', part.strip()


def source_facts(line, at, industry):
    """Keep unsupported evidence opaque; the host, not keyword guesses, resolves it."""
    extract = gravure_fields if industry == 'gravure' else wastewater_fields
    if isinstance(line, tuple):
        key, value = line
        fields = list(extract(line)) if industry in ('gravure', 'wastewater') else []
        if not fields:
            fact = {'field': key, 'value': value, 'at': at}
            if key.casefold() in ('notes', 'note', 'remarks', '备注', '普通备注'):
                fact.update(disposition='明确排除', reason='显式备注字段，仅作参考；业务要求须单列或由宿主复核归属')
            yield fact
        else:
            for key, value in fields:
                yield {'field': key, 'value': value, 'at': at}
        return
    # Keep decimal points and PU lists intact. Clause ordinals are stable on value-only edits.
    line = re.sub(r'(?<=\d)[,，]\s*(?=PU\d)', '、', line)
    for n, part in enumerate(re.split('[。；;，,]', line), 1):
        if not part.strip():
            continue
        fields = list(gravure_fields(part, retain_unparsed=True)) if industry == 'gravure' else (
            list(extract(part)) if industry == 'wastewater' else [('unparsed', part.strip())])
        for key, value in fields:
            if key == 'review' or key.startswith('review:'):
                yield {'field': key.split(':', 1)[1] if ':' in key else 'unparsed:' + at + ':' + str(n),
                       'value': part.strip(), 'at': at, 'text': part.strip(), 'needsReview': value}
                continue
            yield {'field': 'unparsed:' + at + ':' + str(n) if key == 'unparsed' else key,
                   'value': value, 'at': at, 'text': part.strip()}


def wastewater_fields(line):
    if isinstance(line, tuple):
        key, value = line
        field = {'沉淀池数量': 'tankCount', '企业主色': 'primaryColor'}.get(key, key)
        if field in ('tankCount', 'primaryColor'):
            yield field, value
        else:
            yield 'review', '需核实未支持的业务字段'
        return
    for part in re.split('[。；;，,]', line):
        part = part.strip(' \t|')
        if not part:
            continue
        count = re.fullmatch(rf'(?:沉淀池(?:数量|数)?{SEP}({NUMBER}|两)\s*[座个]?|'
                             rf'(?:共|配置|设有)?({NUMBER}|两)\s*[座个]沉淀池)', part)
        color = re.fullmatch(rf'(?:企业主色|主色|品牌色){SEP}(#[a-fA-F0-9]{{6}})', part)
        if count:
            token = count[1] or count[2]
            yield 'tankCount', 2 if token == '两' else number(token)
        elif color:
            yield 'primaryColor', color[1].lower()
        else:
            yield 'review', '需核实沉淀池数量、主色或其他业务要求'


def inspect_source(path, item, industry, previous=None):
    source = {k: item[k] for k in ('path', 'workspace', 'version', 'role', 'reference', 'reason', 'reviewedBy') if k in item}
    source['facts'] = []
    if not path.is_file():
        source.update(status='missing', reason='原件不存在')
        return source
    with path.open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
        digest = hashlib.sha256(data)
        for chunk in iter(lambda: stream.read(65536), b''):
            digest.update(chunk)
        source['sha256'] = digest.hexdigest()
    if item.get('role') in ('framework', 'excluded'):
        if (previous and previous['status'] == item['role'] and previous.get('sha256') != source['sha256']
                and item.get('sha256') != source['sha256']):
            source.update(status='stale', reason='已分类资料发生变化，需复核归属并更新摘要')
            return source
        source['status'] = item['role']
        return source
    if 'facts' in item:
        if item.get('sha256') != source['sha256']:
            source.update(status='stale', reason='原件已变化，需复核宿主提取结果')
            return source
        facts = item['facts']
        if not isinstance(facts, list) or not all(isinstance(f, dict) and isinstance(f.get('field'), str)
                and f['field'] and 'value' in f and isinstance(f.get('at'), str) and f['at'] for f in facts):
            raise ValueError('宿主提取项需要 field、value 和 at')
        if not facts:
            raise ValueError('请填写已核实的业务字段或明确资料归属')
        source.update(status='reviewed', facts=facts)
        return source
    try:
        if len(data) > MAX_BYTES:
            source.update(status='unreadable', reason='超过自动提取上限，需按章节复核')
            return source
        source['extractor'] = EXTRACTOR_VERSION
        if (previous and previous['status'] == 'extracted'
                and {**previous, 'facts': []} == {**source, 'status': 'extracted'}):
            return previous
        facts, review = [], []
        readable = False
        for at, line in lines(path, data):
            if not line or (isinstance(line, str) and not line.strip()):
                continue
            readable = True
            for fact in source_facts(line, at, industry):
                if fact['field'] == 'review':
                    review.append(at + ' ' + fact['value'])
                else:
                    facts.append(fact)
                    if fact.get('needsReview'):
                        review.append(at + ' ' + fact['needsReview'])
        source.update(status='extracted' if facts else 'unclassified', facts=facts)
        if review:
            source.update(status='unclassified', reason='，'.join(review))
        if not readable:
            source.update(status='unreadable', reason='无可提取文本，需复核原件或 OCR')
    except SourceFormatError as error:
        source.update(status='unreadable', reason=str(error))
    except ImportError as error:
        source.update(status='unreadable', reason='缺少可选读取工具 ' + str(error.name))
    except Exception as error:
        # Malformed office/PDF parsers raise library-specific exceptions. Never log raw bytes.
        source.update(status='unreadable', reason='需宿主复核格式或内容 (' + type(error).__name__ + ')')
    return source
