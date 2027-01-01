# SPDX-License-Identifier: Apache-2.0
"""Установка только для текущего пользователя. Параметры модели не попадают в командную строку."""
from __future__ import annotations

import hashlib
import json
import msvcrt
import os
from pathlib import Path
import shutil
import sys
import tempfile
import types
from urllib import request
from urllib.error import URLError
from urllib.parse import urlsplit

HERE = Path(__file__).absolute().parent
RUNTIME = 'runtime-3.14.11'
SOURCE = (HERE / 'release.py').read_bytes()
# Используется ровно тот же код, что и в install.cmd этого выпуска.
b = types.ModuleType('hoshiro_release')
b.__file__ = str(HERE / 'release.py')
exec(compile(SOURCE, b.__file__, 'exec'), vars(b))


class HTTPSRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        b.require(urlsplit(newurl).scheme == 'https', 'Загрузка возможна только через HTTPS')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_archive(path):
    if shutil.disk_usage(HERE).free < b.SIZE + 64 * 2**20:
        raise ValueError('Недостаточно места в папке временных файлов')
    opener = request.build_opener(HTTPSRedirect())
    req = request.Request(b.BASE + b.ARCHIVE, headers={'User-Agent': 'HoshiroEngine/' + b.VERSION})
    for attempt in range(3):
        try:
            with opener.open(req, timeout=60) as response, path.open('wb') as out:
                b.require(response.status == 200 and urlsplit(response.url).scheme == 'https',
                          'Не удалось получить ZIP по HTTPS')
                length = response.getheader('Content-Length')
                b.require(length is None or int(length) == b.SIZE, 'Некорректная длина архива')
                count = 0
                next_percent = 0
                while chunk := response.read(2**20):
                    count += len(chunk)
                    b.require(count <= b.SIZE, 'Превышен размер пакета')
                    out.write(chunk)
                    percent = 100 * count // b.SIZE
                    if percent >= next_percent:
                        print('HoshiroEngine', percent, '%', flush=True)
                        next_percent = percent + 5
                if count == b.SIZE:
                    return
        except (URLError, OSError) as exc:
            print('HTTPS', attempt + 1, str(exc.reason if isinstance(exc, URLError) else exc), flush=True)
        if attempt != 2:
            print('Повторная загрузка…', flush=True)
    raise ValueError('Ошибка загрузки. Установите полный пакет Offline.')


def same(path, original):
    with b.plain(path).open('rb') as f, b.plain(original).open('rb') as src:
        return b.digest(f) == b.digest(src)


def runtime_files():
    return sorted(p.name for p in (HERE / 'runtime').iterdir())


def install_runtime():
    # До этого шага ZIP, подпись, манифест и уже установленная версия проверены.
    dest = b.ROOT / RUNTIME
    receipt = b.ROOT / 'windows-setup.json'
    previous = {}
    if os.path.lexists(receipt):
        previous = json.loads(b.plain(receipt).read_bytes())
    for name in ('Hoshiro.ico', 'Models.exe'):
        path = b.ROOT / name
        if os.path.lexists(path):
            with b.plain(path).open('rb') as f:
                b.require(previous.get(name) == b.digest(f).hex(), 'В каталоге другой файл ' + name)
    b.require(previous or not os.path.lexists(b.ROOT / 'Uninstall.exe'), 'В папке уже есть Uninstall.exe')
    if os.path.lexists(dest):
        b.plain(dest, True)
        b.require(sorted(p.name for p in dest.iterdir()) == runtime_files() and
                  all(same(dest / name, HERE / 'runtime' / name) for name in runtime_files()),
                  'Встроенный Python повреждён или изменён. Проверьте папку ' + RUNTIME)
    else:
        with tempfile.TemporaryDirectory(dir=b.ROOT) as temp:
            stage = Path(temp) / RUNTIME
            shutil.copytree(HERE / 'runtime', stage)
            stage.rename(dest)
    hashes = {}
    for name in ('Hoshiro.ico', 'Models.exe'):
        data = (HERE / name).read_bytes()
        hashes[name] = hashlib.sha256(data).hexdigest()
        b.atomic(b.ROOT / name, data)
    b.atomic(receipt, json.dumps(hashes).encode())


def install(online):
    archive = HERE / b.ARCHIVE
    if online:
        fetch_archive(archive)
    sys.argv = ['install.cmd', '--archive', str(archive), '--no-models']
    b.install(SOURCE, prepare=install_runtime)


def removable(path):
    # Не удаляем переходы, чужой код или изменённые пользователем файлы.
    try:
        version = b.version(path.name)
        b.validate(path, version)
    except (ValueError, KeyError, TypeError, OSError):
        return False
    return True


