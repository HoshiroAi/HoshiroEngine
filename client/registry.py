# SPDX-License-Identifier: Apache-2.0
"""Подключение весов по SHA-256. В реестре хранятся пути, копии GGUF не создаются."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from models.weights import CAT, download, paths, resolve, verify


def read(store):
    path=store/'profiles-v4.json'
    if not path.exists():
        return dict(default=CAT['default'],files={})
    if path.is_symlink() or path.stat().st_size>1048576:
        raise ValueError('Некорректный файл регистрации')
    data=json.loads(path.read_bytes())
    resolve(data['default'])
    if not isinstance(data['files'],dict) or not all(isinstance(k,str) and isinstance(v,str)
            and Path(v).is_absolute() for k,v in data['files'].items()):
        raise ValueError('Ожидался список абсолютных путей')
    return data


def write(store,data):
    store.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=store,delete=False) as f:
        f.write((json.dumps(data,ensure_ascii=False,indent=2)+'\n').encode())
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(f.name,store/'profiles-v4.json')
    finally:
        Path(f.name).unlink(missing_ok=True)


def known(data):
    # Один и тот же проектор или драфтер может иметь несколько имён.
    return {name:Path(data['files'][row['sha256']]) for name,row in CAT['files'].items()
            if row['sha256'] in data['files']}


def requested(key,store,vision,depth,head):
    return paths(key,store,vision,draft=depth!=0,head=head)


def find(item,names,sources):
    for src in sources:
        if src.is_file() and src.stat().st_size==item['bytes']:
            return src
        if not src.is_dir():
            continue
        for name in names:
            if (src/name).is_file():
                return src/name
        # Загрузчики иногда переименовывают части модели. Длина —
        # только фильтр, окончательное решение всегда по SHA-256.
        matches=[p for p in src.iterdir() if p.suffix.lower()=='.gguf'
                 and p.is_file() and p.stat().st_size==item['bytes']]
        if len(matches)==1:
            return matches[0]
    return None


def prompt(label,files,store,existing,ask):
    gib=sum(CAT['files'][p.name]['bytes'] for p in files)/2**30
    print(f'\n{label} · {len(files)} файл(а) · {gib:.2f} ГиБ')
    for p in files:
        print('  '+p.name)
    if existing:
        print('Найдены файлы. Нажмите Enter, чтобы проверить их.')
    while True:
        action=ask('1 — скачать, 2 — указать путь, 0 — позже > ').strip()
        if not action and existing:
            return [],False
        if action=='1':
            print('Каталог загрузки',store)
            return [],True
        if action=='2':
            raw=ask('Папка с файлами или один файл > ').strip().strip('"').strip("'")
            if raw:
                path=Path(raw).expanduser()
                if path.exists():
                    return [path],False
            print('Путь не найден.')
        if action=='0':
            return None


def connect(store,key,*,sources=(),fetch=False,vision=False,depth=None,head=False,ask=None):
    store.mkdir(parents=True,exist_ok=True)
    data=read(store)
    registered=known(data)
    files=requested(key,store,vision,depth,head)
    all_sources=list(sources)
    checked={}
    for label,roles in [(key,('model','model_2')),('DFlash2',('draft','draft_head')),
                        ('Проектор изображений',('mmproj',))]:
        group=[files[role] for role in roles if role in files]
        if not group:
            continue
        def locate(dst,extra,strict=False):
            row=CAT['files'][dst.name]
            names=[n for n,other in CAT['files'].items() if other['sha256']==row['sha256']]
            found=find(row,names,extra)
            if found:
                return found
            if strict:
                return None
            prev=registered.get(dst.name)
            if prev and prev.is_file():
                return prev
            return find(row,names,[store])
        download_missing=fetch
        choices=all_sources
        strict=bool(sources) and not fetch
        if ask is not None:
            result=prompt(label,group,store,all(locate(p,choices) for p in group),ask)
            if result is None:
                print('Регистрация оставлена без изменений.')
                return False
            extra,download_missing=result
            all_sources[:0]=extra
            strict=bool(extra)
            choices=extra or ([] if download_missing else all_sources)
        for dst in group:
            item=CAT['files'][dst.name]
            digest=item['sha256']
            src=locate(dst,choices,strict)
            if src is None and download_missing:
                download(dst,item)
                src=dst
                checked[digest]=src.resolve(strict=True)
            if src is None:
                raise ValueError(f'Нет {dst.name}. Используйте setup, import или pull с нужным профилем.')
            src=src.resolve(strict=True)
            if checked.get(digest)!=src:
                print('Проверка SHA-256',dst.name,flush=True)
                verify(src,item)
                checked[digest]=src
            data['files'][digest]=str(src)
            print('OK',dst.name,flush=True)
    data.update(default=key,vision=vision,depth=depth,head=bool(head))
    write(store,data)
    print('Подключён профиль',key)
    return True


def check(store,profile,full):
    expected=paths(profile.key,store,profile.vision,draft=profile.depth>0,head=profile.use_head)
    for role,original in expected.items():
        path=profile.weights[role]
        item=CAT['files'][original.name]
        if not path.is_file() or path.stat().st_size!=item['bytes']:
            raise ValueError(f'Нет совместимого файла {original.name}. Запустите setup --profile {profile.key}')
        # Qwen4 сверяет блоки обеих частей и драфтер при открытии архива.
        if full or not profile.mid or role=='mmproj':
            verify(path,item)
