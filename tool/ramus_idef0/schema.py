"""Build Ramus 2.0 RSF system tables, without a template or any model elements."""

import re
import time
import xml.etree.ElementTree as ET
from typing import NamedTuple


# FileIEngineImpl checks these critical plugins before loading the tables.
_PLUGINS = (
    'Attribute.Core.Hierarchical', 'Core', 'Attribute.Core.Icon', 'Attribute.Eval.Function',
    'Attribute.Core.Text', 'Attribute.Core.Double', 'Attribute.Core.Long', 'Attribute.Core.Date',
    'Attribute.Core.OtherElement', 'Attribute.Core.ElementList', 'Autochange', 'Eval',
    'Attribute.IDEF0.FRectangle', 'Attribute.IDEF0.Status', 'Attribute.IDEF0.Font',
    'Attribute.IDEF0.OunerId', 'Attribute.IDEF0.Type', 'Attribute.IDEF0.VisualData',
    'Attribute.IDEF0.Color', 'Attribute.IDEF0.AnyToAny', 'Attribute.IDEF0.Sector',
    'Attribute.IDEF0.SectorBorder', 'Attribute.IDEF0.ProjectPreferences',
    'Attribute.IDEF0.DecompositionType', 'Attribute.IDEF0.SectorPoint',
    'Attribute.IDEF0.SectorProperties', 'IDEF0', 'Chart',
)

# SQL columns in RSF field order. Unannotated columns are BIGINT.
_METADATA = 'ELEMENT_ID ATTRIBUTE_ID BRANCH_ID'
_TABLES = {
    'application_preferencies': 'OPTION_KEY:CHAR OPTION_VALUE:CHAR',
    'attributes': 'ATTRIBUTE_ID ATTRIBUTE_NAME:CLOB ATTRIBUTE_TYPE_PLUGIN_NAME:CHAR '
                  'ATTRIBUTE_TYPE_NAME:CHAR ATTRIBUTE_TYPE_COMPARABLE:BOOLEAN '
                  'ATTRIBUTE_SYSTEM:BOOLEAN CREATED_BRANCH_ID REMOVED_BRANCH_ID',
    'elements': 'ELEMENT_ID ELEMENT_NAME:CLOB QUALIFIER_ID CREATED_BRANCH_ID REMOVED_BRANCH_ID',
    'qualifiers': 'QUALIFIER_ID QUALIFIER_NAME:CLOB QUALIFIER_SYSTEM:BOOLEAN ATTRIBUTE_FOR_NAME '
                  'CREATED_BRANCH_ID REMOVED_BRANCH_ID',
    'persistents': 'PERSISTENT_ID TABLE_NAME:CHAR TABLE_TYPE:INTEGER CLASS_NAME:CHAR '
                   'PLUGIN_NAME:CHAR TYPE_NAME:CHAR PERSISTENT_EXISTS:BOOLEAN',
    'persistent_fields': 'PERSISTENT_FIELD_ID PERSISTENT_ID FIELD_NAME:CHAR FIELD_DATABASE_NAME:CHAR '
                         'FIELD_ID:INTEGER FIELD_EXISTS:BOOLEAN FIELD_TYPE:INTEGER '
                         'FIELD_AUTOSET:BOOLEAN FIELD_PRIMARY:BOOLEAN',
    'qualifiers_attributes': 'QUALIFIER_ID ATTRIBUTE_ID ATTRIBUTE_SYSTEM:BOOLEAN '
                             'ATTRIBUTE_POSITION CREATED_BRANCH_ID',
    'streams': 'STREAM_ID:CLOB CREATED_BRANCH_ID REMOVED_BRANCH_ID',
    'formulas': 'ELEMENT_ID ATTRIBUTE_ID AUTORECALCULATE:BOOLEAN FORMULA:CLOB',
    'formula_dependences': 'SOURCE_ELEMENT_ID SOURCE_ATTRIBUTE_ID ELEMENT_ID ATTRIBUTE_ID',
    'branches': 'BRANCH_ID CREATION_USER:CLOB REASON:CLOB BRANCH_TYPE:INTEGER '
                'MODULE_NAME:CLOB CREATION_TIME:TIMESTAMP',
    'attributes_history': 'ATTRIBUTE_ID ATTRIBUTE_NAME:CLOB CREATED_BRANCH_ID REMOVED_BRANCH_ID',
    'qualifiers_history': 'QUALIFIER_ID QUALIFIER_NAME:CLOB ATTRIBUTE_FOR_NAME CREATED_BRANCH_ID',
    'formulas_data_metadata': _METADATA,
    'formula_dependences_data_metadata': _METADATA,
    'attributes_data_metadata': _METADATA,
}

