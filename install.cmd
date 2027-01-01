@echo off
rem SPDX-License-Identifier: Apache-2.0
setlocal DisableDelayedExpansion
set "NoDefaultCurrentDirectoryInExePath=1"
set "HOSHIRO_PY=py.exe -3"
%HOSHIRO_PY% -I -B -c "import sys;sys.exit(not (sys.version_info[:2]>= (3,10) and sys.maxsize>2**32 and sys.platform=='win32'))" >nul 2>nul
if not errorlevel 1 goto run
set "HOSHIRO_PY=python.exe"
%HOSHIRO_PY% -I -B -c "import sys;sys.exit(not (sys.version_info[:2]>= (3,10) and sys.maxsize>2**32 and sys.platform=='win32'))" >nul 2>nul
if not errorlevel 1 goto run
echo Install native Python 3.10+ for Windows x64 from https://www.python.org/downloads/windows/
exit /b 1
:run
%HOSHIRO_PY% -I -B -X utf8 -c "import sys;sys.argv.pop(0);INSTALL_SOURCE=open(sys.argv[0],'rb').read().partition(b'# HOSHIRO_PYTHON'+b'\r\n')[2];exec(compile(INSTALL_SOURCE,sys.argv[0],'exec'))" "%~f0" %*
exit /b %errorlevel%
# HOSHIRO_PYTHON
# SPDX-License-Identifier: Apache-2.0
"""Установка и запуск HoshiroEngine для Windows 10/11 x64."""
import argparse
import base64
import ctypes as c
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

