#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Автономный установщик. Один файл для загрузки из GitHub и установки с диска.
set -eu
if [ ! -x /usr/bin/python3 ]; then
    echo 'Для установки требуется /usr/bin/python3 версии 3.10 или новее.' >&2
    exit 1
fi
exec /usr/bin/python3 -I - "$@" <<'PY'
import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile

TAG = 'v0.3.0-beta.1'
NAME = 'HoshiroEngine-0.3.0-beta.1-linux-x86_64-sm86'
BASE = 'https://github.com/HoshiroAi/HoshiroEngine/releases/download/' + TAG
SHA256 = '3d19cb725c983f33cd4dd88f79882c493718068d5883d591d82cdf082ef234e6'
KEY = b"""-----BEGIN PUBLIC KEY-----
MIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAvWtXkUsiX/H8Y19yXY5h
uXpJ8BEqwReYLMy5ASTJpADp5rDGUpWkOHO9hzeEbISkUFhMhdjCZnfDFDUhjADy
oubz7dwaPl02uGmKUEr80P439kSEql+aPItF0MRsEikIFzBJbm9jl7o4k5a+8mMO
LtzGywJp2Zr4HBpk9XqiV5jRu0XuR2tSpkYjk5c6aM27+4/B7qpkSAzRCWfHz7BR
j8eXtQLrKgqxol0k5C+4955bAnAX23YY97upXG/Z2vlQqDqnRUjKZ1YSPIlnixRk
8MoHLxPSxwmMuvjzIMqZqzLhOJB/8H1PIXPGZ2lO5esOXUyvMxKCGjjOefDgqzLD
oX5Vbv1cafwIvho2qW6axWkkopSxHZ1pvxhSToy+g2p8MUZ6vSdmLFxGxNJXKBLU
/TmBZclLOeCTWyaBR0Sb/Ncxkz4IMT+KQMXFoHCkw1mQIVfPJXvVLxSsXQjj/pf/
m70KDy6+bgbxNFUfum4tcNg7Fpj1ShJOIZELSvdpxFuJAgMBAAE=
-----END PUBLIC KEY-----
"""
HOME = Path.home().resolve()
CLI = HOME / '.local/bin/hoshiro'
ROOT = HOME / '.local/share/hoshiro'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def preflight(online):
    require(os.geteuid() != 0, 'Запустите от обычного пользователя без sudo.')
    require(sys.version_info >= (3, 10), 'Требуется Python 3.10 или новее.')
    require(sys.platform == 'linux' and platform.machine() == 'x86_64',
            'Эта версия поддерживает Linux x86-64.')
    libc, version = platform.libc_ver()
    require(libc == 'glibc' and tuple(map(int, version.split('.'))) >= (2, 38),
            'Требуется glibc 2.38 или новее.')
    tools = ['openssl', 'nvidia-smi', 'systemd-run', 'systemctl']
    for tool in tools + (['curl'] if online else []):
        require(shutil.which(tool), 'Не найдена программа ' + tool)
    require(Path('/sys/fs/cgroup/cgroup.controllers').exists() and
            sp.run(['systemctl', '--user', 'show', '-p', 'Version'],
                   stdout=sp.DEVNULL, timeout=10).returncode == 0,
            'Нужны cgroup v2 и активная пользовательская сессия systemd.')
    info = sp.check_output(['nvidia-smi', '--query-gpu=name,compute_cap,driver_version,memory.total,memory.free',
                            '--format=csv,noheader,nounits'], text=True, timeout=10)
    rows = info.strip().splitlines()
    require(len(rows) == 1, 'Нужна одна видеокарта RTX 3060 12 ГиБ.')
    gpu, cc, driver, total, free = map(str.strip, rows[0].split(','))
    require(gpu == 'NVIDIA GeForce RTX 3060' and cc == '8.6' and int(total) >= 12288,
            'Поддерживается GeForce RTX 3060 12 ГиБ. Обнаружена ' + gpu)
    require(tuple(map(int, driver.split('.'))) >= (620, 85, 2), 'Обновите драйвер NVIDIA до 620.85.02 или новее.')
    require(int(free) >= 11600, 'Освободите 11 600 МиБ видеопамяти для движка.')
    mem = {line.split(':')[0]: int(line.split()[1]) // 1024
           for line in Path('/proc/meminfo').read_text().splitlines()}
    require(mem['MemAvailable'] >= 12288 and mem['MemFree'] >= 7680,
            f"Нужны 12 ГиБ доступной RAM и 7680 МиБ свободной. Сейчас {mem['MemAvailable']} и {mem['MemFree']} МиБ.")
    require(not os.path.lexists(CLI) or (CLI.is_symlink() and CLI.readlink() == ROOT/'current/hoshiro.py'),
            'Файл ~/.local/bin/hoshiro уже занят другой программой.')
    pinned = ROOT / 'trusted.pub'
    require(not pinned.exists() or pinned.read_bytes() == KEY,
            'Ключ установленной версии отличается. Существующая установка сохранена.')
    disk = next(p for p in (ROOT, *ROOT.parents) if p.is_dir())
    require(shutil.disk_usage(disk).free >= 3 * 2**30, 'Освободите 3 ГиБ на диске для установки.')


