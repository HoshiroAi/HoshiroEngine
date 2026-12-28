#!/usr/bin/python3 -I
# SPDX-License-Identifier: Apache-2.0
"""Локальный клиент и установщик HoshiroEngine."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import urllib.request

ROOT=Path.home()/'.local/share/hoshiro'
BIN=Path.home()/'.local/bin/hoshiro'
STORE=Path(os.environ.get('HOSHIRO_MODELS',ROOT/'models')).expanduser().absolute()
HERE=Path(__file__).resolve().parent
MODEL='hoshiro-qwen4-mid'
WEIGHTS=[
 ('Qwen4-35B-A3B-Mid-00001-of-00002.gguf',13968007904,'6f0d5b252a043f52ee75ae1f20a36471b4cdd3ddd053bf1a7e9815b418605869'),
 ('Qwen4-35B-A3B-Mid-00002-of-00002.gguf',15360344256,'bc58fdf89fe61b1cb99a79ec907778730437de24202f5b5c3eb32b51cbb5aa24'),
 ('qwen4-dflash2-q6_k.gguf',335232064,'f265f6b9730911b63b854e4c15de740205300dcce5b8effcab51f0334c33d169')]
INDEX=STORE/'mid.json'
CHANNELS=('stable','beta','nightly')
FILES={'hoshiro.py','hoshiro_api.py','LICENSE','NOTICE','README.md','sbom.json','notes.md'}

LIBS=['libpcre2-8.so.0', 'libcrypto.so.4', 'libstdc++.so.6', 'libgcc_s.so.1', 'libgomp.so.1', 'libggml-base.so.1', 'libggml-cuda.so.1', 'libcudart.so.13', 'libcublas.so.13', 'libcublasLt.so.13']
NATIVE=set(LIBS)|{'runtime','dflash','hoshiro-tokenizer','chat_timings.py','NOTICE-runtime',
                  'index.html','app.js','style.css'}
EXECUTABLES={'hoshiro.py','runtime','dflash','hoshiro-tokenizer'}

class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError('Перенаправление локального запроса запрещено')

def chat(prompt):
    """Минимальный клиент для локального API."""
    data=dict(model=MODEL,messages=[dict(role='user',content=prompt)],temperature=0)
    req=urllib.request.Request('http://127.0.0.1:8080/v1/chat/completions',json.dumps(data).encode(),{'Content-Type':'application/json'})
    with urllib.request.build_opener(urllib.request.ProxyHandler({}),LocalOnly()).open(req,timeout=240) as r:
        return json.load(r)['choices'][0]['message']['content']

def require(ok,msg):
    if not ok: raise ValueError(msg)

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        # Не оставляем в файловом кеше десятки ГиБ после проверки весов.
        weights=path.suffix=='.gguf' and hasattr(os,'posix_fadvise')
        start=0
        for part in iter(lambda:f.read(2**20),b''):
            h.update(part)
            if weights and f.tell()-start>=128*2**20:
                os.posix_fadvise(f.fileno(),start,f.tell()-start,os.POSIX_FADV_DONTNEED)
                start=f.tell()
    return h.hexdigest()

def save(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)

def read(path):
    return json.loads(path.read_bytes())

def version(v):
    require(re.fullmatch(r'[0-9]+\.[0-9]+(?:\.[0-9]+)?',v),'Некорректная версия')
    return tuple(map(int,v.split('.')))

def machine():
    require(sys.platform=='linux','Подготовлена только сборка Linux')
    mem={}
    for line in Path('/proc/meminfo').read_text().splitlines():
        k,v=line.split(':')
        mem[k]=int(v.split()[0])//1024
    gpu=[]
    try:
        s=sp.check_output(['nvidia-smi','--query-gpu=name,compute_cap,driver_version,memory.total,memory.free',
                          '--format=csv,noheader,nounits'],text=True,stderr=sp.DEVNULL,timeout=6)
        for row in s.splitlines():
            name,cc,drv,total,free=map(str.strip,row.split(','))
            gpu.append(dict(name=name,cc=cc,driver=drv,total=int(total),free=int(free)))
    except (OSError,ValueError,sp.SubprocessError):
        gpu=[]
    return dict(os=sys.platform,cpu=platform.machine(),distro=platform.freedesktop_os_release()['PRETTY_NAME'],
                libc=list(platform.libc_ver()),ram=mem['MemAvailable'],free_ram=mem['MemFree'],
                disk=shutil.disk_usage(Path.home()).free//2**20,gpu=gpu,
                installed=(ROOT/'current').resolve().name if (ROOT/'current').exists() else None)

def compatible(info,a):
    require((info['os'],info['cpu'])==(a['os'],a['cpu']),'Нет сборки для этой платформы')
    require(info['libc'][0]=='glibc' and version(info['libc'][1])>=version(a['glibc']),'Требуется более новая glibc')
    if a['backend']=='client':return
    require(a['backend']=='sm86' and len(info['gpu'])==1,'Требуется одна совместимая NVIDIA')
    g=info['gpu'][0]
    require(g['cc']=='8.6' and g['name'] in a['devices'],'Непроверенный GPU')
    require(version(g['driver'])>=version(a['driver']),'Проверьте версию NVIDIA Driver')
    require(g['total']>=12288 and g['free']>=11600,'Недостаточно свободной видеопамяти')
    require(info['ram']>=12288 and info['free_ram']>=7680,'Недостаточно свободной RAM')

def runtime():
    require((HERE/'runtime').is_file(),'В пакете только клиент. Для генерации нужен проверенный runtime.')
    a=read(HERE/'manifest.json')
    require(a['backend']=='sm86','Неизвестный backend')
    compatible(machine(),a)
    sp.run(['openssl','dgst','-sha256','-verify',ROOT/'trusted.pub','-signature',
            HERE/'manifest.sig',HERE/'manifest.json'],check=True,stdout=sp.DEVNULL)
    require(set(a['files'])==FILES|NATIVE,'Неполная сборка')
    for name,meta in a['files'].items():
        f=HERE/name
        require(not f.is_symlink() and sha(f)==meta['sha256'],'Изменён файл '+name)
    return HERE/'runtime'

def select(target):
    # current заменяется одним rename на том же разделе.
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        tmp=Path(td)/'link'
        tmp.symlink_to(target)
        os.replace(tmp,ROOT/'current')

def fetch(url,dest,total,expected):
    require(url.startswith('https://'),'Требуется HTTPS')
    require(not dest.is_symlink(),'Недопустимая ссылка')
    if dest.exists():
        require(sha(dest)==expected,'Существующий файл отличается')
        return
    part=dest.with_name(dest.name+'.part')
    require(not part.is_symlink(),'Недопустимая ссылка')
    offset=part.stat().st_size if part.exists() else 0
    require(offset<=total,'Частичная загрузка больше ожидаемого размера')
    require(shutil.disk_usage(dest.parent).free>=total-offset,'Недостаточно места')
    if offset<total:
        req=urllib.request.Request(url,headers={'Range':f'bytes={offset}-'} if offset else {})
        with urllib.request.urlopen(req,timeout=60) as res:
            require(res.url.startswith('https://'),'Небезопасный переход')
            if res.status==200:
                require(shutil.disk_usage(dest.parent).free+offset>=total,'Недостаточно места')
                offset=0
            else:
                require(res.status==206 and res.headers.get('Content-Range')==f'bytes {offset}-{total-1}/{total}',
                        'Сервер не подтвердил диапазон')
            with part.open('ab' if offset else 'wb') as f:
                for block in iter(lambda:res.read(2**20),b''):
                    require(f.tell()+len(block)<=total,'Размер загрузки превышен')
                    f.write(block)
    require(part.stat().st_size==total,'Загрузка прервана, повторите команду')
    if sha(part)!=expected:
        part.unlink()
        raise ValueError('Не совпала SHA-256')
    os.replace(part,dest)

def install(source,key,channel):
    ROOT.mkdir(parents=True,exist_ok=True)
    BIN.parent.mkdir(parents=True,exist_ok=True)
    require(not os.path.lexists(BIN) or (BIN.is_symlink() and BIN.readlink()==ROOT/'current/hoshiro.py'),
            'В PATH уже есть другой файл hoshiro')
    pinned=ROOT/'trusted.pub'
    if pinned.exists():
        require(not key or sha(pinned)==sha(key),'Смена доверенного ключа запрещена')
        key=pinned
    require(key and key.is_file(),'Для первой установки требуется доверенный открытый ключ --key')
    online=source.startswith('https://')
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        tmp=Path(td)
        for name in ['manifest.json','manifest.sig']:
            if online:
                with urllib.request.urlopen(source.rstrip('/')+'/'+name,timeout=30) as f:
                    require(f.url.startswith('https://'),'Небезопасный переход')
                    data=f.read(65537)
            else:data=(Path(source)/name).read_bytes()
            require(len(data)<=65536,'Превышен размер манифеста')
            (tmp/name).write_bytes(data)
        manifest=tmp/'manifest.json'
        check=sp.run(['openssl','dgst','-sha256','-verify',str(key),'-signature',str(tmp/'manifest.sig'),str(manifest)],
                     stdout=sp.DEVNULL,stderr=sp.DEVNULL)
        require(check.returncode==0,'Подпись релиза недействительна')
        a=read(manifest)
        require(a['schema']==1 and a['channel']==channel,'Не тот канал или версия формата')
        v=a['version']
        version(v)
        compatible(machine(),a)
        files=a['files']
        require(set(files)==(FILES if a['backend']=='client' else FILES|NATIVE),'Неожиданный состав пакета')
        archive='hoshiro.tar.gz'
        size=sum(z['size'] for z in files.values())
        require(shutil.disk_usage(ROOT).free>=size+a['size']+1048576,'Недостаточно места')
        package=tmp/archive if online else Path(source)/archive
        if online:fetch(source.rstrip('/')+'/'+archive,package,a['size'],a['sha256'])
        require(package.stat().st_size==a['size'] and sha(package)==a['sha256'],'Повреждён архив')
        stage=tmp/'stage'
        stage.mkdir()
        with tarfile.open(package,'r:gz') as tar:
            for item in tar:
                require(item.name in files and item.isfile() and item.size==files[item.name]['size'],'Недопустимый файл')
                dest=stage/item.name
                with dest.open('xb') as f:shutil.copyfileobj(tar.extractfile(item),f)
                if item.name in EXECUTABLES:dest.chmod(0o755)
        def verify(folder):
            for name,meta in files.items():
                p=folder/name
                require(not p.is_symlink() and sha(p)==meta['sha256'],'Не совпадает состав релиза')
        verify(stage)
        shutil.copyfile(manifest,stage/'manifest.json')
        shutil.copyfile(tmp/'manifest.sig',stage/'manifest.sig')
        releases=ROOT/'versions'
        releases.mkdir(exist_ok=True)
        dst=releases/(channel+'-'+v)
        current=ROOT/'current'
        if current.exists():
            old=read(current/'manifest.json')
            require(version(v)>=version(old['version']),'Понижение версии возможно только через rollback')
        if dst.exists():
            require(sha(dst/'manifest.json')==sha(manifest),'Подмена версии')
            verify(dst)
        else:stage.rename(dst)
        if not pinned.exists():save(pinned,key.read_bytes())
        if current.exists() and current.resolve()!=dst:save(ROOT/'previous',current.resolve().name.encode())
        if not BIN.is_symlink():BIN.symlink_to(ROOT/'current/hoshiro.py')
        select(dst)
        print('Установлено',v,a['backend'],BIN)
        if str(BIN.parent) not in os.get_exec_path():print('Добавьте ~/.local/bin в PATH или используйте полный путь')

def register(folder):
    paths=[]
    for name,size,digest in WEIGHTS:
        f=folder/name
        if not f.exists():
            # Префикс издателя не определяет формат. Проверяем размер и полный SHA-256.
            candidates=[v for v in folder.glob('*'+name) if v.is_file() and v.stat().st_size==size]
            require(len(candidates)==1,'Укажите каталог с одной подходящей частью '+name)
            f=candidates[0]
        f=f.resolve(strict=True)
        require(f.is_file() and f.stat().st_size==size,'Неверный размер '+name)
        with f.open('rb') as stream:require(stream.read(4)==b'GGUF','Требуется GGUF')
        require(sha(f)==digest,'Неподдерживаемые веса '+name)
        paths.append(str(f))
    STORE.mkdir(parents=True,exist_ok=True)
    save(INDEX,json.dumps(paths).encode())

def paths_checked():
    require(INDEX.is_file(),'Сначала импортируйте модель')
    paths=read(INDEX)
    require(isinstance(paths,list) and len(paths)==len(WEIGHTS),'Повреждена регистрация модели')
    for path,(_,size,digest) in zip(paths,WEIGHTS):
        f=Path(path)
        require(f.is_absolute() and f.is_file() and f.stat().st_size==size and sha(f)==digest,
                'Изменены файлы модели. Проверьте весовые файлы и повторите импорт.')
    return paths

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument('--version',action='version',version=read(HERE/'manifest.json')['version'] if HERE.parent==ROOT/'versions' else 'dev')
    sub=p.add_subparsers(dest='cmd',required=True)
    for name in ['install','update']:
        c=sub.add_parser(name)
        c.add_argument('source')
        c.add_argument('--key',type=Path)
        c.add_argument('--channel',choices=CHANNELS,default='beta')
    for name in ('rollback','uninstall','doctor','models','serve'):sub.add_parser(name)
    sub.add_parser('import').add_argument('folder',type=Path)
    sub.add_parser('remove').add_argument('model',choices=[MODEL])
    c=sub.add_parser('pull')
    c.add_argument('model',choices=[MODEL])
    c.add_argument('--from-url',required=True)
    c=sub.add_parser('run')
    c.add_argument('model',choices=[MODEL])
    c.add_argument('prompt',nargs='?')
    a=p.parse_args()
    if a.cmd in ('install','update'):install(a.source,a.key,a.channel)
    elif a.cmd=='rollback':
        prev=ROOT/'versions'/(ROOT/'previous').read_text()
        require(prev.parent==ROOT/'versions' and prev.is_dir() and not prev.is_symlink(),'Нет предыдущей версии')
        install_rollback(prev)
    elif a.cmd=='uninstall':
        require(BIN.is_symlink() and BIN.readlink()==ROOT/'current/hoshiro.py','Неизвестная установка')
        BIN.unlink()
        (ROOT/'current').unlink(missing_ok=True)
        (ROOT/'previous').unlink(missing_ok=True)
        for folder in (ROOT/'versions').iterdir():
            if folder.is_symlink() or not re.fullmatch(r'(stable|beta|nightly)-[0-9.]+',folder.name):continue
            if not (folder/'manifest.json').is_file():continue
            if sp.run(['openssl','dgst','-sha256','-verify',ROOT/'trusted.pub','-signature',
                       folder/'manifest.sig',folder/'manifest.json'],capture_output=True).returncode:continue
            for name in (FILES|NATIVE).intersection(read(folder/'manifest.json')['files'])|{'manifest.json','manifest.sig'}:
                (folder/name).unlink(missing_ok=True)
            if not any(folder.iterdir()):folder.rmdir()
    elif a.cmd=='doctor':
        print(json.dumps(machine(),ensure_ascii=False,indent=2))
        print(MODEL,'зарегистрирована' if INDEX.exists() else 'не импортирована')
        runtime()
        paths_checked()
        print('Доступен локальный runtime')
    elif a.cmd=='models':print(MODEL if INDEX.exists() else 'Нет установленных моделей')
    elif a.cmd=='import':register(a.folder)
    elif a.cmd=='remove':
        INDEX.unlink(missing_ok=True)
        print('Регистрация удалена. Файлы весов сохранены.')
    elif a.cmd=='pull':
        STORE.mkdir(parents=True,exist_ok=True)
        need=sum(size for name,size,_ in WEIGHTS if not (STORE/name).exists())
        partial=sum(min(size,(STORE/(name+'.part')).stat().st_size) for name,size,_ in WEIGHTS
                    if not (STORE/name).exists() and (STORE/(name+'.part')).is_file())
        require(shutil.disk_usage(STORE).free>=need-partial,'Недостаточно места для всех частей модели')
        for name,size,digest in WEIGHTS:fetch(a.from_url.rstrip('/')+'/'+name,STORE/name,size,digest)
        register(STORE)
    elif a.cmd=='serve':
        binary=runtime()
        paths=paths_checked()
        os.execvp('systemd-run',['systemd-run','--user','--scope','--collect','--quiet',
                  '-p','MemoryHigh=3840M','-p','MemoryMax=4096M','-p','MemorySwapMax=0',
                  str(binary),'serve','--host','127.0.0.1',*paths])
    elif a.cmd=='run':
        print(chat(a.prompt or input('> ')))

def install_rollback(prev):
    a=read(prev/'manifest.json')
    compatible(machine(),a)
    sp.run(['openssl','dgst','-sha256','-verify',ROOT/'trusted.pub','-signature',prev/'manifest.sig',prev/'manifest.json'],check=True)
    for name,meta in a['files'].items():
        require(not (prev/name).is_symlink() and sha(prev/name)==meta['sha256'],'Повреждена предыдущая версия')
    select(prev)
    (ROOT/'previous').unlink()

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,tarfile.TarError,sp.SubprocessError) as e:
        sys.exit('Hoshiro: '+str(e))
