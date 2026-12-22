"""Ramus 2.x ZIP of database tables. Preserve untouched members verbatim."""
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from . import session

LIVE = 2147483647
CROSS = 'crosspoint_sequence'
ORD = 'ordinates__sequence'
SEQUENCES = 'data/sequences.xml'
METADATA = 'data/application_metadata.xml'
PROPERTIES = b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(rows, key):
    result = {}
    for row in rows:
        index = key(row)
        require(index not in result, f'Повтор ключа {index}: {row}')
        result[index] = row
    return result


def properties(content):
    root = ET.fromstring(content)
    require(root.tag == 'properties' and b'http://java.sun.com/dtd/properties.dtd' in content,
            'Ожидался файл Java Properties XML с DOCTYPE')
    return unique(root.findall('entry'), lambda entry: entry.attrib['key'])


def table_path(name):
    if name in ('elements', 'attributes', 'qualifiers', 'streams', 'branches', 'persistents',
                'persistent_fields', 'qualifiers_attributes'):
        return f'data/{name}.xml'
    plugin = 'Core' if name in ('texts', 'dates', 'longs', 'hierarchicals', 'other_elements') else 'IDEF0'
    return f'data/{plugin}/attribute_{name}.xml'


class Table:
    def __init__(self, path, raw):
        self.root = ET.fromstring(raw)
        self.data = self.root.find('data')
        require(self.data is not None and self.root.get('generate-from-table') == Path(path).stem,
                f'Неверная таблица {path}')
        fields = unique(self.root.findall('fields/field'), lambda f: f.attrib['id'])
        self.ids = {f.attrib['name']: i for i, f in fields.items()}
        require(len(self.ids) == len(fields), f'Повтор поля в {path}')
        self.rows = []
        self.dirty = False
        for record in self.data:
            row = {}
            for cell in record:
                field = fields[cell.attrib['id']]
                name, kind = field.attrib['name'], field.attrib['type']
                require(name not in row, f'Повтор {name} в {path}')
                value = cell.text or ''
                if kind in ('BIGINT', 'INTEGER'):
                    value = int(value)
                elif kind == 'DOUBLE':
                    require(math.isfinite(float(value)), f'{path}: {name}={value}')
                elif kind == 'VARBINARY':
                    require(re.fullmatch(r'(?:[0-9A-F]{2})*', value), f'{path}: {name} не hex')
                row[name] = value
            require(row.get('VALUE_BRANCH_ID', 0) == 0, 'Несколько веток модели не поддерживаются')
            self.rows.append(row)

    def encode(self):
        self.data.clear()
        for row in self.rows:
            record = ET.SubElement(self.data, 'row')
            for key, value in row.items():
                ET.SubElement(record, 'f', id=self.ids[key]).text = str(value)
        # A literal CR in XML text is normalized to LF on the next parse.
        return ET.tostring(self.root, encoding='utf-8', xml_declaration=True).replace(b'\r', b'&#13;')


