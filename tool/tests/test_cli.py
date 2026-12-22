import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


class RamusCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.source = self.folder / 'Исходный проект.rsf'

    def cli(self, *args, stdin=None, status=0):
        result = subprocess.run(
            [sys.executable, '-B', '-m', 'ramus_idef0', *args],
            cwd=Path(__file__).resolve().parents[1], input=stdin,
            capture_output=True, encoding='utf-8', timeout=120 if args[0] == 'render' else 30)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stderr if status else result.stdout

    def inspect(self, path):
        return json.loads(self.cli('inspect', path))

    def example(self):
        self.cli('create', '-', self.source, stdin=self.cli('example'))
        return self.inspect(self.source)

    def test_edit_preserves_source_and_connections(self):
        original = self.example()
        before = self.source.read_bytes()
        block = next(k for k, b in original['blocks'].items() if b['code'] == 'A1')
        patch = self.folder / 'patch.json'
        patch.write_text(json.dumps({'rename': {block: 'Принять заказ & проверить'}}), encoding='utf-8')
        revised = self.folder / 'revised.rsf'

        self.cli('edit', self.source, patch, revised)
        self.cli('check', self.source, revised)
        self.cli('check-layout', self.source, revised)
        result = self.inspect(revised)

        self.assertEqual(result['blocks'][block]['name'], 'Принять заказ & проверить')
        self.assertEqual(result['sectors'], original['sectors'])
        self.assertEqual(result['warnings'], [])
        self.assertEqual(self.source.read_bytes(), before)

    def test_windows_json_encodings_and_paths(self):
        spec = self.folder / 'Модель заказа.json'
        changes = self.folder / 'Изменить автора.json'
        revised = self.folder / 'Новая версия.rsf'
        report = self.folder / 'Итог.json'
        changes.write_text('{"author":"Иван Петров"}', encoding='utf-8-sig')

        self.cli('example', '-o', spec)
        example = spec.read_text(encoding='utf-8')
        spec.write_text(example, encoding='utf-16')
        self.cli('create', spec, self.source)
        self.cli('edit', self.source, changes, revised)
        self.cli('inspect', revised, '--output', report)
        result = json.loads(report.read_text(encoding='utf-8'))

        self.assertEqual(result['title'], 'Обработка заказа')
        self.assertEqual(result['author'], 'Иван Петров')
        self.cli('inspect', self.source, '-o', report, status=1)
        self.assertEqual(json.loads(report.read_text(encoding='utf-8')), result)

    def test_utf8_pipe_with_non_unicode_system_encoding(self):
        with patch.dict(os.environ, PYTHONIOENCODING='cp1252'):
            self.cli('create', '-', self.source, stdin=self.cli('example'))
            result = self.inspect(self.source)

        self.assertEqual(result['title'], 'Обработка заказа')
        self.assertIn('Заявка', result['streams'].values())

    def test_create_refuses_overwrite(self):
        self.example()
        before = self.source.read_bytes()

        self.cli('create', '-', self.source, stdin='{"title":"Other","name":"Task"}', status=1)

        self.assertEqual(self.source.read_bytes(), before)

    def test_bad_spec_leaves_no_output(self):
        spec = {'title': 'Test', 'name': 'Process', 'I': ['Input'],
                'diagram': {'blocks': [{'name': 'Start'}], 'arrows': []}}

        error = self.cli('create', '-', self.source, stdin=json.dumps(spec), status=1)

        self.assertIn('I1', error)
        self.assertFalse(self.source.exists())

    def test_loop_and_named_branches(self):
        spec = {'title': 'Проверка', 'name': 'Обработать заявку', 'diagram': {
            'blocks': [{'name': 'Проверить'}, {'name': 'Уточнить'}, {'name': 'Одобрить'}],
            'arrows': [
                {'from': '1.O', 'name': 'Нужны уточнения?', 'branches': [
                    {'to': '2.C', 'name': 'Да'}, {'to': '3.C', 'name': 'Нет'}]},
                {'from': '2.O', 'to': '2.C', 'name': 'Повторный запрос', 'label': [447, 123, 110, 18]}
            ]}}

        self.cli('create', '-', self.source, stdin=json.dumps(spec))
        model = self.inspect(self.source)

        ids = {v['code']: k for k, v in model['blocks'].items()}
        visible = {model['streams'][str(s['stream'])]: (s['from'], s['to'])
                   for s in model['sectors'].values() if s['label']}
        start, junction = visible['Нужны уточнения?']
        self.assertEqual(start, ids['A1'] + '.O')
        self.assertTrue(junction.startswith('junction:'))
        self.assertEqual(visible['Да'], (junction, ids['A2'] + '.C'))
        self.assertEqual(visible['Нет'], (junction, ids['A3'] + '.C'))
        self.assertEqual(visible['Повторный запрос'], (ids['A2'] + '.O', ids['A2'] + '.C'))

    def test_layout_reports_both_conflicts_and_allows_touching(self):
        model = self.example()
        ports = {s['from']: k for k, s in model['sectors'].items() if s['owner'] == model['root']}
        invalid = self.folder / 'invalid.rsf'
        touching = self.folder / 'touching.rsf'
        for path, labels in [(invalid, {ports['C']: [88, 216, 85, 16], ports['I']: [300, 190, 75, 18]}),
                             (touching, {ports['I']: [200, 202, 80, 20]})]:
            self.cli('edit', self.source, '-', path, stdin=json.dumps({'labels': labels}))

        errors = self.cli('check-layout', invalid, status=1)
        self.cli('check-layout', touching)

        self.assertIn(f'проходит через подпись (сектор {ports["C"]})', errors)
        self.assertIn(f'подпись (сектор {ports["I"]}) накладывается на блок A0', errors)

    @unittest.skipUnless(os.environ.get('RAMUS_JAR') or os.environ.get('RAMUS_TEST_RENDER') == '1',
                         'Set RAMUS_JAR or RAMUS_TEST_RENDER=1 to run with JDK 17+')
    def test_native_roundtrip_and_images(self):
        model = self.example()
        output = self.folder / 'Проверка диаграмм'

        self.cli('render', self.source, output)
        saved = self.inspect(output / 'roundtrip.rsf')

        self.assertEqual(saved['blocks'], model['blocks'])
        self.assertEqual(saved['sectors'], model['sectors'])
        for owner in {block['parent'] for block in model['blocks'].values()}:
            with (output / f'diagram-{owner}.png').open('rb') as image:
                self.assertEqual(image.read(8), b'\x89PNG\r\n\x1a\n')
