"""Compile a tree of IDEF0 diagrams into Ramus elements, streams and sectors."""
from collections import Counter, defaultdict
from datetime import datetime
import math
import re
from typing import NamedTuple

from .rsf import Archive, CROSS, LIVE, ORD, require
from .schema import fresh

SIDES = 'OMIC'  # MovingPanel: right, bottom, left, top
EDGE = {'I': 7, 'C': 7, 'O': 793, 'M': 437}


def keys(obj, allowed):
    require(isinstance(obj, dict), f'Ожидался объект, получено {obj!r}')
    unknown = obj.keys() - set(allowed.split())
    require(not unknown, f'Неизвестные поля: {sorted(unknown)}')


def text(value):
    require(isinstance(value, str) and value.strip(), f'Пустое или неверное название: {value!r}')
    return value


def numbers(values, count):
    require(isinstance(values, (list, tuple)) and len(values) == count and
            all(type(n) in (float, int) and math.isfinite(n) for n in values), f'Ожидалось {count} чисел: {values!r}')
    return tuple(values)


def rectangle(values):
    x, y, w, h = numbers(values, 4)
    require(0 < w and 0 < h and 0 <= x <= 800 - w and 0 <= y <= 444 - h, f'Вне листа: {values}')
    return x, y, w, h


def layout(index, count):
    if count == 1:
        return 280, 172, 240, 100
    width = min(150, 620 // count - 26)
    fraction = index / (count - 1)
    return round(105 + fraction * (590 - width)), round(70 + fraction * 240), width, 64


class Port(NamedTuple):
    side: str
    cross: int
    stream: int
    name: str
    stub: int = 0


class End(NamedTuple):
    block: int
    side: str
    cross: int
    point: tuple


def edge_point(side, point, inset=0):
    edge = EDGE[side] + (inset if side in 'IC' else -inset)
    return (edge, point[1]) if side in 'IO' else (point[0], edge)


def loop_corner(x, top, lane=0):
    # Right of the output, over the block, then down into its control port.
    offset = 32 + 16 * lane
    right, above = x + offset, top - offset
    require(right < EDGE['O'] and above > EDGE['C'],
            'Для цикла оставьте место справа и сверху или задайте via')
    return right, above


def route(start, end, via, lane=0):
    x, y = start.point
    u, v = end.point
    if via is not None:
        bends = [numbers(p, 2) for p in via]
    elif start.block == end.block and start.block != -1 and end.side == 'C':
        right, above = loop_corner(x, v, lane)
        bends = [(right, y), (right, above), (u, above)]
    elif start.block == -1 or end.block == -1:
        bends = []
    elif end.side in 'CM':
        bends = [(u, y)]
    elif x >= u:
        # Return along a separate lane above the two blocks.
        lane = max(15, min(y, v) - 62)
        bends = [(x + 18, y), (x + 18, lane), (u - 18, lane), (u - 18, v)]
    elif y != v:
        mid = (x + u) / 2
        bends = [(mid, y), (mid, v)]
    else:
        bends = []
    points = [start.point, *bends, end.point]
    for (a, b), (c, d) in zip(points, points[1:]):
        require((a == c) != (b == d) and 0 <= c <= 800 and 0 <= d <= 444,
                f'Нужен ортогональный маршрут на листе: {points}')
    for e, (a, b) in [(start, points[1]), (end, points[-2])]:
        if not e.side:  # Junction, not a block port or page edge.
            continue
        dx, dy = a - e.point[0], b - e.point[1]
        outward = {'O': dx, 'I': -dx, 'C': -dy, 'M': dy}[e.side]
        require(outward < 0 if e.block == -1 else outward > 0,
                f'Маршрут входит не с той стороны {e.side}: {points}; задайте via')
    return points


def split_point(start, ends):
    """Leave a straight continuation and a perpendicular leg at the T."""
    x, y = start.point
    if start.side in 'CM':
        return edge_point(start.side, start.point, 40)
    if all(e.side == 'I' for e in ends):
        closest = min(ends, key=lambda e: abs(e.point[1] - y))
        left = min(e.point[0] for e in ends)
        return x + min(65, (left - x) / 2), closest.point[1]
    if all(e.side == ends[0].side for e in ends) and ends[0].side in 'CM':
        first_x = min(e.point[0] for e in ends)
        if first_x > x:
            return first_x, y
    gap = min((e.point[0] - x for e in ends if e.point[0] > x), default=120)
    return x + min(75, gap / 2), y


def variant_bends(start, junction, end):
    x, y = junction.point
    u, v = end.point
    if end.block == start.block and end.block != -1 and end.side == 'C':
        above = v - 32
        return [(x, above), (u, above)]
    if u == x or v == y:
        return []
    if end.side in 'IO':
        return [(x, v)]
    return [(u, y)]


def arrow_ports(arrow):
    if 'branches' in arrow:
        keys(arrow, 'from name branches at via label')
        branches = arrow['branches']
        require(isinstance(branches, list) and len(branches) == 2, 'Раздвоение требует два варианта')
        require(isinstance(arrow['from'], str), 'У раздвоения один источник')
        for branch in branches:
            keys(branch, 'to name via label')
            require(isinstance(branch['to'], str), 'У варианта один получатель')
        return arrow['from'], [b['to'] for b in branches]
    keys(arrow, 'from to name via label')
    return arrow['from'], arrow['to']


def label_box(points, name):
    (x, y), (u, v) = max(zip(points, points[1:]), key=lambda pair: math.dist(*pair))
    width = min(144, max(44, 6 * len(name) + 8))
    if y == v:
        width = min(width, max(44, abs(u - x) - 6))
    height = 13 * max(1, math.ceil(len(name) * 6 / width))
    if y == v:
        left, top = (x + u - width) / 2, y - height - 15
    else:
        left, top = x + 15, (y + v - height) / 2
    return rectangle((max(8, min(792 - width, left)), max(8, min(436 - height, top)), width, height))


def label_anchor(points, bounds):
    """PaintSector.TildaPos is a fraction of the whole path, not of one pin."""
    left, top, width, height = bounds
    cx, cy = left + width / 2, top + height / 2
    total = anchor = 0
    best = math.inf
    path = iter(points)
    x, y = next(path)
    for u, v in path:
        if y == v:
            delta, along, across = u - x, cx - x, cy - y
        else:
            delta, along, across = v - y, cy - y, cx - x
        x, y = u, v
        length = abs(delta)
        if not length:
            continue
        # Keep the leader away from arrowheads and rounded bends.
        margin = min(7, length / 2)
        if delta < 0:
            along = -along
        offset = max(margin, min(length - margin, along))
        distance = across ** 2 + (along - offset) ** 2
        if distance < best:
            best, anchor = distance, total + offset
        total += length
    return anchor / total if total else 0.5


class Builder:
    def __init__(self, db):
        self.db = db
        self.last = max((r['ELEMENT_ID'] for r in db['elements']), default=0)
        self.previous = {}
        self.now = datetime.now().strftime('%m/%d/%y %I:%M %p')
        if db.version != '2.0':
            self.now = datetime.utcnow().isoformat(timespec='milliseconds') + 'Z'

    def element(self, qualifier, parent=-1):
        self.last += 1
        e = self.last
        self.db.change('elements').append(dict(ELEMENT_ID=e, ELEMENT_NAME='', QUALIFIER_ID=qualifier,
                                               CREATED_BRANCH_ID=0, REMOVED_BRANCH_ID=LIVE))
        if qualifier != 7:
            key = qualifier, parent
            prev = 0 if parent == 0 else self.previous.get(key, -1)
            self.db.attr('hierarchicals', e, 1, ICON_ID=-1, PARENT_ELEMENT_ID=parent, PREVIOUS_ELEMENT_ID=prev)
            self.previous[key] = e
        return e

    def stream(self, name):
        e = self.element(8)
        self.db.attr('texts', e, 42, VALUE=text(name))
        return e

    def block(self, parent, spec, bounds, context):
        e = self.element(14, parent)
        x, y, w, h = bounds
        self.db.attr('texts', e, 55, VALUE=text(spec['name']))
        self.db.attr('rectangles', e, 27, X=x, Y=y, WIDTH=w, HEIGHT=h)
        self.db.attr('fonts', e, 28, NAME='Open Sans', SIZE=10, STYLE=0)
        self.db.attr('colors', e, 25, COLOR=-1)
        self.db.attr('colors', e, 26, COLOR=-16777216)
        self.db.attr('statuses', e, 29, TYPE=0, OTHER_NAME='')
        self.db.attr('function_types', e, 30, TYPE=3 if context else 1)
        self.db.attr('dates', e, 34, VALUE=self.now)
        self.db.attr('visual_datas', e, 23, DATA='8280808080808080' if 'diagram' in spec else '')
        if 'diagram' not in spec:
            self.db.attr('decomposition_types', e, 32, TYPE=-1)
        return e

    def sector(self, owner, stream, start, end, points, label=None, stub=0, shared=None):
        if stub:
            e = stub
            for table in ('sector_borders', 'sector_points', 'sector_properties'):
                rows = self.db.change(table)
                rows[:] = [r for r in rows if r['ELEMENT_ID'] != stub]
        else:
            e = self.element(7)
            self.db.attr('other_elements', e, 38, OTHER_ELEMENT=owner)
            self.db.attr('other_elements', e, 39, OTHER_ELEMENT=stream)
            self.db.attr('sectors', e, 43, CREATE_POS=0, CREATE_STATE=-1, SHOW_TEXT=1,
                         TEXT_ALIGMENT=0, VISUAL_ATTRIBUTES='')
        for attr, endpoint in [(44, start), (45, end)]:
            if endpoint:
                side = SIDES.index(endpoint.side) if endpoint.side else -1
                edge = endpoint.block == -1
                self.db.attr('sector_borders', e, attr, BORDER_TYPE=side if edge else -1,
                             CROSSPOINT=endpoint.cross, FUNCTION=endpoint.block,
                             FUNCTION_TYPE=-1 if edge else side, TUNNEL_SOFT=0)
        # Adjacent points share an ordinate object, not just a numeric coordinate.
        def ordinate(axis, value):
            if shared and (axis, value) in shared:
                return shared[axis, value]
            return self.db.next_id(ORD)

        for i, (x, y) in enumerate(points):
            if not i or points[i-1][0] != x:
                xid = ordinate('X', x)
            if not i or points[i-1][1] != y:
                yid = ordinate('Y', y)
            endpoint = start if i == 0 else end if i == len(points)-1 else None
            kind = -1
            if start and end and endpoint and endpoint.block == -1:
                neighbor = points[1] if i == 0 else points[-2]
                kind = int(x == neighbor[0])
            self.db.attr('sector_points', e, 40, POINT_TYPE=kind, POSITION=i,
                         X_ORDINATE_ID=xid, X_POSITION=x, Y_ORDINATE_ID=yid, Y_POSITION=y)
        x, y, w, h = label or (0, 0, 0, 0)
        visible = int(label is not None)
        self.db.attr('sector_properties', e, 41, SHOW_TEXT=visible, SHOW_TILDA=visible,
                     TEXT_X=x, TEXT_Y=y, TEXT_WIDTH=w, TEXT_HIEGHT=h, TRANSPARENT=1,
                     TILDA_POS=label_anchor(points, label) if visible else 0)

    def branch(self, owner, port, ends, label, lane):
        # A boundary bus has one T junction per additional branch. Traverse it
        # from the edge in both cases; only output merges reverse the sectors.
        side = port.side
        axis = 1 if side in 'IO' else 0
        ends.sort(key=lambda e: e.point[axis])
        require(len({e.point[axis] for e in ends}) == len(ends), 'Порты ветвей должны быть разнесены')
        # Only the bus and its junctions are shared. Aligned blocks have
        # independent perpendicular ordinates so moving one cannot move another.
        lane_pos = edge_point(side, ends[0].point, 32 + 18 * lane)[1-axis]
        shared = {('XY'[1-axis], lane_pos): self.db.next_id(ORD)}
        for end in ends[:-1]:
            shared['XY'[axis], end.point[axis]] = self.db.next_id(ORD)

        def segment(a, b, points, bounds=None, stub=0):
            if side == 'O':
                a, b = b, a
                points.reverse()
            self.sector(owner, port.stream, a, b, points, bounds, stub, shared)

        prev = End(-1, side, port.cross, edge_point(side, ends[0].point))
        for i, end in enumerate(ends):
            corner = edge_point(side, end.point, 32 + 18 * lane)
            require((end.point[1-axis] - corner[1-axis]) * (1 if side in 'IC' else -1) > 0,
                    f'Блок {end.block} слишком близко к границе для разветвления')
            if i == len(ends) - 1:
                segment(prev, end, [prev.point, corner, end.point])
                break
            junction = End(-1, '', self.db.next_id(CROSS), corner)
            points = [prev.point, corner]
            if i == 0:
                bounds = rectangle(label) if label else label_box(points, port.name)
                segment(prev, junction, points, bounds, port.stub)
            else:
                segment(prev, junction, points)
            segment(junction, end, [corner, end.point])
            prev = junction

    def split(self, owner, arrow, interface, connect):
        source = arrow['from']
        if '.' in source:
            name = text(arrow['name'])
            stream = self.stream(name)
            start = connect(source, stream, name)
            stub = 0
        else:
            require('name' not in arrow, f'Поток {source} наследует имя от родителя')
            port = interface[source]
            name, stream, stub = port.name, port.stream, port.stub
            start = None

        # A named variant is a distinct stream. The three sectors share the
        # junction and its ordinates, not their names or their child ports.
        legs = []
        has_two_outputs = all('.' not in b['to'] for b in arrow['branches'])
        for i, branch in enumerate(arrow['branches']):
            dest = branch['to']
            if '.' in dest:
                variant = text(branch['name'])
                flow = self.stream(variant)
                end = connect(dest, flow, variant)
                legs.append((end, flow, variant, 0))
            else:
                require('name' not in branch, f'Поток {dest} наследует имя от родителя')
                output = interface[dest]
                y = start.point[1] if start else 222
                if has_two_outputs:
                    y = max(60, min(384, y)) + (2*i - 1) * 45
                end = End(-1, 'O', output.cross, (EDGE['O'], y))
                legs.append((end, output.stream, output.name, output.stub))
        ends = [leg[0] for leg in legs]
        at = numbers(arrow['at'], 2) if 'at' in arrow else None
        if start is None:
            reference = ends[0].point
            if port.side == 'I' and all(e.side == 'C' for e in ends):
                reference = (0, min(e.point[1] for e in ends) - 32)
            start = End(-1, port.side, port.cross, edge_point(port.side, at or reference))
        if at is None:
            at = split_point(start, ends)
        junction = End(-1, '', self.db.next_id(CROSS), at)
        via = arrow.get('via')
        if via is None and start.point[0] != at[0] and start.point[1] != at[1]:
            via = [(at[0], start.point[1])]
        trunk = route(start, junction, via)
        shared = {(axis, value): self.db.next_id(ORD) for axis, value in zip('XY', at)}

        def draw(spec, flow, title, first, last, points, existing):
            label = rectangle(spec['label']) if 'label' in spec else label_box(points, title)
            self.sector(owner, flow, first, last, points, label, existing, shared)

        def direction(point):
            x, y = point
            if x == at[0]:
                return 'up' if y < at[1] else 'down'
            return 'left' if x < at[0] else 'right'

        draw(arrow, stream, name, start, junction, trunk, stub)
        directions = {direction(trunk[-2])}
        for branch, (end, flow, variant, existing) in zip(arrow['branches'], legs):
            bends = branch.get('via')
            if bends is None:
                bends = variant_bends(start, junction, end)
            points = route(junction, end, bends)
            directions.add(direction(points[1]))
            draw(branch, flow, variant, junction, end, points, existing)
        require(len(directions) == 3, 'Участки совпали в узле раздвоения: задайте at и via')

    def leaf(self, owner, ports):
        # Ramus stores the opposite half of every block connection even on a leaf.
        for port, point in ports.values():
            edge = End(-1, port.side, port.cross, edge_point(port.side, point))
            inside = edge_point(port.side, point, 30)
            if port.side == 'O':
                self.sector(owner, port.stream, None, edge, [inside, edge.point])
            else:
                self.sector(owner, port.stream, edge, None, [edge.point, inside])

    def page(self, owner, page, interface, context=False):
        keys(page, 'blocks arrows')
        blocks, arrows = page['blocks'], page['arrows']
        require(isinstance(blocks, list) and 1 <= len(blocks) <= 6 and isinstance(arrows, list),
                'На листе ожидаются blocks (1–6) и arrows')
        boxes = {}
        for i, spec in enumerate(blocks):
            keys(spec, 'name bounds diagram')
            rect = rectangle(spec.get('bounds', layout(i, len(blocks))))
            boxes[str(i+1)] = self.block(owner, spec, rect, context), rect
        children = self.draw_arrows(owner, boxes, arrows, interface)
        for spec, (block, _) in zip(blocks, boxes.values()):
            ports = children[block]
            if 'diagram' in spec:
                self.page(block, spec['diagram'], {k: port for k, (port, _) in ports.items()})
            else:
                self.leaf(block, ports)

    def draw_arrows(self, owner, boxes, arrows, interface, occupied=None):
        counts = Counter()
        for arrow in arrows:
            a, b = arrow_ports(arrow)
            for k, value, pattern in [('from', a, r'[ICM]\d+|[1-9]\d*\.O'), ('to', b, r'O\d+|[1-9]\d*\.[ICM]')]:
                tokens = value if isinstance(value, list) else [value]
                require(not isinstance(value, list) or len(value) >= 2, 'Для развилки нужны хотя бы два порта')
                for token in tokens:
                    require(isinstance(token, str) and re.fullmatch(pattern, token), f'Неверный порт {k}: {token}')
                    counts[token] += 1
                    if '.' in token:
                        require(token.split('.')[0] in boxes, f'Нет блока для порта {token}')
                    else:
                        require(token in interface and counts[token] == 1, f'Неизвестная или повторная граница {token}')
        used = Counter()
        lanes = Counter()
        children = defaultdict(dict)

        def connect(token, stream, name):
            index, side = token.split('.')
            block, (x, y, w, h) = boxes[index]
            used[token] += 1
            t = used[token] / (counts[token] + 1)
            if occupied and token in occupied:
                # Allocate new ports in the widest gap, leaving existing ports untouched.
                low, high = (y, y+h) if side in 'IO' else (x, x+w)
                stops = sorted([low, *occupied[token], high])
                a, b = max(zip(stops, stops[1:]), key=lambda gap: gap[1] - gap[0])
                t = (a - low + t * (b - a)) / (high - low)
            point = {'I': (x, y+h*t), 'O': (x+w, y+h*t), 'C': (x+w*t, y), 'M': (x+w*t, y+h)}[side]
            cross = self.db.next_id(CROSS)
            children[block][side + str(used[token])] = Port(side, cross, stream, name), point
            return End(block, side, cross, point)

        for arrow in arrows:
            if 'branches' in arrow:
                self.split(owner, arrow, interface, connect)
                continue
            a, b = arrow['from'], arrow['to']
            if isinstance(a, list) or isinstance(b, list):
                boundary, targets = (b, a) if isinstance(a, list) else (a, b)
                require(isinstance(boundary, str) and boundary in interface
                        and 'via' not in arrow and 'name' not in arrow, 'Развилка требует одну границу без via и name')
                port = interface[boundary]
                require(all(t.endswith('.' + port.side) for t in targets) and len(set(targets)) == len(targets),
                        'Развилка соединяет разные блоки с одной стороной ICOM')
                self.branch(owner, port, [connect(t, port.stream, port.name) for t in targets],
                            arrow.get('label'), lanes[port.side])
                lanes[port.side] += 1
                continue
            if '.' in a and '.' in b:
                name = text(arrow['name'])
                stream = self.stream(name)
                start, end = connect(a, stream, name), connect(b, stream, name)
                stub = 0
            else:
                external, internal = (a, b) if '.' not in a else (b, a)
                require('.' in internal, 'Нельзя соединять границы без блока')
                port = interface[external]
                require('name' not in arrow, f'Поток {external} наследует имя от родителя')
                stream, name, stub = port.stream, port.name, port.stub
                block = connect(internal, stream, name)
                edge = End(-1, port.side, port.cross, edge_point(port.side, block.point))
                start, end = (edge, block) if external == a else (block, edge)
            loop = start.block == end.block and end.side == 'C'
            points = route(start, end, arrow.get('via'), lanes[start.block])
            if loop:
                lanes[start.block] += 1
            label = rectangle(arrow['label']) if 'label' in arrow else label_box(points, name)
            self.sector(owner, stream, start, end, points, label, stub)
        missing = interface.keys() - counts.keys()
        require(not missing, f'На диаграмме {owner} не подключены {sorted(missing)}')
        return children


def create(spec):
    keys(spec, 'title author name bounds I C O M diagram arrows')
    title = text(spec['title'])
    require(isinstance(spec.get('author', ''), str), 'author должен быть строкой')
    db = Archive(fresh(title))
    builder = Builder(db)
    base = builder.element(9, 0)
    attribute = builder.element(3)
    root = builder.element(9, 0)
    tree = builder.element(10)
    db.attr('longs', base, 47, VALUE=9)
    db.attr('longs', attribute, 7, VALUE=55)
    db.attr('longs', root, 47, VALUE=14)
    db.attr('longs', tree, 6, VALUE=14)
    db.attr('texts', attribute, 8, VALUE='Название')
    db.attr('texts', attribute, 9, VALUE='Core.Text')
    db.attr('texts', tree, 8, VALUE=title)
    db.attr('visual_datas', root, 23, DATA='8280808080808080')
    db.attr('model_preferences', root, 48, CHANGE_DATE=builder.now, CREATE_DATE=builder.now,
            DEFINITION='', DIAGRAM_SIZE='A4', PROJECT_NAME=title, PROJECT_AUTOR=spec.get('author', ''), USED_AT='')
    interface, arrows = {}, []
    for side in 'ICOM':
        names = spec.get(side, [])
        require(isinstance(names, list), f'{side}: нужен массив названий')
        for i, name in enumerate(names, 1):
            key = side + str(i)
            interface[key] = Port(side, db.next_id(CROSS), builder.stream(name), name)
            a, b = key, '1.' + side
            if side == 'O':
                a, b = b, a
            arrows.append({'from': a, 'to': b})
    if 'arrows' in spec:
        require(isinstance(spec['arrows'], list), 'arrows: нужен массив связей контекста')
        arrows.extend(spec['arrows'])
    block = {k: spec[k] for k in ('name', 'bounds', 'diagram') if k in spec}
    builder.page(root, {'blocks': [block], 'arrows': arrows}, interface, context=True)
    db.open_context(title)
    return db