class Archive:
    def __init__(self, files):
        self.files = files
        self.tables = {}
        meta = properties(files[METADATA])
        self.version = meta['ApplicationVersion'].text
        require(meta['ApplicationName'].text == 'Ramus' and self.version.startswith('2.0'),
                f'Ожидался Ramus 2.0.x, получено {self.version}')
        self.sequence = {k: int(v.text) for k, v in properties(files[SEQUENCES]).items()}
        self.initial_sequence = self.sequence.copy()
        for key in (ORD, CROSS):
            require(self.sequence[key] > 0, f'Неверный счётчик {key}')
        for name in ('attributes', 'qualifiers', 'persistents', 'persistent_fields', 'qualifiers_attributes'):
            require(self[name], f'Пустая системная таблица {name}')
        require(not self['branches'], 'Модель с ветками не поддерживается')
        for row in self['persistents']:
            if row['PERSISTENT_EXISTS'] == 'TRUE':
                name = row['TABLE_NAME'].removeprefix('ramus_')
                path = f"data/{row['PLUGIN_NAME']}/{name}.xml"
                require(path in files, f'Нет таблицы {path}')
        for row in self['streams']:
            if row['REMOVED_BRANCH_ID'] == LIVE:
                path = row['STREAM_ID'].lstrip('/')
                require(path in files, f'Нет вложения {path}')

    @classmethod
    def read(cls, path):
        with ZipFile(path) as archive:
            entries = unique(archive.infolist(), lambda entry: entry.filename)
            require(sum(e.file_size for e in entries.values()) <= 128 * 1024**2, 'Архив больше 128 МиБ после распаковки')
            return cls({name: archive.read(entry) for name, entry in entries.items()})

    def __getitem__(self, name):
        if name not in self.tables:
            path = table_path(name)
            self.tables[name] = Table(path, self.files[path])
        return self.tables[name].rows

    def change(self, name):
        rows = self[name]
        self.tables[name].dirty = True
        return rows

    def attr(self, table, element, attribute, **values):
        self.change(table).append(dict(ELEMENT_ID=element, ATTRIBUTE_ID=attribute, VALUE_BRANCH_ID=0, **values))

    def next_id(self, sequence):
        value = self.sequence[sequence]
        self.sequence[sequence] += 1
        return value

    def open_context(self, title, previous_title=None):
        preserve = previous_title is not None and not session.missing(self.files)
        if preserve and previous_title == title:
            return
        attrs = {a['ATTRIBUTE_ID']: a for a in self['attributes'] if a['REMOVED_BRANCH_ID'] == LIVE}
        links = [r for r in self['qualifiers_attributes'] if r['QUALIFIER_ID'] == 14]
        # On rename, update only our default session without deserializing user data.
        if preserve and self.files[session.PATH] != session.encode(attrs, links, previous_title):
            return
        self.files[session.PATH] = session.encode(attrs, links, title)
        path = '/' + session.PATH
        if not any(r['STREAM_ID'] == path and r['REMOVED_BRANCH_ID'] == LIVE for r in self['streams']):
            self.change('streams').append(dict(STREAM_ID=path, CREATED_BRANCH_ID=0, REMOVED_BRANCH_ID=LIVE))

    def save(self, path):
        # Validate what the reader will see, including XML escaping, before opening the destination.
        for name, table in self.tables.items():
            if table.dirty:
                self.files[table_path(name)] = table.encode()
        if self.sequence != self.initial_sequence:
            root = ET.fromstring(self.files[SEQUENCES])
            for entry in root.findall('entry'):
                entry.text = str(self.sequence[entry.attrib['key']])
            self.files[SEQUENCES] = PROPERTIES + ET.tostring(root, encoding='utf-8')
        model = Model(Archive(self.files))
        with ZipFile(path, 'x', compression=ZIP_DEFLATED) as out:
            for name, data in self.files.items():
                out.writestr(name, data)
        return model


def indexed(rows):
    return unique(rows, lambda r: r['ELEMENT_ID'])