VERSION = '0.5.1'
ARCHIVE = 'HoshiroEngine-' + VERSION + '-windows-x86_64-rtx.zip'
BASE = 'https://github.com/HoshiroAi/HoshiroEngine/releases/download/v' + VERSION + '/'
SIZE = 444390449
SHA256 = '5e1924a0d0138efa564af23ef8e2ace1bcd533d1ea1052cd66924fda942de1fa'
KEY = base64.b64decode('UlNBMQAMAAADAAAAgAEAAAAAAAAAAAAAAQABvWtXkUsiX/H8Y19yXY5huXpJ8BEqwReYLMy5ASTJpADp5rDGUpWkOHO9hzeEbISkUFhMhdjCZnfDFDUhjADyoubz7dwaPl02uGmKUEr80P439kSEql+aPItF0MRsEikIFzBJbm9jl7o4k5a+8mMOLtzGywJp2Zr4HBpk9XqiV5jRu0XuR2tSpkYjk5c6aM27+4/B7qpkSAzRCWfHz7BRj8eXtQLrKgqxol0k5C+4955bAnAX23YY97upXG/Z2vlQqDqnRUjKZ1YSPIlnixRk8MoHLxPSxwmMuvjzIMqZqzLhOJB/8H1PIXPGZ2lO5esOXUyvMxKCGjjOefDgqzLDoX5Vbv1cafwIvho2qW6axWkkopSxHZ1pvxhSToy+g2p8MUZ6vSdmLFxGxNJXKBLU/TmBZclLOeCTWyaBR0Sb/Ncxkz4IMT+KQMXFoHCkw1mQIVfPJXvVLxSsXQjj/pf/m70KDy6+bgbxNFUfum4tcNg7Fpj1ShJOIZELSvdpxFuJ',validate=True)
FILES = set(['LICENSE', 'LICENSE-BINARY.txt', 'NOTICE', 'NOTICE-runtime', 'README.md', 'app.js', 'chat_timings.py', 'cublas64_13.dll', 'cublasLt64_13.dll', 'cudart64_13.dll', 'hoshiro-client.zip', 'hoshiro-family-cli.exe', 'hoshiro-mid-cli.exe', 'hoshiro-tokenizer.exe', 'hoshiro.py', 'hoshiro_api.py', 'hoshiro_windows.py', 'index.html', 'mid_transport.py', 'notes.md', 'sbom.json', 'style.css', 'v4.js'])
DEVICES = {'NVIDIA GeForce RTX 3050': '8.6', 'NVIDIA GeForce RTX 3060': '8.6', 'NVIDIA GeForce RTX 3060 Ti': '8.6', 'NVIDIA GeForce RTX 3070': '8.6', 'NVIDIA GeForce RTX 3070 Ti': '8.6', 'NVIDIA GeForce RTX 3080': '8.6', 'NVIDIA GeForce RTX 3080 Ti': '8.6', 'NVIDIA GeForce RTX 3090': '8.6', 'NVIDIA GeForce RTX 3090 Ti': '8.6', 'NVIDIA GeForce RTX 4060': '8.9', 'NVIDIA GeForce RTX 4060 Ti': '8.9', 'NVIDIA GeForce RTX 4070': '8.9', 'NVIDIA GeForce RTX 4070 SUPER': '8.9', 'NVIDIA GeForce RTX 4070 Ti': '8.9', 'NVIDIA GeForce RTX 4070 Ti SUPER': '8.9', 'NVIDIA GeForce RTX 4080': '8.9', 'NVIDIA GeForce RTX 4080 SUPER': '8.9', 'NVIDIA GeForce RTX 4090': '8.9', 'NVIDIA GeForce RTX 4090 D': '8.9', 'NVIDIA GeForce RTX 5050': '12.0', 'NVIDIA GeForce RTX 5060': '12.0', 'NVIDIA GeForce RTX 5060 Ti': '12.0', 'NVIDIA GeForce RTX 5070': '12.0', 'NVIDIA GeForce RTX 5070 Ti': '12.0', 'NVIDIA GeForce RTX 5080': '12.0', 'NVIDIA GeForce RTX 5090': '12.0', 'NVIDIA GeForce RTX 5090 D': '12.0', 'NVIDIA GeForce RTX 5090 D V2': '12.0'}
ROOT = Path(os.environ['LOCALAPPDATA']).resolve()/'HoshiroEngine'
VERSIONS = ROOT/'versions'
STATE = ROOT/'active.json'
START = b'@echo off\r\nrem SPDX-License-Identifier: Apache-2.0\r\nsetlocal DisableDelayedExpansion\r\nset "NoDefaultCurrentDirectoryInExePath=1"\r\nif not exist "%~dp0runtime-3.14.11\\python.exe" goto system_python\r\n"%~dp0runtime-3.14.11\\python.exe" -I -B -X utf8 "%~dp0bootstrap.py" serve %*\r\nexit /b %errorlevel%\r\n:system_python\r\nset "HOSHIRO_PY=py.exe -3"\r\n%HOSHIRO_PY% -I -B -c "import sys;sys.exit(not (sys.version_info[:2]>= (3,10) and sys.maxsize>2**32 and sys.platform==\'win32\'))" >nul 2>nul\r\nif not errorlevel 1 goto run\r\nset "HOSHIRO_PY=python.exe"\r\n%HOSHIRO_PY% -I -B -c "import sys;sys.exit(not (sys.version_info[:2]>= (3,10) and sys.maxsize>2**32 and sys.platform==\'win32\'))" >nul 2>nul\r\nif not errorlevel 1 goto run\r\necho Install native Python 3.10+ for Windows x64 from https://www.python.org/downloads/windows/\r\nexit /b 1\r\n:run\r\n%HOSHIRO_PY% -I -B -X utf8 "%~dp0bootstrap.py" serve %*\r\nexit /b %errorlevel%\r\n'
CLIENT = b'@echo off\r\nrem SPDX-License-Identifier: Apache-2.0\r\nsetlocal DisableDelayedExpansion\r\nset "NoDefaultCurrentDirectoryInExePath=1"\r\nif not exist "%~dp0runtime-3.14.11\\python.exe" goto system_python\r\n"%~dp0runtime-3.14.11\\python.exe" -I -B -X utf8 "%~dp0bootstrap.py" %*\r\nexit /b %errorlevel%\r\n:system_python\r\nset "HOSHIRO_PY=py.exe -3"\r\n%HOSHIRO_PY% -I -B -c "import sys;sys.exit(not (sys.version_info[:2]>= (3,10) and sys.maxsize>2**32 and sys.platform==\'win32\'))" >nul 2>nul\r\nif not errorlevel 1 goto run\r\nset "HOSHIRO_PY=python.exe"\r\n%HOSHIRO_PY% -I -B -c "import sys;sys.exit(not (sys.version_info[:2]>= (3,10) and sys.maxsize>2**32 and sys.platform==\'win32\'))" >nul 2>nul\r\nif not errorlevel 1 goto run\r\necho Install native Python 3.10+ for Windows x64 from https://www.python.org/downloads/windows/\r\nexit /b 1\r\n:run\r\n%HOSHIRO_PY% -I -B -X utf8 "%~dp0bootstrap.py" %*\r\nexit /b %errorlevel%\r\n'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(stream):
    h = hashlib.sha256()
    for block in iter(lambda:stream.read(2**20), b''):
        h.update(block)
    return h.digest()


