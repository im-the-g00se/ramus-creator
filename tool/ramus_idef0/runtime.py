"""Provision the pinned Ramus 2.0 runtime only for native rendering."""
import hashlib
from http.client import HTTPException
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile


_URL = 'https://github.com/Vitaliy-Yakovchuk/ramus/releases/download/v2.0/ramus-2.0.zip'
_ZIP_SHA256 = 'a4df081dd8ecb80e7b4075c971999d18a37ff6afb74f7329884573b5fb0a09eb'
_JARS_SHA256 = '5afd01c7a8b49ba807c5f2edd0669ee3d8fe2e8a43d917a31e31852d11f934b0'
_CHUNK = 1024 * 1024


def _download(target):
    print(f'Загрузка Ramus 2.0: {_URL}', file=sys.stderr)
    digest = hashlib.sha256()
    try:
        with urlopen(_URL, timeout=60) as response, target.open('xb') as out:
            while chunk := response.read(_CHUNK):
                if out.tell() + len(chunk) > 64 * _CHUNK:
                    raise ValueError('Архив Ramus больше 64 МиБ')
                digest.update(chunk)
                out.write(chunk)
    except (OSError, HTTPException) as exc:
        raise ValueError(f'Не удалось загрузить Ramus 2.0: {exc}. Для работы без сети укажите --jar.') from exc
    if digest.hexdigest() != _ZIP_SHA256:
        raise ValueError('Не совпала SHA-256 архива Ramus 2.0. Загрузка отклонена.')


def _verified_jars(folder):
    # Hash names as well as contents and pass exactly these files to Java, not a wildcard.
    jars = sorted(folder.glob('*.jar'), key=lambda p: p.name)
    digest = hashlib.sha256()
    for jar in jars:
        content = hashlib.sha256()
        with jar.open('rb') as src:
            while chunk := src.read(_CHUNK):
                content.update(chunk)
        digest.update(jar.name.encode() + b'\0' + content.digest())
    if digest.hexdigest() != _JARS_SHA256:
        raise ValueError(f'Нарушена целостность библиотек Ramus: {folder}. Переместите каталог и повторите render.')
    return jars


def _cached_release(cache):
    folder = cache / 'ramus-2.0'
    if not folder.exists():
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            archive = Path(tmp) / 'ramus.zip'
            _download(archive)
            staged = Path(tmp) / 'jars'
            staged.mkdir()
            with ZipFile(archive) as release:
                for name in release.namelist():
                    if not name.startswith('ramus-2.0/lib/') or not name.endswith('.jar'):
                        continue
                    # The release repeats identical libraries in ramus/ and thirdparty/.
                    dest = staged / Path(name).name
                    if not dest.exists():
                        with release.open(name) as src, dest.open('xb') as out:
                            shutil.copyfileobj(src, out, _CHUNK)
            try:
                staged.rename(folder)
            except OSError:
                if not folder.is_dir():  # Another render may have populated the cache first.
                    raise
    return _verified_jars(folder)


def _cache_root():
    if os.environ.get('XDG_CACHE_HOME'):
        return Path(os.environ['XDG_CACHE_HOME'])
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
    return Path.home() / '.cache'


def _run_windows(command, jars, checker, projects):
    # The Windows Java launcher converts arguments to the system code page.
    # A manifest keeps the command short and represents every JAR as an ASCII URI.
    header = ('Class-Path: ' + ' '.join(jar.as_uri() for jar in jars)).encode('ascii')
    lines = b'\r\n '.join(header[i:i + 70] for i in range(0, len(header), 70))
    with tempfile.TemporaryDirectory() as work:
        with ZipFile(Path(work) / 'classpath.jar', 'w') as archive:
            archive.writestr('META-INF/MANIFEST.MF', b'Manifest-Version: 1.0\r\n' + lines + b'\r\n\r\n')
        shutil.copyfile(checker, Path(work) / checker.name)
        return subprocess.run([*command, '-cp', 'classpath.jar', checker.name, *projects], cwd=work).returncode


def render(source, output, jar):
    if not Path(source).is_file():
        raise ValueError(f'Нет файла проекта: {source}')
    if Path(output).exists():
        raise ValueError(f'Для отрисовки нужен новый каталог: {output}')
    java = shutil.which('java.exe' if sys.platform == 'win32' else 'java')
    if not java:
        raise ValueError('Для отрисовки нужен JDK 17+ с java в PATH')

    command = [Path(java).absolute(), '-Djava.awt.headless=true', '-Dfile.encoding=UTF-8']
    if jar:
        if not Path(jar).is_file():
            raise ValueError(f'Не найден ramus.jar: {jar}')
        jars = [Path(jar).absolute()]
    else:
        cache = _cache_root() / 'ramus-idef0'
        jars = _cached_release(cache.resolve())
        command.append('-Dramus.legacyDates=true')
    checker = Path(__file__).with_name('RamusCheck.java')
    projects = [Path(path).absolute().as_uri() for path in (source, output)]
    if sys.platform == 'win32':
        return _run_windows(command, jars, checker, projects)
    if any(os.pathsep in str(path) for path in jars):
        raise ValueError(f'Путь к библиотекам содержит разделитель Java classpath: {os.pathsep}')
    classpath = os.pathsep.join(map(str, jars))
    return subprocess.run([*command, '-cp', classpath, checker, *projects]).returncode