# ID = position starting at 1. Comparability belongs to the attribute, not its type.
_ATTRIBUTES = (
    ('HierarchicalAttribute', 'Core.Hierarchical', True),
    ('HistoryElementAttribute', 'Core.Long', True),
    ('HistoryAttributeAttribute', 'Core.Long', True),
    ('HistoryTimeAttribute', 'Core.Date', True),
    ('QualifierAttributes', 'Core.ElementList', False),
    ('QualifierId', 'Core.Long', True),
    ('AttributeId', 'Core.Long', True),
    ('AttributeName', 'Core.Text', True),
    ('AttributeTypeName', 'Core.Text', True),
    ('IconsAttribute', 'Core.Icon', False),
    ('IconsQualifierOpenFolders', 'Core.Text', True),
    ('IconsQualifierClosedFolders', 'Core.Text', True),
    ('IconsQualifierLeafs', 'Core.Text', True),
    ('TableElementIdAttribute', 'Core.Long', True),
    ('FunctionAttribute', 'Eval.Function', False),
    ('ATTRIBUTE_EVAL_FUNCTION_DEPENDENCE', 'Core.Long', True),
    ('ATTRIBUTE_EVAL_DEPENDENCE_QUALIFIER', 'Core.Long', True),
    ('ATTRIBUTE_EVAL_DEPENDENCE_ATTRIBUTE', 'Core.Long', True),
    ('ATTRIBUTE_EVAL_FUNCTION_DEPENDENCE_SOURCE_ATTRIBUTE', 'Core.Long', True),
    ('F_REPORT_NAME', 'Core.Text', True),
    ('F_REPORT_QUALIFIER', 'Core.Long', True),
    ('F_REPORT_TYPE', 'Core.Text', True),
    ('F_VISUAL_DATA', 'IDEF0.VisualData', False),
    ('F_PAGE_SIZE', 'Core.Text', True),
    ('F_BACKGROUND', 'IDEF0.Color', False),
    ('F_FOREGROUND', 'IDEF0.Color', False),
    ('F_BOUNDS', 'IDEF0.FRectangle', False),
    ('F_FONT', 'IDEF0.Font', False),
    ('F_STATUS', 'IDEF0.Status', False),
    ('F_TYPE', 'IDEF0.Type', False),
    ('F_OUNER_ID', 'IDEF0.OunerId', False),
    ('F_DECOMPOSITION_TYPE', 'IDEF0.DecompositionType', False),
    ('F_AUTHOR', 'Core.Text', True),
    ('F_CREATE_DATE', 'Core.Date', False),
    ('F_REV_DATE', 'Core.Date', False),
    ('F_SYSTEM_REV_DATE', 'Core.Date', False),
    ('F_LINK', 'Core.Long', False),
    ('F_FUNCTION_SECTOR', 'Core.OtherElement', False),
    ('F_SECTOR_STREAM', 'Core.OtherElement', False),
    ('F_SECTOR_POINTS', 'IDEF0.SectorPoint', False),
    ('F_SECTOR_PROPERTIES', 'IDEF0.SectorProperties', False),
    ('F_STREAM_NAME', 'Core.Text', True),
    ('F_SECTOR_ATTRIBUTE', 'IDEF0.Sector', False),
    ('F_SECTOR_BORDER_START', 'IDEF0.SectorBorder', False),
    ('F_SECTOR_BORDER_END', 'IDEF0.SectorBorder', False),
    ('F_STREAM_ADDED', 'IDEF0.AnyToAny', False),
    ('F_BASE_FUNCTION_QUALIFIER_ID', 'Core.Long', True),
    ('F_PROJECT_PREFERENCES', 'IDEF0.ProjectPreferences', False),
    ('ATTRIBUTE_CHART_SET_X', 'Core.Double', True),
    ('ATTRIBUTE_CHART_SET_Y', 'Core.Double', True),
    ('ATTRIBUTE_CHART_SET_WIDTH', 'Core.Double', True),
    ('ATTRIBUTE_CHART_SET_HEIGHT', 'Core.Double', True),
    ('ATTRIBUTE_CHART', 'Core.Long', True),
    ('ATTRIBUTE_CHART_SET', 'Core.Long', True),
    ('Название', 'Core.Text', True),
)