class Model:
    """Live single-model graph. Deleted elements may still have attribute rows."""
    def __init__(self, db):
        self.db = db
        qualifiers = unique(db['qualifiers'], lambda r: r['QUALIFIER_ID'])
        attrs = unique(db['attributes'], lambda r: r['ATTRIBUTE_ID'])
        for q, name in [(7, 'F_SECTORS'), (8, 'F_STREAMS'), (9, 'F_BASE_FUNCTIONS'), (10, 'F_MODEL_TREE')]:
            require(qualifiers[q]['QUALIFIER_NAME'] == name, f'Неизвестный квалификатор {q}')
        links = {(r['QUALIFIER_ID'], r['ATTRIBUTE_ID'], r['ATTRIBUTE_SYSTEM']) for r in db['qualifiers_attributes']}
        for a, plugin, kind, system in [(23, 'IDEF0', 'VisualData', 'TRUE'), (55, 'Core', 'Text', 'FALSE')]:
            attr = attrs[a]
            require((14, a, system) in links and attr['REMOVED_BRANCH_ID'] == LIVE
                    and attr['ATTRIBUTE_TYPE_PLUGIN_NAME'] == plugin and attr['ATTRIBUTE_TYPE_NAME'] == kind,
                    f'Нет обязательной связи модели с атрибутом {a} ({plugin}.{kind})')
        for a, name in [(23, 'F_VISUAL_DATA'), (27, 'F_BOUNDS'), (38, 'F_FUNCTION_SECTOR'),
                        (39, 'F_SECTOR_STREAM'), (40, 'F_SECTOR_POINTS'), (41, 'F_SECTOR_PROPERTIES'),
                        (42, 'F_STREAM_NAME'), (43, 'F_SECTOR_ATTRIBUTE'), (44, 'F_SECTOR_BORDER_START'),
                        (45, 'F_SECTOR_BORDER_END'), (48, 'F_PROJECT_PREFERENCES')]:
            require(attrs[a]['ATTRIBUTE_NAME'] == name and attrs[a]['ATTRIBUTE_SYSTEM'] == 'TRUE'
                    and attrs[a]['REMOVED_BRANCH_ID'] == LIVE, f'Нет системного атрибута {a} ({name})')
        self.live = {e: r['QUALIFIER_ID'] for e, r in indexed(db['elements']).items()
                     if r['REMOVED_BRANCH_ID'] == LIVE}
        prefs = [r for r in db['model_preferences'] if r['ELEMENT_ID'] in self.live]
        require(len(prefs) == 1, 'Нужна ровно одна модель IDEF0')
        self.prefs = prefs[0]
        self.root = self.prefs['ELEMENT_ID']
        self.qualifier = qualifiers[self.values('longs', 47)[self.root]['VALUE']]
        require(self.live[self.root] == 9 and self.qualifier['QUALIFIER_ID'] == 14 and
                self.qualifier['REMOVED_BRANCH_ID'] == LIVE and self.qualifier['ATTRIBUTE_FOR_NAME'] == 55,
                'Нестандартная схема модели или удалённый квалификатор')
        self.tree = self.values('hierarchicals', 1)
        self.rects = self.values('rectangles', 27)
        self.texts = unique(db['texts'], lambda r: (r['ELEMENT_ID'], r['ATTRIBUTE_ID']))
        self.blocks = {e for e, q in self.live.items() if q == 14}
        self.streams = {e for e, q in self.live.items() if q == 8}
        self.order = self.hierarchy()
        visuals = self.values('visual_datas', 23)
        for owner in {self.tree[e]['PARENT_ELEMENT_ID'] for e in self.blocks}:
            # Ramus renders an empty byte array, but skips a sheet with SQL NULL.
            require('DATA' in visuals.get(owner, {}), f'Нет VisualData листа {owner}')
        for e, row in self.values('decomposition_types', 32).items():
            require(row['TYPE'] in (-1, 0), f'Блок {e}: не поддерживается тип декомпозиции {row["TYPE"]}')
        self.sectors = self.values('sectors', 43)
        self.labels = self.values('sector_properties', 41)
        self.owners = {e: r['OTHER_ELEMENT'] for e, r in self.values('other_elements', 38).items()}
        self.flows = {e: r['OTHER_ELEMENT'] for e, r in self.values('other_elements', 39).items()}
        self.ends = [self.values('sector_borders', a) for a in (44, 45)]
        self.points = {}
        for row in db['sector_points']:
            if row['ELEMENT_ID'] in self.live:
                self.points.setdefault(row['ELEMENT_ID'], []).append(row)
        self.warnings = []
        if session.missing(db.files):
            self.warnings.append('Нет открытых вкладок: Ramus покажет пустое окно. Выполните edit с {}.')
        self.check_sectors()

    def values(self, name, attribute):
        return indexed(r for r in self.db[name] if r['ELEMENT_ID'] in self.live and r['ATTRIBUTE_ID'] == attribute)

    def name(self, e):
        return self.texts.get((e, 55 if e in self.blocks else 42), {}).get('VALUE', '')

    def can_label(self, e):
        # Even an unnamed stream may derive its title from linked classifiers.
        return e in self.flows or bool(self.sectors[e].get('ALTERNATIVE_TEXT'))

    def label_visible(self, e):
        return self.labels[e]['SHOW_TEXT'] and self.sectors[e]['SHOW_TEXT'] and self.can_label(e)

    def label_attached(self, e):
        label = self.labels[e]
        return label['SHOW_TILDA'] == 1 and 0 <= float(label.get('TILDA_POS', -1)) <= 1

    def hierarchy(self):
        following = {}
        for e in self.blocks:
            row, rect = self.tree[e], self.rects[e]
            key = row['PARENT_ELEMENT_ID'], row['PREVIOUS_ELEMENT_ID']
            require(key not in following, f'Два блока после {key}')
            following[key] = e
            require(float(rect['WIDTH']) > 0 and float(rect['HEIGHT']) > 0, f'Размер блока {e}')
        result = {}

        def visit(parent, prefix):
            prev, i = -1, 0
            while (parent, prev) in following:
                e = following[parent, prev]
                require(e not in result, f'Цикл у блока {e}')
                i += 1
                require(parent != self.root or i == 1, 'На A-0 нужен один блок')
                result[e] = 'A0' if parent == self.root else prefix + str(i)
                visit(e, 'A' if parent == self.root else result[e])
                prev = e

        visit(self.root, '')
        require(result and len(result) == len(self.blocks), f'Нарушена иерархия блоков: {self.blocks - result.keys()}')
        return result

    def check_sectors(self):
        coords = {}
        for e in self.owners:
            require(self.live[e] == 7, f'Неверный тип сектора {e}')
        parents = {self.tree[e]['PARENT_ELEMENT_ID'] for e in self.blocks}
        connections = set()
        for e, q in self.live.items():
            if q != 7:
                continue
            owner = self.owners.get(e)
            require(owner == self.root or owner in self.blocks, f'Сектор {e}: неверная диаграмма {owner}')
            require(e in self.sectors and e in self.labels, f'Сектор {e}: нет свойств')
            require(e not in self.flows or self.flows[e] in self.streams, f'Сектор {e}: неверный поток')
            if self.label_visible(e) and not self.label_attached(e):
                self.warnings.append(f'Сектор {e}: подпись без привязки к стрелке')
            ends = [group[e] for group in self.ends if e in group]
            require(len(ends) == 2 or (len(ends) == 1 and owner != self.root and ends[0]['BORDER_TYPE'] >= 0),
                    f'Сектор {e}: нет границы')
            if len(ends) == 1 and owner in parents:
                self.warnings.append(f'Сектор {e}: свободный конец на декомпозиции {owner}')
            require(len(ends) == 1 or ends[0]['CROSSPOINT'] != ends[1]['CROSSPOINT'],
                    f'Сектор {e}: совпадают CROSSPOINT обоих концов')
            for end in ends:
                f = end['FUNCTION']
                require(f == -1 or (f in self.blocks and self.tree[f]['PARENT_ELEMENT_ID'] == owner),
                        f'Сектор {e}: блок {f} не на диаграмме {owner}')
                require(end['BORDER_TYPE'] in range(-1, 4) and end['FUNCTION_TYPE'] in range(-1, 4)
                        and (end['FUNCTION_TYPE'] == -1) == (f == -1)
                        and (f == -1 or end['BORDER_TYPE'] == -1), f'Сектор {e}: сторона блока')
                start = end['ATTRIBUTE_ID'] == 44
                if f != -1:
                    require((end['FUNCTION_TYPE'] == 0) == start, f'Сектор {e}: неверное направление у блока {f}')
                    connections.add((f, end['FUNCTION_TYPE']))
                elif end['BORDER_TYPE'] != -1:
                    require((end['BORDER_TYPE'] == 0) != start, f'Сектор {e}: неверное направление на границе')
                require(0 < end['CROSSPOINT'] < self.db.sequence[CROSS], f'Сектор {e}: CROSSPOINT или счётчик')
            points = self.points.get(e, [])
            points.sort(key=lambda r: r['POSITION'])
            require(len(points) >= 2, f'Сектор {e}: недостаточно точек')
            require(len({(p['X_ORDINATE_ID'], p['Y_ORDINATE_ID']) for p in points}) == len(points),
                    f'Сектор {e}: повтор первичного ключа точки')
            for i, point in enumerate(points):
                require(point['POSITION'] == i and point['ATTRIBUTE_ID'] == 40, f'Сектор {e}: порядок точек')
                for axis in 'XY':
                    oid = point[axis + '_ORDINATE_ID']
                    value = axis, float(point[axis + '_POSITION'])
                    require(0 < oid < self.db.sequence[ORD] and coords.setdefault(oid, value) == value,
                            f'Сектор {e}: ордината {oid} или счётчик')
            if any(a['X_ORDINATE_ID'] != b['X_ORDINATE_ID'] and a['Y_ORDINATE_ID'] != b['Y_ORDINATE_ID']
                   for a, b in zip(points, points[1:])):
                self.warnings.append(f'Сектор {e}: соседние точки без общей ординаты')
        for e, code in self.order.items():
            for side, name in [(3, 'управления'), (0, 'выхода')]:
                if (e, side) not in connections:
                    self.warnings.append(f'{code} (блок {e}): нет {name}')