def verify(value, signature):
    # Проверка RSA-3072 с SHA-256 средствами Windows CNG. Закрытого ключа в поставке нет.
    require(len(value)==32 and len(signature)==384, 'Неверный размер подписи')
    lib = c.WinDLL('bcrypt.dll',winmode=0x800)
    alg, key = c.c_void_p(), c.c_void_p()
    require(not lib.BCryptOpenAlgorithmProvider(c.byref(alg),'RSA',None,0),'Недоступен Windows CNG')
    try:
        require(not lib.BCryptImportKeyPair(alg,None,'RSAPUBLICBLOB',c.byref(key),KEY,len(KEY),0),
                'Windows отклонила открытый ключ')
        info = c.c_wchar_p('SHA256')
        status = lib.BCryptVerifySignature(key,c.byref(info),value,len(value),signature,len(signature),2)
        require(not status,'Недействительная подпись выпуска')
    finally:
        if key.value:
            lib.BCryptDestroyKey(key)
        lib.BCryptCloseAlgorithmProvider(alg,0)


def plain(path,directory=False):
    st = path.lstat()
    require((stat.S_ISDIR if directory else stat.S_ISREG)(st.st_mode) and
            not st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            'Нужен обычный путь без переадресации — '+path.name)
    return path


def version(text):
    require(isinstance(text,str) and re.fullmatch(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)',text),
            'Некорректная версия')
    return text


def validate(folder, target):
    plain(folder,True)
    expected=FILES
    if tuple(map(int,version(target).split('.')))<(0,5,0):
        expected=FILES-{'hoshiro-client.zip','v4.js','hoshiro-family-cli.exe'}
    require({p.name for p in folder.iterdir()} == expected|{'manifest.json','manifest.sig'},
            'Не совпадает состав сборки')
    path = plain(folder/'manifest.json')
    require(path.stat().st_size <= 65536,'Превышен размер манифеста')
    data = path.read_bytes()
    sig = plain(folder/'manifest.sig')
    require(sig.stat().st_size==384,'Повреждена подпись манифеста')
    verify(hashlib.sha256(data).digest(), sig.read_bytes())
    meta = json.loads(data)
    require(meta['schema']==1 and meta['channel']=='stable' and meta['os']=='win32' and
            meta['cpu']=='x86_64' and meta['backend']=='rtx' and meta['architectures']==[86,89,120] and
            meta['version']==version(target) and meta['release_tag']=='v'+target and
            set(meta['files'])==expected, 'Пакет не соответствует выбранной версии Windows')
    for name,row in meta['files'].items():
        file = plain(folder/name)
        with file.open('rb') as f:
            require(os.fstat(f.fileno()).st_size==row['size'] and digest(f).hex()==row['sha256'],
                    'Контрольная сумма не совпала для '+name)
    return meta