def remove():
    root = b.ROOT
    b.plain(root, True)
    b.plain(b.VERSIONS, True)
    b.require(b.plain(root / 'key.sha256').read_bytes() == hashlib.sha256(b.KEY).hexdigest().encode(),
              'Невозможно подтвердить владельца установки')
    lock = b.plain(root / 'install.lock')
    with lock.open('r+b') as handle:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        state = b.state()
        active = b.version(state['current'])
        b.require(b.plain(root / 'bootstrap.py').read_bytes() == SOURCE,
                  'Другой выпуск управляет этой установкой. Используйте его мастер.')
        b.require(b.plain(root / 'start.cmd').read_bytes() == b.START and
                  b.plain(root / 'hoshiro.cmd').read_bytes() == b.CLIENT, 'Изменены файлы запуска')
        folders = [p for p in b.VERSIONS.iterdir() if removable(p)]
        b.require(b.VERSIONS / active in folders, 'Проверьте файлы текущей версии перед удалением')
        runtime = root / RUNTIME
        owned = []
        if os.path.lexists(runtime):
            b.plain(runtime, True)
            for name in runtime_files():
                f = runtime / name
                if f.exists() and same(f, HERE / 'runtime' / name):
                    owned.append(f)
        receipt = b.plain(root / 'windows-setup.json')
        hashes = json.loads(receipt.read_bytes())
        for name in ('Hoshiro.ico', 'Models.exe'):
            path = root / name
            if path.exists():
                with b.plain(path).open('rb') as f:
                    if hashes.get(name) == b.digest(f).hex():
                        owned.append(path)
        owned.append(receipt)
        managed = [file for folder in folders for file in folder.iterdir()]
        managed += owned + [root / name for name in ('start.cmd', 'hoshiro.cmd', 'bootstrap.py', 'active.json', 'key.sha256')]
        # Сначала проверяем, что запущенный чат не удерживает исполняемые файлы.
        check_unused(managed)
        for file in managed:
            file.unlink()
        for folder in [*folders, b.VERSIONS, runtime]:
            try:
                folder.rmdir()
            except OSError:
                pass
    lock.unlink()
    print('Пакеты удалены. Веса, пути и пользовательские данные сохранены.', flush=True)


def check_unused(paths):
    import ctypes as c
    from ctypes import wintypes as w
    lib = c.WinDLL('kernel32.dll', use_last_error=True, winmode=0x800)
    lib.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    lib.CreateFileW.restype = w.HANDLE
    lib.CloseHandle.argtypes = [w.HANDLE]
    for path in paths:
        h = lib.CreateFileW(str(b.plain(path)), 0x10000, 0, None, 3, 0, None)
        if h == c.c_void_p(-1).value:
            raise ValueError('Закройте HoshiroEngine и повторите удаление. Занят файл ' + path.name)
        lib.CloseHandle(h)


def models():
    # Только данные из полей мастера. Никаких путей из UI в cmd.exe.
    options = (HERE / 'choices.txt').read_text(encoding='utf-16-le').split('\n')
    b.require(len(options) == 5, 'Некорректный выбор')
    key, use_draft, download, model, draft = options
    b.require(key.isascii() and key.replace('-', '').isalnum() and key[:1].isalpha() and
              use_draft in ('0', '1') and download in ('0', '1'), 'Проверьте параметры модели')
    args = ['prepare', '--profile', key]
    if use_draft == '0':
        args += ['--depth', '0']
    if download == '1':
        args.append('--download')
    for folder in (model, draft if use_draft == '1' else ''):
        if folder:
            path = Path(folder.strip().strip('"'))
            b.require(path.is_absolute() and path.is_dir(), 'Укажите существующую папку с весами')
            args += ['--source', str(path)]
    b.run(args)


def main(action):
    b.require(sys.version_info[:3] == (3, 14, 11) and sys.maxsize > 2**32, 'Неверная версия Python')
    b.require(sys.getwindowsversion().build >= 19045, 'Требуется Windows 10 22H2 или Windows 11 x64')
    if action in ('online', 'offline'):
        install(action == 'online')
    elif action == 'remove':
        remove()
    elif action == 'models':
        models()
    else:
        raise ValueError('Неизвестный режим мастера')


if __name__ == '__main__':
    try:
        # Изолированные процессы встроенного Python не используют системные пакеты.
        if sys.stdout:
            # Маркер UTF-16LE позволяет nsExec корректно показать кириллицу в любой локали.
            sys.stdout.reconfigure(encoding='utf-16-le', errors='replace', line_buffering=True)
            print('\ufeffHoshiroEngine', b.VERSION, flush=True)
        main(sys.argv[1])
    except Exception as exc:
        error = ' '.join(str(exc).split())[:700] or type(exc).__name__
        (HERE / 'error.txt').write_text(error, encoding='utf-16-le')
        print(error, flush=True)
        sys.exit(1)
