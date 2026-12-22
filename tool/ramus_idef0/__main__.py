"""Создание, правка и проверка диаграмм IDEF0 в формате Ramus 2.0.x (.rsf)."""
import argparse
import json
import os
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from zipfile import BadZipFile

from .diagram import Builder, Port, SIDES, create, keys, label_anchor, rectangle, text
from .layout import label_bounds, layout_issues
from .rsf import Archive, Model, require


def leaf_ports(model, block):
    edges = []
    for e, owner in model.owners.items():
        if owner != block:
            continue
        ends = [group[e] for group in model.ends if e in group]
        if len(ends) != 1 or ends[0]['BORDER_TYPE'] < 0 or e not in model.flows:
            return None
        end = ends[0]
        side = SIDES[end['BORDER_TYPE']]
        coord = 'Y_POSITION' if side in 'IO' else 'X_POSITION'
        edges.append((side, float(model.points[e][0][coord]), e, end['CROSSPOINT']))
    result = {}
    counts = dict.fromkeys(SIDES, 0)
    for side, _, e, cross in sorted(edges):
        counts[side] += 1
        stream = model.flows[e]
        result[side + str(counts[side])] = Port(side, cross, stream, model.name(stream), e)
    return result


def describe(model):
    def endpoint(end):
        if not end:
            return None
        if end['FUNCTION'] != -1:
            return f"{end['FUNCTION']}.{SIDES[end['FUNCTION_TYPE']]}"
        if end['BORDER_TYPE'] != -1:
            return SIDES[end['BORDER_TYPE']]
        return f"junction:{end['CROSSPOINT']}"

    parents = {model.tree[e]['PARENT_ELEMENT_ID'] for e in model.blocks}
    blocks = {}
    for e, code in model.order.items():
        ports = leaf_ports(model, e) if e not in parents else None
        blocks[e] = dict(code=code, name=model.name(e), parent=model.tree[e]['PARENT_ELEMENT_ID'],
                         bounds=[float(model.rects[e][k]) for k in ('X', 'Y', 'WIDTH', 'HEIGHT')],
                         ports={k: p.stream for k, p in ports.items()} if ports is not None else None)
    sectors = {}
    for e, owner in model.owners.items():
        label = model.labels[e]
        sectors[e] = {'owner': owner, 'stream': model.flows.get(e),
                      'from': endpoint(model.ends[0].get(e)), 'to': endpoint(model.ends[1].get(e)),
                      'alternative': model.sectors[e].get('ALTERNATIVE_TEXT', ''),
                      'label': label_bounds(label) if model.label_visible(e) else None}
    return dict(version=model.db.version, title=model.qualifier['QUALIFIER_NAME'],
                project=model.prefs.get('PROJECT_NAME'), author=model.prefs.get('PROJECT_AUTOR'),
                root=model.root, blocks=blocks, streams={e: model.name(e) for e in sorted(model.streams)},
                sectors=sectors, warnings=model.warnings)


def add_arrows(model, builder, pages, parents):
    occupied = {}
    for i, group in enumerate(model.ends):
        for e, end in group.items():
            block = end['FUNCTION']
            if block == -1:
                continue
            side = SIDES[end['FUNCTION_TYPE']]
            point = model.points[e][0 if i == 0 else -1]
            axis = 'Y_POSITION' if side in 'IO' else 'X_POSITION'
            occupied.setdefault(f'{block}.{side}', []).append(float(point[axis]))
    for key, arrows in pages.items():
        owner = int(key)
        require(isinstance(arrows, list) and arrows, f'Лист {owner}: нужен список стрелок')
        boxes = {str(e): (e, tuple(float(model.rects[e][k]) for k in ('X', 'Y', 'WIDTH', 'HEIGHT')))
                 for e in model.blocks if model.tree[e]['PARENT_ELEMENT_ID'] == owner and e not in parents}
        require(boxes, f'Лист {owner}: нет доступных листовых блоков')
        children = builder.draw_arrows(owner, boxes, arrows, {}, occupied)
        for block, ports in children.items():
            builder.leaf(block, ports)