# Name, naming attribute, system and ordinary attributes (positions restart for each).
_FUNCTION = tuple(range(23, 38))
_QUALIFIERS = (
    ('HistoryQualifier', -1, (2, 3, 4), ()),
    ('QualifiersQualifier', 8, (5, 6, 8, 1, 15), ()),
    ('AttributesQualifier', 8, (5, 1, 7, 8, 9), ()),
    ('IconsQualifier', -1, (10, 11, 12, 13), ()),
    ('QUALIFIER_EVAL_FUNCTION_DEPENDENCES', -1, (), (16, 17, 18, 19)),
    ('F_REPORTS_QUALIFIER', 20, (21, 1, 22), (20,)),
    ('F_SECTORS', -1, (39, 43, 44, 45, 38, 1, 40, 41), ()),
    ('F_STREAMS', 42, (46, 1, 42), ()),
    ('F_BASE_FUNCTIONS', -1, (47, 1, 48, *_FUNCTION), ()),
    ('F_MODEL_TREE', 8, (1, 6), (8,)),
    ('QUALIFIER_CHARTS', 8, (1,), (8,)),
    ('QUALIFIER_CHART_SETS', 8, (1,), (8,)),
    ('QUALIFIER_CHART_LINKS', -1, (49, 50, 51, 52, 54, 53), ()),
)

# PersistentField annotation numbers and the corresponding exported JDBC types.
ELEMENT, ATTRIBUTE, TEXT, LONG, DATE, DOUBLE, ID, QUALIFIER, BINARY, INTEGER, BRANCH = range(11)
_SQL_TYPES = ('BIGINT', 'BIGINT', 'CLOB', 'BIGINT', 'TIMESTAMP', 'DOUBLE',
              'BIGINT', 'BIGINT', 'VARBINARY', 'INTEGER', 'BIGINT')
_PACKAGES = {'Core': 'core.attribute.simple', 'Eval': 'eval', 'IDEF0': 'idef0.attribute',
             'Chart': 'chart.core'}


class _Field(NamedTuple):
    name: str
    kind: int
    primary: bool = False
    autoset: bool = False


class _Persistent(NamedTuple):
    type_name: str
    table: str
    fields: tuple[_Field, ...]
    relation: int = 0  # TableType: one-to-one, one-to-many, many-to-many
    java_class: str = ''


_ATTR = _Field('attributeId', ATTRIBUTE, True, True)
_PROPERTY = _Field('attribute', ATTRIBUTE, True, True)
_VALUE = (_ATTR, _Field('elementId', ELEMENT, True, True))
_BRANCH = _Field('valueBranchId', BRANCH, True, True)