def atomic(path, data):
    if os.path.lexists(path):
        plain(path)
    with tempfile.NamedTemporaryFile(dir=ROOT,delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(f.name,path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def state():
    return json.loads(plain(STATE).read_bytes())


def select(current, previous):
    atomic(STATE,json.dumps(dict(current=version(current),previous=previous)).encode())


def download(name,dest):
    cmd = Path(os.environ['SystemRoot'])/'System32/curl.exe'
    require(cmd.is_file(),'Требуется curl.exe из стандартной поставки Windows')
    sp.run([cmd,'-q','--proto','=https','--proto-redir','=https','--connect-timeout','20','-fL',
            '--retry','3','--max-filesize',str(384 if name.endswith('.sig') else SIZE),
            '-o',str(dest),BASE+name],check=True)


def preflight():
    require(sys.getwindowsversion().build>=19045 and platform.machine().lower() in ('amd64','x86_64'),
            'Требуется Windows 10 22H2 или Windows 11 x64')
    smi = Path(os.environ['SystemRoot'])/'System32/nvidia-smi.exe'
    require(smi.is_file(),'Не найден nvidia-smi. Установите драйвер NVIDIA R620 или новее.')
    rows = sp.check_output([smi,'--query-gpu=name,compute_cap,driver_version,memory.total',
            '--format=csv,noheader,nounits'],text=True,timeout=12).strip().splitlines()
    require(len(rows)==1,'В этом выпуске нужна одна видеокарта NVIDIA')
    name,cc,driver,total = map(str.strip,rows[0].split(','))
    require(DEVICES.get(name)==cc and int(driver.split('.')[0])>=620 and int(total)>=7936,
            'Для Windows нужна совместимая GeForce RTX от 8 ГиБ и драйвер R620 или новее.')
    print(name,'SM',cc,'·',total,'МиБ · драйвер',driver)


def unpack(file,folder):
    signature = file.with_name(file.name+'.sig')
    require(file.is_file() and file.stat().st_size==SIZE and signature.is_file() and
            signature.stat().st_size==384,'Нужны ZIP этого выпуска и его подпись .zip.sig рядом')
    with file.open('rb') as f:
        value = digest(f)
        require(value.hex()==SHA256,'Контрольная сумма ZIP не совпала')
        verify(value,signature.read_bytes())
        f.seek(0)
        with zipfile.ZipFile(f) as z:
            names = FILES|{'manifest.json','manifest.sig'}
            require(len(z.infolist())==len(names) and set(z.namelist())==names and
                    sum(e.file_size for e in z.infolist())<1024**3,'Неверный состав ZIP')
            folder.mkdir()
            for item in z.infolist():
                require(not item.is_dir() and item.orig_filename==item.filename,'Недопустимое имя файла')
                with z.open(item) as source, (folder/item.filename).open('xb') as out:
                    shutil.copyfileobj(source,out,2**20)
    return validate(folder,VERSION)


def install(source, *, prepare=None):
    p = argparse.ArgumentParser(prog='install.cmd')
    p.add_argument('--archive',type=Path,help='ZIP с файлом .sig рядом')
    p.add_argument('--check',action='store_true',help='Проверить Windows и видеокарту без установки')
    group = p.add_mutually_exclusive_group()
    group.add_argument('--models',type=Path,help='Папка с проверяемыми GGUF')
    group.add_argument('--no-models',action='store_true',help='Установить только движок')
    args = p.parse_args()
    require(sys.platform=='win32' and sys.maxsize>2**32 and sys.version_info>=(3,10) and
            platform.machine().lower() in ('amd64','x86_64'),'Нужен 64-разрядный Python 3.10+ для Windows')
    if args.check or not (args.archive and args.no_models):
        preflight()
    if args.check:
        return
    if args.archive and args.no_models:
        print('Автономная установка. Проверка драйвера и памяти обязательна перед запуском.')
    print('HoshiroEngine',VERSION,'· Windows x64')
    ROOT.mkdir(exist_ok=True)
    plain(ROOT,True)
    VERSIONS.mkdir(exist_ok=True)
    plain(VERSIONS,True)
    require(shutil.disk_usage(ROOT).free>=2*1024**3,'Для установки требуется 2 ГиБ на диске')
    with (ROOT/'install.lock').open('a+b') as lock, tempfile.TemporaryDirectory(dir=ROOT) as temp:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        if os.path.lexists(STATE):
            current = version(state()['current'])
            require(tuple(map(int,VERSION.split('.'))) >= tuple(map(int,current.split('.'))),
                    'Уже установлена более новая версия. Для возврата используйте hoshiro.cmd rollback.')
        else:
            current = None
            require(not any(os.path.lexists(ROOT/n) for n in ('start.cmd','hoshiro.cmd','bootstrap.py','key.sha256')),
                    'В папке уже есть файлы другой установки. Они оставлены без изменений.')
        pin = ROOT/'key.sha256'
        fingerprint = hashlib.sha256(KEY).hexdigest().encode()
        if current:
            require(plain(pin).read_bytes()==fingerprint,'Смена доверенного ключа запрещена')
        stage = Path(temp)/'runtime'
        archive = args.archive or (Path(temp)/ARCHIVE)
        if not args.archive:
            print('Загрузка Windows ZIP и подписи с GitHub…',flush=True)
            download(ARCHIVE,archive)
            download(ARCHIVE+'.sig',archive.with_name(ARCHIVE+'.sig'))
        print('Проверка SHA-256, подписи и состава файлов…',flush=True)
        meta = unpack(archive,stage)
        dest = VERSIONS/VERSION
        if os.path.lexists(dest):
            require(validate(dest,VERSION)==meta,'Версия уже занята другой сборкой')
        else:
            stage.rename(dest)
        if prepare is not None:
            prepare()
        previous = state().get('previous') if current==VERSION else current
        atomic(pin,fingerprint)
        atomic(ROOT/'bootstrap.py',source)
        atomic(ROOT/'hoshiro.cmd',CLIENT)
        atomic(ROOT/'start.cmd',START)
        select(VERSION,previous)
    print('Установлено в',ROOT)
    print('Запуск из PowerShell  & "$env:LOCALAPPDATA\\HoshiroEngine\\start.cmd"')
    if args.models:
        run(['import',str(args.models)])
    elif not args.no_models:
        run(['setup'])


def run(argv):
    plain(ROOT,True)
    plain(VERSIONS,True)
    require(plain(ROOT/'key.sha256').read_bytes()==hashlib.sha256(KEY).hexdigest().encode(),
            'Не совпадает доверенный ключ')
    active = state()
    selected = version(active['current'])
    if argv==['rollback']:
        target = active.get('previous')
        require(target and target!=selected,'Нет предыдущего выпуска для Windows')
        with (ROOT/'install.lock').open('a+b') as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            require(active==state(),'Версия уже изменилась')
            validate(VERSIONS/version(target),target)
            select(target,selected)
        print('Восстановлена версия',target)
        return
    folder = VERSIONS/selected
    meta = validate(folder,selected)
    sys.dont_write_bytecode = True
    sys.path.insert(0,str(folder))
    import hoshiro_windows
    hoshiro_windows.main(meta,argv)


if __name__ == '__main__':
    try:
        if 'INSTALL_SOURCE' in globals():
            install(INSTALL_SOURCE)
        else:
            run(sys.argv[1:])
    except KeyboardInterrupt:
        raise SystemExit(130)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,zipfile.BadZipFile,EOFError,sp.SubprocessError) as exc:
        sys.exit('HoshiroEngine — '+str(exc))