def edit(model, patch):
    keys(patch, 'title author rename labels decompose add_arrows open_context')
    db = model.db
    previous_title = model.qualifier['QUALIFIER_NAME']
    require(isinstance(patch.get('open_context', False), bool), 'open_context должен быть логическим значением')
    if 'title' in patch:
        title = text(patch['title'])
        db.change('qualifiers')
        model.qualifier['QUALIFIER_NAME'] = title
        db.change('model_preferences')
        model.prefs['PROJECT_NAME'] = title
        db.change('texts')
        node, = [e for e, row in model.values('longs', 6).items() if row['VALUE'] == 14]
        model.texts[node, 8]['VALUE'] = title
    if 'author' in patch:
        require(isinstance(patch['author'], str), 'author должен быть строкой')
        db.change('model_preferences')
        model.prefs['PROJECT_AUTOR'] = patch['author']
    for key in ('rename', 'labels', 'decompose', 'add_arrows'):
        if key in patch:
            require(isinstance(patch[key], dict) and patch[key], f'{key}: нужен объект с ID')
    for key, name in patch.get('rename', {}).items():
        e = int(key)
        require(e in model.blocks or e in model.streams, f'Нет блока или потока {e}')
        attr = 55 if e in model.blocks else 42
        if (e, attr) in model.texts:
            db.change('texts')
            model.texts[e, attr]['VALUE'] = text(name)
        else:
            db.attr('texts', e, attr, VALUE=text(name))
            model.texts[e, attr] = db['texts'][-1]
    for key, bounds in patch.get('labels', {}).items():
        e = int(key)
        require(e in model.labels, f'Нет сектора {e}')
        db.change('sector_properties')
        db.change('sectors')
        model.sectors[e]['SHOW_TEXT'] = int(bounds is not None)
        label = model.labels[e]
        if bounds is None:
            label.update(SHOW_TEXT=0, SHOW_TILDA=0, TILDA_POS=0)
        else:
            require(model.can_label(e), f'Сектор {e}: нет потока или альтернативного текста')
            x, y, w, h = rectangle(bounds)
            label.update(SHOW_TEXT=1, SHOW_TILDA=0, TEXT_X=x, TEXT_Y=y, TEXT_WIDTH=w, TEXT_HIEGHT=h)
    for e, label in model.labels.items():
        if model.label_visible(e) and not model.label_attached(e):
            points = ((float(p['X_POSITION']), float(p['Y_POSITION'])) for p in model.points[e])
            db.change('sector_properties')
            label.update(SHOW_TILDA=1, TILDA_POS=label_anchor(points, label_bounds(label)))
    if 'decompose' in patch or 'add_arrows' in patch:
        builder = Builder(db)
        previous = {model.tree[e]['PREVIOUS_ELEMENT_ID'] for e in model.streams}
        if model.streams:
            require(model.streams - previous, 'Цикл в списке потоков')
            builder.previous[8, -1] = max(model.streams - previous)
        parents = {model.tree[e]['PARENT_ELEMENT_ID'] for e in model.blocks}
        decompositions = patch.get('decompose', {})
        if 'add_arrows' in patch:
            add_arrows(model, builder, patch['add_arrows'], parents | {int(k) for k in decompositions})
        for key, page in decompositions.items():
            block = int(key)
            require(block in model.blocks and block not in parents, f'{block} не листовой блок')
            ports = leaf_ports(model, block)
            require(ports is not None, f'У блока {block} нестандартные или безымянные граничные сектора')
            require(all(str(p.stub) not in patch.get('labels', {}) for p in ports.values()),
                    'Положение новой подписи задайте в arrows')
            for port in ports.values():
                if not model.sectors[port.stub]['SHOW_TEXT']:
                    db.change('sectors')
                    model.sectors[port.stub]['SHOW_TEXT'] = 1
            visual = model.values('visual_datas', 23).get(block)
            if visual is None:
                db.attr('visual_datas', block, 23, DATA='8280808080808080')
            elif not visual.get('DATA'):
                db.change('visual_datas')
                visual['DATA'] = '8280808080808080'
            builder.page(block, page, ports)
    db.open_context(model.qualifier['QUALIFIER_NAME'], None if patch.get('open_context') else previous_title)
    return db