# Java annotation ID order, not XML column order. Spellings match Ramus, including typos.
_PERSISTENTS = (
    _Persistent('Core.Hierarchical', 'hierarchicals', (*_VALUE, _Field('previousElementId', LONG),
                _Field('parentElementId', LONG), _Field('iconId', LONG)), 1),
    _Persistent('Core.Icon', 'icons', (*_VALUE, _Field('icon', BINARY), _Field('name', TEXT))),
    _Persistent('Eval.Function', 'functions', (*_VALUE, _Field('function', TEXT),
                _Field('qualifierAttributeId', LONG, True), _Field('autochange', INTEGER),
                _Field('qualifierTableAttributeId', LONG, True))),
    _Persistent('Core.Text', 'texts', (*_VALUE, _Field('value', TEXT))),
    _Persistent('Core.Double', 'doubles', (*_VALUE, _Field('value', DOUBLE))),
    _Persistent('Core.Long', 'longs', (*_VALUE, _Field('value', LONG))),
    _Persistent('Core.Date', 'dates', (*_VALUE, _Field('value', DATE))),
    _Persistent('Core.Boolean', 'booleans', (*_VALUE, _Field('value', INTEGER))),
    _Persistent('Core.OtherElement', 'other_elements', (*_VALUE, _Field('otherElement', LONG, True)), 1),
    _Persistent('Core.OtherElement', 'other_element_properties', (_PROPERTY, _Field('qualifier', LONG),
                _Field('qualifierAttribute', LONG)), 1, 'OtherElementPropertyPersistent'),
    _Persistent('Core.ElementList', 'element_lists', (_ATTR, _Field('element1Id', ELEMENT, True),
                _Field('element2Id', ELEMENT, True), _Field('connectionType', TEXT)), 2),
    _Persistent('Core.ElementList', 'element_list_properties', (_ATTR, _Field('qualifier1', QUALIFIER),
                _Field('qualifier2', QUALIFIER), _Field('connectionTypes', TEXT)), 1, 'ElementListPropertyPersistent'),
    _Persistent('Core.Variant', 'variants', (*_VALUE, _Field('variantId', LONG))),
    _Persistent('Core.Variant', 'variant_properties', (_PROPERTY, _Field('variantId', LONG, True),
                _Field('value', TEXT), _Field('position', INTEGER)), 1, 'VariantPropertyPersistent'),
    _Persistent('Core.File', 'attached_files', (*_VALUE, _Field('path', TEXT), _Field('name', TEXT),
                _Field('lastModifiedTime', DATE), _Field('uploadTime', DATE))),
    _Persistent('Core.Table', 'table_column_groups', (_PROPERTY, _Field('otherAttribute', ATTRIBUTE, True),
                _Field('name', TEXT), _Field('subName', TEXT)), 1, 'TableGroupablePropertyPersistent'),
    _Persistent('Core.Currency', 'currencies', (*_VALUE, _Field('value', DOUBLE))),
    _Persistent('Core.Currency', 'currency_properties', (_PROPERTY, _Field('code', TEXT)),
                java_class='CurrencyPropertyPersistent'),
    _Persistent('Core.Price', 'prices', (*_VALUE, _Field('value', DOUBLE), _Field('startDate', DATE),
                _Field('position', INTEGER, True)), 1),
    _Persistent('IDEF0.FRectangle', 'rectangles', (*_VALUE, _Field('x', DOUBLE), _Field('y', DOUBLE),
                _Field('width', DOUBLE), _Field('height', DOUBLE))),
    _Persistent('IDEF0.Status', 'statuses', (*_VALUE, _Field('type', INTEGER), _Field('otherName', TEXT))),
    _Persistent('IDEF0.Font', 'fonts', (*_VALUE, _Field('name', TEXT), _Field('style', INTEGER),
                _Field('size', INTEGER))),
    _Persistent('IDEF0.OunerId', 'function_ouners', (*_VALUE, _Field('ounerId', LONG)),
                java_class='FunctionOunerPersistent'),
    _Persistent('IDEF0.Type', 'function_types', (*_VALUE, _Field('type', INTEGER)),
                java_class='FunctionTypePersistent'),
    _Persistent('IDEF0.VisualData', 'visual_datas', (*_VALUE, _Field('data', BINARY)),
                java_class='VisualDataPersisitent'),
    _Persistent('IDEF0.Color', 'colors', (*_VALUE, _Field('color', INTEGER))),
    _Persistent('IDEF0.AnyToAny', 'any_to_any_elements', (*_VALUE, _Field('otherElement', LONG, True),
                _Field('elementStatus', TEXT))),
    _Persistent('IDEF0.Sector', 'sectors', (*_VALUE, _Field('createState', INTEGER), _Field('createPos', DOUBLE),
                _Field('visualAttributes', BINARY), _Field('showText', INTEGER),
                _Field('alternativeText', TEXT), _Field('textAligment', INTEGER))),
    _Persistent('IDEF0.SectorBorder', 'sector_borders', (*_VALUE, _Field('functionType', INTEGER),
                _Field('borderType', INTEGER), _Field('function', LONG), _Field('crosspoint', LONG),
                _Field('tunnelSoft', INTEGER))),
    _Persistent('IDEF0.ProjectPreferences', 'model_preferences', (*_VALUE, _Field('projectName', TEXT),
                _Field('projectAutor', TEXT), _Field('definition', TEXT), _Field('createDate', DATE),
                _Field('changeDate', DATE), _Field('usedAt', TEXT), _Field('modelLetter', TEXT),
                _Field('diagramSize', TEXT), _Field('termAttribute', LONG)), java_class='IDEF0ModelPreferencesPersistent'),
    _Persistent('IDEF0.ProjectPreferences', 'readers', (*_VALUE, _Field('date', DATE, True),
                _Field('reader', TEXT, True)), java_class='ReaderPersistent'),
    _Persistent('IDEF0.DecompositionType', 'decomposition_types', (*_VALUE, _Field('type', INTEGER))),
    _Persistent('IDEF0.SectorPoint', 'sector_points', (*_VALUE, _Field('xOrdinateId', LONG, True),
                _Field('yOrdinateId', LONG, True), _Field('xPosition', DOUBLE), _Field('yPosition', DOUBLE),
                _Field('pointType', INTEGER), _Field('position', INTEGER))),
    _Persistent('IDEF0.SectorProperties', 'sector_properties', (*_VALUE, _Field('showTilda', INTEGER),
                _Field('transparent', INTEGER), _Field('tildaPos', DOUBLE), _Field('textX', DOUBLE),
                _Field('textY', DOUBLE), _Field('textWidth', DOUBLE), _Field('textHieght', DOUBLE),
                _Field('showText', INTEGER))),
    _Persistent('IDEF0.DFDSName', 'dfds_names', (*_VALUE, _Field('shortName', TEXT),
                _Field('longName', TEXT)), java_class='DFDSName'),
    _Persistent('Chart.Link', 'chart_links', (*_VALUE, _Field('otherElementId', LONG)),
                java_class='ChartLinkPersistent'),
    _Persistent('Chart.TableChart', 'table_charts', (_ATTR, _Field('otherElementId', LONG))),
)


