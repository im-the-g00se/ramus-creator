"""Check saved Ramus geometry in sheet coordinates, independently of rendering."""
from collections import defaultdict
from itertools import combinations

from .rsf import table_path


# Ignore floating-point noise where a port lands on the edge of its block.
EPS = 1e-7


def label_bounds(label):
    return [float(label[k]) for k in ('TEXT_X', 'TEXT_Y', 'TEXT_WIDTH', 'TEXT_HIEGHT')]


def _rect(row):
    return tuple(float(row[k]) for k in ('X', 'Y', 'WIDTH', 'HEIGHT'))


def _crosses(start, end, rect):
    # Clip the segment's parameter interval against the open rectangle. This
    # also handles diagonal segments in imported files and re-entry into a port's own block.
    enter, leave = 0.0, 1.0
    for axis in (0, 1):
        low, high = rect[axis] + EPS, rect[axis] + rect[axis + 2] - EPS
        origin = start[axis]
        delta = end[axis] - origin
        if not delta:
            if not low < origin < high:
                return False
            continue
        a, b = (low - origin) / delta, (high - origin) / delta
        enter, leave = max(enter, min(a, b)), min(leave, max(a, b))
        if enter >= leave:
            return False
    return True


def _overlap(a, b):
    x, y, w, h = a
    u, v, s, t = b
    return (min(x + w, u + s) - max(x, u) > EPS and
            min(y + h, v + t) - max(y, v) > EPS)


def layout_issues(model):
    blocks = defaultdict(dict)
    for block in model.order:
        owner = model.tree[block]['PARENT_ELEMENT_ID']
        blocks[owner][block] = _rect(model.rects[block])

    # Collect every label before checking routes: a later sector can label an earlier path.
    labels = defaultdict(list)
    for e, owner in model.owners.items():
        if owner in blocks and model.label_visible(e):
            labels[owner].append((f'сектор {e}', label_bounds(model.labels[e])))

    # Ramus 2.0.2 can also store standalone text on the sheet.
    if table_path('text_labels') in model.db.files:
        for row in model.db['text_labels']:
            owner = row['ELEMENT_ID']
            if owner in blocks and row.get('TEXT', '').strip():
                labels[owner].append((f'текст {row["POSITION"]}', _rect(row)))

    for e, owner in model.owners.items():
        if owner not in blocks:  # Hidden continuation inside an undecomposed block.
            continue
        sheet = model.order.get(owner, 'A-0')
        previous = None
        for point in model.points[e]:
            current = float(point['X_POSITION']), float(point['Y_POSITION'])
            if previous is not None:
                for block, rect in blocks[owner].items():
                    if _crosses(previous, current, rect):
                        yield (f'{sheet} (лист {owner}): сектор {e}, отрезок {point["POSITION"]} '
                               f'проходит через блок {model.order[block]} (ID {block})')
                for name, rect in labels.get(owner, ()):
                    if _crosses(previous, current, rect):
                        yield (f'{sheet} (лист {owner}): сектор {e}, отрезок {point["POSITION"]} '
                               f'проходит через подпись ({name})')
            previous = current

    for owner, items in labels.items():
        sheet = model.order.get(owner, 'A-0')
        for name, bounds in items:
            for block, rect in blocks[owner].items():
                if _overlap(bounds, rect):
                    yield (f'{sheet} (лист {owner}): подпись ({name}) '
                           f'накладывается на блок {model.order[block]} (ID {block})')
        for (first, a), (second, b) in combinations(items, 2):
            if _overlap(a, b):
                yield f'{sheet} (лист {owner}): наложение подписей — {first} и {second}'