def load_json(path):
    def distinct(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), 'Повтор ключа в JSON')
        return obj

    # json.loads detects UTF-8/UTF-16 BOMs, including Windows PowerShell 5.1 output.
    raw = sys.stdin.buffer.read() if path == '-' else Path(path).read_bytes()
    return json.loads(raw, object_pairs_hook=distinct)


def _write_json(content, output):
    if output is None:
        sys.stdout.write(content)
    else:
        with Path(output).open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(content)


def summary(path, model):
    print(f'{path}: OK — блоков {len(model.blocks)}, потоков {len(model.streams)}, секторов {len(model.sectors)}')
    for warning in model.warnings:
        print(f'  ! {warning}', file=sys.stderr)


def _run():
    parser = argparse.ArgumentParser(
        prog='ramus-idef0', description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='Пример (без установки: python -m ramus_idef0 из каталога tool):\n'
               '  ramus-idef0 example -o model.json\n'
               '  ramus-idef0 create model.json order.rsf\n'
               '  ramus-idef0 inspect order.rsf\n'
               '  ramus-idef0 check-layout order.rsf')
    commands = parser.add_subparsers(dest='command', required=True)
    example = commands.add_parser('example', help='Вывести пример JSON для create')
    commands.add_parser('check', help='Проверить структуру .rsf').add_argument('files', nargs='+')
    layout = commands.add_parser('check-layout', help='Проверить пересечения стрелок с блоками и подписями, '
                                                      'наложения подписей на блоки и друг на друга')
    layout.add_argument('files', nargs='+')
    inspect = commands.add_parser('inspect', help='Вывести объекты модели и их ID в JSON')
    inspect.add_argument('source')
    for command in (example, inspect):
        command.add_argument('-o', '--output', help='Новый JSON-файл в UTF-8 вместо вывода в терминал')
    render = commands.add_parser('render', help='Отрисовать PNG и проверить пересохранение в Ramus (JDK 17+)')
    render.add_argument('--jar', default=os.environ.get('RAMUS_JAR'),
                        help='Локальный ramus.jar вместо RAMUS_JAR или автоматической загрузки Ramus 2.0')
    render.add_argument('source', help='Доверенный файл .rsf')
    render.add_argument('output', help='Новый каталог для PNG и roundtrip.rsf')
    for name, description in [('create', 'Создать .rsf по модели JSON'),
                              ('edit', 'Применить правки JSON к копии .rsf')]:
        command = commands.add_parser(name, help=description)
        if name == 'edit':
            command.add_argument('source')
        command.add_argument('spec', help='JSON в UTF-8 или UTF-16 с BOM, либо - для stdin')
        command.add_argument('output', help='Новый файл .rsf')
    args = parser.parse_args()
    if args.command == 'example':
        _write_json(Path(__file__).with_name('order.json').read_text(encoding='utf-8'), args.output)
    elif args.command == 'render':
        from . import runtime

        return runtime.render(args.source, args.output, args.jar)
    elif args.command == 'check':
        for path in args.files:
            summary(path, Model(Archive.read(path)))
    elif args.command == 'check-layout':
        failed = False
        for path in args.files:
            count = 0
            for issue in layout_issues(Model(Archive.read(path))):
                print(f'{path}: {issue}', file=sys.stderr)
                count += 1
            if count:
                failed = True
                print(f'{path}: конфликтов раскладки — {count}', file=sys.stderr)
            else:
                print(f'{path}: OK — конфликтов раскладки нет')
        return int(failed)
    elif args.command == 'inspect':
        data = describe(Model(Archive.read(args.source)))
        _write_json(json.dumps(data, ensure_ascii=False, indent=2) + '\n', args.output)
    else:
        spec = load_json(args.spec)
        db = create(spec) if args.command == 'create' else edit(Model(Archive.read(args.source)), spec)
        summary(args.output, db.save(args.output))


def main():
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding='utf-8')
    try:
        return _run()
    except (OSError, ValueError, KeyError, TypeError, BadZipFile, ET.ParseError, OverflowError) as exc:
        print(f'Ошибка RSF: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