def _properties(comment, entries):
    root = ET.Element('properties')
    ET.SubElement(root, 'comment').text = comment
    for key, value in entries.items():
        ET.SubElement(root, 'entry', key=key).text = str(value)
    # java.util.Properties.loadFromXML requires the properties DTD.
    return (b'<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
            b'<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
            + ET.tostring(root, encoding='utf-8'))


def _table(name, columns, rows, timestamp):
    root = ET.Element('table', {'generate-from-table': name, 'generate-time': timestamp, 'prefix': 'ramus_'})
    fields = ET.SubElement(root, 'fields')
    for i, column in enumerate(columns):
        label, _, kind = column.partition(':')
        ET.SubElement(fields, 'field', id=str(i), name=label, type=kind or 'BIGINT')
    data = ET.SubElement(root, 'data')
    for values in rows:
        row = ET.SubElement(data, 'row')
        for i, value in enumerate(values):
            if value is not None:  # Missing f means SQL NULL; <f/> means the empty string.
                text = str(value).upper() if isinstance(value, bool) else str(value)
                ET.SubElement(row, 'f', id=str(i)).text = text
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def fresh(title: str) -> dict[str, bytes]:
    """Return RSF members. The caller supplies elements, their values and next sequence IDs."""
    now = time.time()
    stamp = time.strftime('%a %b %d %H:%M:%S UTC %Y', time.gmtime(now))
    metadata = {
        'ApplicationName': 'Ramus', 'ApplicationVersion': '2.0', 'FileOpenMinimumVersion': '2.0',
        'CurrentTimeMillis': int(now * 1000), 'CurrentDateTime': stamp, 'PluginCount': len(_PLUGINS),
        **{f'Plugin_{i}': name for i, name in enumerate(_PLUGINS)},
    }
    files = {
        'data/application_metadata.xml': _properties('Ramus file metadata', metadata),
        'data/sequences.xml': _properties('Sequence list file', {'ordinates__sequence': 1, 'crosspoint_sequence': 1}),
        'properties/idef0.xml': _properties('', {'OUNERS_IDS': ''}),
    }
    live = (0, 2147483647)  # Created on branch 0, not removed.
    rows = {name: [] for name in _TABLES}
    rows['streams'].append(('/properties/idef0.xml', *live))
    for aid, (name, kind, comparable) in enumerate(_ATTRIBUTES, 1):
        rows['attributes'].append((aid, name, *kind.split('.'), comparable, aid != 55, *live))
    qualifiers = (*_QUALIFIERS, (title, 55, (1, *_FUNCTION), (55,)))
    for qid, (name, naming, system, ordinary) in enumerate(qualifiers, 1):
        rows['qualifiers'].append((qid, name, qid != 14, naming, *live))
        for is_system, ids in ((True, system), (False, ordinary)):
            for position, aid in enumerate(ids):
                rows['qualifiers_attributes'].append((qid, aid, is_system, position, 0))

    defaults = {'other_element_properties': [(39, 7, 42, 0)],
                'element_list_properties': [(5, None, 2, 3, 0)]}
    registry = rows['persistent_fields']
    for pid, p in enumerate(_PERSISTENTS, 1):
        plugin, kind = p.type_name.split('.')
        table = 'attribute_' + p.table
        cls = p.java_class or kind + 'Persistent'
        path = f'com.ramussoft.{_PACKAGES[plugin]}.{cls}'
        rows['persistents'].append((pid, 'ramus_' + table, p.relation, path, plugin, kind, True))
        # PersistentWrapper sorts getter names; valueBranchId is added afterwards.
        fields = sorted(enumerate(p.fields, start=int(p.relation == 2)), key=lambda item: item[1].name)
        fields.append((-2, _BRANCH))
        columns = []
        for fid, field in fields:
            db_name = re.sub('[A-Z]', r'_\g<0>', field.name).lower()
            columns.append(f'{db_name.upper()}:{_SQL_TYPES[field.kind]}')
            registry.append((len(registry) + 1, pid, field.name, db_name, fid, True,
                             field.kind, field.autoset, field.primary))
        if p.relation == 2:
            columns.append('REMOVED_BRANCH_ID')
        files[f'data/{plugin}/{table}.xml'] = _table(table, columns, defaults.get(p.table, ()), stamp)

    for name, columns in _TABLES.items():
        files[f'data/{name}.xml'] = _table(name, columns.split(), rows[name], stamp)
    return files