def download(name, dest, limit):
    sp.run(['curl', '-q', '--fail', '--location', '--show-error', '--progress-bar',
            '--proto', '=https', '--proto-redir', '=https', '--retry', '2',
            '--connect-timeout', '20', '--max-filesize', str(limit),
            '--output', str(dest), BASE + '/' + name], check=True)


def release_pages(f):
    # Не оставляем в памяти вторую копию уже прочитанного архива.
    if hasattr(os, 'posix_fadvise'):
        try:
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        except OSError:
            pass


def install(tmp, archive):
    key = tmp / 'hoshiro.pub'
    key.write_bytes(KEY)
    if archive is None:
        print('Загружаю HoshiroEngine 0.3.0 beta 1 с GitHub (465 МиБ)…', flush=True)
        archive = tmp / (NAME + '.tar')
        download(NAME + '.tar.sig', str(archive) + '.sig', 4096)
        download(NAME + '.tar', archive, 487229440)
    signature = Path(str(archive) + '.sig')
    require(archive.is_file() and signature.is_file(), 'Нужны файлы .tar и .tar.sig в одном каталоге.')
    print('Проверяю SHA-256 и подпись пакета…', flush=True)
    with archive.open('rb') as f:
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(block)
        require(digest.hexdigest() == SHA256, 'Контрольная сумма неверна. Скачайте архив этой версии заново.')
        f.seek(0)
        check = sp.run(['openssl', 'dgst', '-sha256', '-verify', str(key), '-signature', str(signature)],
                       stdin=f, stdout=sp.DEVNULL)
        require(check.returncode == 0, 'Подпись пакета недействительна. Установка отменена.')
        f.seek(0)
        # Берём только обычные файлы по фиксированным именам из проверенного архива.
        with tarfile.open(fileobj=f, mode='r:') as tar:
            for name in ('hoshiro.py', 'manifest.json', 'manifest.sig', 'hoshiro.tar.gz'):
                member = tar.getmember(NAME + '/' + name)
                require(member.isfile(), 'Некорректный состав пакета.')
                with tar.extractfile(member) as src, (tmp/name).open('xb') as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                    dst.flush()
                    release_pages(dst)
        release_pages(f)
    # Штатный клиент повторно проверяет совместимость, манифест и каждый файл.
    sp.run([sys.executable, '-I', tmp/'hoshiro.py', 'install', tmp,
            '--key', key, '--channel', 'beta'], check=True)


def main():
    parser = argparse.ArgumentParser(prog='sh install.sh', description='Установка HoshiroEngine для RTX 3060 12 ГиБ')
    parser.add_argument('--archive', type=Path, help='Локальный .tar с подписью .tar.sig рядом')
    parser.add_argument('--models', type=Path, help='Сразу подключить каталог Qwen4 Mid и DFlash2')
    parser.add_argument('--check', action='store_true', help='Только проверить системные требования')
    args = parser.parse_args()
    os.umask(0o077)
    os.environ['HOME'] = str(HOME)
    if args.models:
        require(args.models.is_dir(), 'Укажите существующий каталог модели.')
    preflight(args.archive is None)
    if args.check:
        print('Системные требования выполнены.')
        return
    ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='setup-', dir=ROOT) as folder:
        install(Path(folder), args.archive)
    if args.models:
        print('Проверяю файлы модели. Это может занять несколько минут…', flush=True)
        sp.run([CLI, 'import', args.models], check=True)
    else:
        print('Если модель ещё не подключена, укажите папку с тремя файлами GGUF.')
        print('  ~/.local/bin/hoshiro import "/путь/к/весам"')
    print('Запуск веб-чата и API на http://127.0.0.1:8080/')
    print('  ~/.local/bin/hoshiro serve')


try:
    main()
except (OSError, ValueError, KeyError, tarfile.TarError, sp.SubprocessError) as error:
    sys.exit('HoshiroEngine. ' + str(error))
PY
