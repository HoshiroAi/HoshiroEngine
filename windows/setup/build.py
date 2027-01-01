#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Графические установщики для готового подписанного ZIP. Сборка не обращается к сети."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import struct
import subprocess as sp
import sys
import tempfile
import zipfile

PYTHON_SHA256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
HERE = Path(__file__).absolute().parent
SOURCES = ('build.py', 'runner.py', 'common.nsh', 'installer.nsi', 'models.nsi', 'README.md')
PROFILES = (
    ('qwen4-mid-12gb', 'Qwen4 35B-A3B  /  V4 Mid · Авто 1М'),
    ('qwen4-8gb', 'Qwen4 35B-A3B  /  V4 Low'),
    ('qwen4-high-16gb', 'Qwen4 35B-A3B  /  V4 High'),
    ('glimmer-low', 'Muse Glimmer 1.5 30B  /  Low'),
    ('glimmer-mid', 'Muse Glimmer 1.5 30B  /  Mid'),
    ('glimmer-high', 'Muse Glimmer 1.5 30B  /  High'),
    ('inkling-1m', 'Inkling 2 Mini'),
    ('qwen38-low', 'Qwen3.8 27B  /  Low'),
    ('qwen38-mid', 'Qwen3.8 27B  /  Mid'),
)


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(2**20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def artwork(root):
    # Знак локального чата и растущие страницы контекста. Внешних изображений и шрифтов нет.
    from PIL import Image, ImageDraw
    scale = 4
    def spark(d, x, y, r, color):
        def pt(a, b):
            return round(scale * (x + a*r)), round(scale * (y + b*r))
        arc = []
        for i in range(160):
            a = math.tau*i/160
            arc.append(pt(math.cos(a)**3, math.sin(a)**3))
        d.polygon(arc, fill=color)
        for k in (-1, 1):
            d.line([pt(-.54, k*.54), pt(.54, -k*.54)], color, max(1, round(r*.072*scale)))
    ink, coral, white = '#151619', '#ff9968', '#fff0e3'
    icon = Image.new('RGBA', (256*scale,)*2)
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((0,0,256*scale-1,256*scale-1), radius=56*scale, fill=ink)
    spark(draw, 124, 132, 111, coral)
    spark(draw, 202, 53, 24, white)
    icon.resize((256,256), Image.Resampling.LANCZOS).save(root/'Hoshiro.ico', sizes=[(i,i) for i in (16,20,24,32,40,48,64,96,128,256)])
    side = Image.new('RGB',(164*scale,314*scale), ink)
    d = ImageDraw.Draw(side)
    for i in range(13):
        y = 287-9*i
        c = (69+12*i,54+7*i,52+4*i)
        d.line([(scale*x, scale*(y+v)) for x,v in [(-8,-9),(82,26),(176,-10)]], c, 5)
    d.polygon([(x*scale,y*scale) for x,y in [(8,164),(82,136),(156,164),(82,192)]],fill=coral)
    d.polygon([(x*scale,y*scale) for x,y in [(28,164),(82,144),(136,164),(82,184)]],fill=ink)
    spark(d,82,91,62,coral)
    for x,y,r in [(121,46,12),(30,124,5),(132,113,7),(47,53,4),(27,86,2)]:
        spark(d,x,y,r,white)
    side.resize((164,314), Image.Resampling.LANCZOS).save(root/'sidebar.bmp')


def choices(catalog, output):
    add, select = [], []
    covered = set()
    for i, (key, title) in enumerate(PROFILES):
        model = catalog['profiles'][key]['model']
        covered.add(model)
        files = catalog['models'][model]
        def size(draft):
            n = sum(catalog['files'][item]['bytes'] for role,item in files.items()
                    if role in ('model','model_2') or (draft and role=='draft'))
            return f'{n/2**30:.1f}'.replace('.', ',')
        add.append('  $'+'{NSD_CB_AddString} $Combo "' + title + '"')
        select += ['  $'+('{If}' if not i else '{ElseIf}')+' $Index == '+str(i),
                   '    StrCpy $Key "'+key+'"',
                   '    StrCpy $Size "'+size(False)+'"',
                   '    $'+'{If} $UseDraft == 1',
                   '      StrCpy $Size "'+size(True)+'"',
                   '    $'+'{EndIf}']
    if covered != set(catalog['models']):
        raise ValueError('Мастер не охватывает каталог')
    select += ['  $'+'{EndIf}']
    output.write_text('!macro AddModels\n'+'\n'.join(add)+'\n!macroend\n!macro SelectModel\n'+
                      '\n'.join(select)+'\n!macroend\n', encoding='utf-8-sig')


def compile_nsis(work, name, args, output):
    sp.run(['makensis', '-V2', '-INPUTCHARSET', 'UTF8', *args, name], cwd=work, check=True)
    file = work / output
    with file.open('rb') as binary:
        binary.seek(60)
        binary.seek(struct.unpack('<I',binary.read(4))[0])
        if binary.read(6) != b'PE\0\0\x64\x86':
            raise ValueError('Нужен установщик Windows x64')
    print(output, file.stat().st_size, flush=True)
    return file


def build(assets, client, python):
    if not python.is_file() or sha(python) != PYTHON_SHA256:
        raise ValueError('Нужен проверенный python-3.14.11-embed-amd64.zip')
    archive, = assets.glob('HoshiroEngine-*-windows-x86_64-rtx.zip')
    version = re.fullmatch(r'HoshiroEngine-(\d+\.\d+\.\d+)-windows-x86_64-rtx.zip', archive.name)[1]
    sig = archive.with_suffix('.zip.sig')
    data = (assets/'install.cmd').read_bytes().partition(b'# HOSHIRO_PYTHON\r\n')[2]
    compile(data, 'release.py', 'exec')
    if not data or sig.stat().st_size != 384 or sha(archive).encode() not in data:
        raise ValueError('Проверьте версию и контрольную сумму ZIP')
    sp.run(['openssl','dgst','-sha256','-verify',client/'hoshiro.pub','-signature',sig,archive],check=True)
    public = client/'windows'/'setup'
    public.mkdir(exist_ok=True, parents=True)
    if HERE != public:
        for name in SOURCES:
            shutil.copyfile(HERE / name, public / name)
    catalog = json.loads((client/'models/catalog.json').read_bytes())
    with tempfile.TemporaryDirectory(dir=assets.parent) as tmp:
        work = Path(tmp)
        for name in ('runner.py','common.nsh','installer.nsi','models.nsi'):
            shutil.copyfile(HERE / name, work / name)
        (work/'release.py').write_bytes(data)
        shutil.copyfile(sig, work/sig.name)
        with zipfile.ZipFile(python) as z:
            if any(not re.fullmatch(r'[A-Za-z0-9._-]+',n) or n in ('.','..') for n in z.namelist()):
                raise ValueError('Изменена структура поставки Python')
            z.extractall(work/'runtime')
        license = (client/'LICENSE-BINARY.txt').read_text(encoding='utf-8')
        (work/'terms.txt').write_text(license.replace('\n','\r\n'),encoding='utf-16')
        artwork(work)
        choices(catalog, work/'catalog.nsh')
        args = ['-DVERSION='+version]
        compile_nsis(work, 'models.nsi', args, 'Models.exe')
        for label in ('Setup', 'Offline'):
            if label == 'Offline':
                try:
                    (work/archive.name).hardlink_to(archive)
                except OSError:
                    shutil.copyfile(archive, work/archive.name)
                args += ['-DOFFLINE']
            name = 'HoshiroEngine-'+version+'-Windows-x64-'+label+'.exe'
            built = compile_nsis(work, 'installer.nsi', [*args,'-DOUTPUT='+name], name)
            if (assets / name).exists():
                raise FileExistsError(name)
            built.rename(assets / name)


if __name__ == '__main__':
    build(*(Path(x).resolve(strict=True) for x in sys.argv[1:]))
