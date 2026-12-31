# SPDX-License-Identifier: Apache-2.0
"""Локальная зависимость только для входных изображений, без установки в системный Python."""
from __future__ import annotations

import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import sysconfig
import tempfile
import zipfile


def support():
    return json.loads(files(__package__).joinpath('vision-wheels.json').read_bytes())


def wheel(row,folder,fetch):
    target=folder/Path(row['url']).name
    if not target.exists():
        if not fetch:
            raise ValueError('Для изображений выполните hoshiro setup --vision')
        folder.mkdir(parents=True,exist_ok=True)
        curl=str(Path(os.environ['SystemRoot'])/'System32/curl.exe') if os.name=='nt' else 'curl'
        print('Загрузка Pillow для локальной обработки изображений…',flush=True)
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            path=Path(temp)/target.name
            sp.run([curl,'-q','--fail','--silent','--show-error','--proto','=https',
                    '--max-filesize',str(row['size']),'--max-time','180','--retry','2',
                    '--output',str(path),'--',row['url']],check=True)
            if path.stat().st_size!=row['size'] or hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:
                raise ValueError('Не совпала контрольная сумма Pillow')
            os.replace(path,target)
    if target.is_symlink() or not target.is_file() or target.stat().st_size!=row['size']:
        raise ValueError('Некорректный архив Pillow')
    blob=target.read_bytes()
    if hashlib.sha256(blob).hexdigest()!=row['sha256']:
        raise ValueError('Изменён архив Pillow')
    return blob


def existing():
    try:
        from PIL import Image,ImageOps
        return True
    except ImportError:
        return False


def enable(root,fetch=False):
    if existing():
        return
    key=f'{sys.version_info.major}.{sys.version_info.minor}-{sys.platform}'
    row=support().get(key)
    if not row or sys.implementation.name!='cpython' or sysconfig.get_config_var('Py_GIL_DISABLED'):
        raise ValueError('Для --vision установите Pillow или выберите обычный CPython 3.11–3.15 x64.')
    import io
    folder=root/'optional'
    blob=wheel(row,folder,fetch)
    dest=folder/row['sha256']
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        if not os.path.lexists(dest):
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                staging=Path(temp)/'pillow'
                archive.extractall(staging)
                staging.rename(dest)
        if dest.is_symlink() or not dest.is_dir():
            raise ValueError('Некорректный каталог Pillow')
        # Проверяем также файлы бинарных расширений перед загрузкой.
        disk={p.relative_to(dest).as_posix() for p in dest.rglob('*') if p.is_file()}
        names={p.filename for p in archive.infolist() if not p.is_dir()}
        if disk!=names or any(p.is_symlink() for p in dest.rglob('*')):
            raise ValueError('Изменён состав Pillow')
        for n in names:
            if (dest/n).read_bytes()!=archive.read(n):
                raise ValueError('Изменён локальный файл Pillow')
    sys.path.insert(0,str(dest))
    if not existing():
        raise ValueError('Не удалось загрузить Pillow для этого интерпретатора')
