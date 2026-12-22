"""Ramus Runner restores tabs from a Java ObjectOutputStream, independently of the model tables."""
from struct import iter_unpack, pack

PATH = 'user/gui/session.binary'


def _utf(value):
    # Java's modified UTF-8 encodes UTF-16 surrogate pairs as two three-byte sequences.
    if not value.isascii() and any(ord(c) > 0xffff for c in value):
        value = ''.join(chr(unit) for unit, in iter_unpack('>H', value.encode('utf-16-be')))
    return value.encode('utf-8', 'surrogatepass').replace(b'\0', b'\xc0\x80')


def _string(value):
    data = _utf(value)
    return (b't' + pack('>H', len(data)) if len(data) <= 65535 else b'|' + pack('>Q', len(data))) + data


def _class(name, uid, *fields, parent=b'p', flags=2):
    # TC_CLASSDESC, serialVersionUID, SC_SERIALIZABLE, fields, TC_ENDBLOCKDATA, superclass.
    def utf(s):
        return pack('>H', len(s)) + s.encode('ascii')

    parts = [b'r', utf(name), pack('>qBH', uid, flags, len(fields))]
    for field in fields:
        kind, key = field.split()
        parts.extend((kind[0].encode('ascii'), utf(key)))
        if kind.startswith('L'):
            parts.append(_string(kind))
    return b''.join(parts) + b'x' + parent


# Ramus 2.0 and 2.0.2 use the same serialVersionUIDs and field layouts.
_LIST = _class('java.util.ArrayList', 8683452581122892189, 'I size', flags=3)
_ACTION = _class('com.ramussoft.gui.common.event.ActionEvent', 2789520189179043655,
                 'Ljava/lang/String; key', 'Ljava/lang/Object; value')
_OPEN = _class('com.ramussoft.idef0.OpenDiagram', 4086713121048690764,
               'J functionId', 'Lcom/ramussoft/common/Qualifier; qualifier')
_UNIQUE = _class('com.ramussoft.common.Unique', -276356678594726065, 'J id')
_QUALIFIER = _class('com.ramussoft.common.Qualifier', -5735939312490740901,
                    'J attributeForName', 'Z system', 'Ljava/util/List; attributes',
                    'Ljava/lang/String; name', 'Ljava/util/List; systemAttributes', parent=_UNIQUE)
_ATTRIBUTE = _class('com.ramussoft.common.Attribute', 4835718175328701631,
                    'Z system', 'Lcom/ramussoft/common/AttributeType; attributeType',
                    'Ljava/lang/String; name', parent=_UNIQUE)
_TYPE = _class('com.ramussoft.common.AttributeType', 2873611246615678282,
               'Z comparable', 'Z historySupport', 'Z light', 'Ljava/lang/String; pluginName',
               'Ljava/lang/String; typeName')


def _list(items):
    size = pack('>I', len(items))
    return b's' + _LIST + size + b'w\x04' + size + b''.join(items) + b'x'


_HEADER = b'\xac\xed\x00\x05'
_EMPTY = _HEADER + _list([])


def encode(attributes, links, title):
    groups = {False: [], True: []}
    for link in sorted(links, key=lambda r: r['ATTRIBUTE_POSITION']):
        aid = link['ATTRIBUTE_ID']
        attr = attributes[aid]
        system = link['ATTRIBUTE_SYSTEM'] == 'TRUE'
        plugin, kind = attr['ATTRIBUTE_TYPE_PLUGIN_NAME'], attr['ATTRIBUTE_TYPE_NAME']
        groups[system].append(b's' + _ATTRIBUTE + pack('>q?', aid, system) + b's' + _TYPE
                              + pack('>???', attr['ATTRIBUTE_TYPE_COMPARABLE'] == 'TRUE', True, True)
                              + _string(plugin) + _string(kind) + _string(attr['ATTRIBUTE_NAME']))
    qualifier = (b's' + _QUALIFIER + pack('>qq?', 14, 55, False)
                 + _list(groups[False]) + _string(title) + _list(groups[True]))
    action = b's' + _ACTION + _string('OpenIDEF0Diagram') + b's' + _OPEN
    # A single tab starts at the base function (-1); navigation stays inside it.
    return _HEADER + _list([action + pack('>q', -1) + qualifier])


def missing(files):
    return not files.get(PATH) or files[PATH] == _EMPTY
