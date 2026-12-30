#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Автономный установщик. Один файл для загрузки из GitHub и установки с диска.
set -eu
if [ ! -x /usr/bin/python3 ]; then
    echo 'Для установки требуется /usr/bin/python3 версии 3.10 или новее.' >&2
    exit 1
fi
# Сценарий Python занимает stdin, а ответы пользователя читаем отдельно.
exec /usr/bin/python3 -I - "$@" 3<&0 <<'PY'
import argparse
import fcntl
import hashlib
import http.client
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
import urllib.parse
import urllib.request

TAG = 'v0.4.13'
NAME = 'HoshiroEngine-0.4.13-linux-x86_64-rtx'
BASE = 'https://github.com/HoshiroAi/HoshiroEngine/releases/download/' + TAG
SHA256 = '0a7d46598c14179cb7c6d2ec26f3692802c62cff376514df5891ebb0e5d7ef4c'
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


def check_wsl():
    # Сервер непрерывно использует NVML. Часть драйверов WSL2 не умеет
    # перечислять активные процессы. Проверяем это до загрузки пакета и весов.
    if 'microsoft' not in platform.release().lower():
        return
    import ctypes as c
    require('wsl2' in platform.release().lower(), 'Для локальной установки требуется WSL2.')
    require(Path('/proc/pressure/memory').is_file(), 'В ядре WSL2 нет статистики давления памяти.')
    nv = c.CDLL('libnvidia-ml.so.1')
    gpu = c.c_void_p()
    require(nv.nvmlInit_v2() == 0, 'Не удалось запустить NVML в WSL2.')
    try:
        require(nv.nvmlDeviceGetHandleByIndex_v2(0, c.byref(gpu)) == 0, 'GPU недоступен в WSL2.')
        count = c.c_uint(0)
        query = getattr(nv, 'nvmlDeviceGetComputeRunningProcesses_v3', None)
        # NVML_ERROR_INSUFFICIENT_SIZE при пустом буфере означает, что есть процессы.
        require(query and query(gpu, c.byref(count), None) in (0, 7),
                'Драйвер WSL2 не передаёт список процессов GPU. Используйте install.cmd в Windows.')
        require(nv.nvmlDeviceGetTemperature(gpu, 0, c.byref(c.c_uint())) == 0 and
                nv.nvmlDeviceGetMemoryInfo(gpu, c.create_string_buffer(24)) == 0,
                'Нет показаний температуры или памяти GPU в WSL2. Используйте install.cmd в Windows.')
    finally:
        nv.nvmlShutdown()


def preflight(online, strict=False):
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
    info, meta = machine(), rtx_metadata()
    report = plan_report(info, meta)
    describe(report)
    if not report['eligible']:
        if strict:
            raise ValueError('Сейчас запуск невозможен.')
        install_profile(info, meta)
        print('Установка возможна. Перед запуском освободите память и проверьте hoshiro plan.')
    check_wsl()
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


# Начало общего кода подключения весов
STORE=Path(os.environ.get('HOSHIRO_MODELS',ROOT/'models')).expanduser().absolute()
WEIGHTS=[
 ('Qwen4-35B-A3B-Mid-00001-of-00002.gguf',13968007904,'6f0d5b252a043f52ee75ae1f20a36471b4cdd3ddd053bf1a7e9815b418605869'),
 ('Qwen4-35B-A3B-Mid-00002-of-00002.gguf',15360344256,'bc58fdf89fe61b1cb99a79ec907778730437de24202f5b5c3eb32b51cbb5aa24'),
 ('qwen4-dflash2-q6_k.gguf',335232064,'f265f6b9730911b63b854e4c15de740205300dcce5b8effcab51f0334c33d169')]
INDEX=STORE/'mid.json'

def release_pages(f,offset=0,length=0):
    # Только уже прочитанные страницы конкретного файла. На ФС без
    # поддержки подсказки всё равно выполняем полную проверку хеша.
    if hasattr(os,'posix_fadvise'):
        try:
            os.posix_fadvise(f.fileno(),offset,length,os.POSIX_FADV_DONTNEED)
        except OSError:
            pass

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        # Не оставляем в файловом кеше десятки ГиБ после проверки весов.
        weights=path.name.endswith(('.gguf','.gguf.part')) or path.stat().st_size>=128*2**20
        start=0
        for part in iter(lambda:f.read(2**20),b''):
            h.update(part)
            if weights and f.tell()-start>=128*2**20:
                release_pages(f,start,f.tell()-start)
                start=f.tell()
        if weights or '.so.' in path.name or path.name=='hoshiro.tar.gz':
            release_pages(f,start)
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
    if sys.platform=='win32':
        import hoshiro_windows
        return hoshiro_windows.machine()
    require(sys.platform=='linux','Подготовлена только сборка Linux')
    mem={}
    for line in Path('/proc/meminfo').read_text().splitlines():
        k,v=line.split(':')
        mem[k]=int(v.split()[0])//1024
    gpu=[]
    error=None
    try:
        s=sp.check_output(['nvidia-smi','--query-gpu=name,compute_cap,driver_version,memory.total,memory.free',
                          '--format=csv,noheader,nounits'],text=True,stderr=sp.DEVNULL,timeout=6)
        for row in s.splitlines():
            name,cc,drv,total,free=map(str.strip,row.split(','))
            gpu.append(dict(name=name,cc=cc,driver=drv,total=int(total),free=int(free)))
    except (OSError,ValueError,sp.SubprocessError) as exc:
        error='Не удалось прочитать данные nvidia-smi ('+type(exc).__name__+')'
        gpu=[]
    return dict(os=sys.platform,cpu=platform.machine(),distro=platform.freedesktop_os_release()['PRETTY_NAME'],
                libc=list(platform.libc_ver()),ram=mem['MemAvailable'],free_ram=mem['MemFree'],
                total_ram=mem['MemTotal'],swap_total=mem['SwapTotal'],swap_free=mem['SwapFree'],
                gpu_error=error,
                disk=shutil.disk_usage(Path.home()).free//2**20,gpu=gpu,
                installed=(ROOT/'current').resolve().name if (ROOT/'current').exists() else None)

MID_POLICY='mid-sm86-v2'
RTX_POLICY='mid-rtx-v1'
# Возможности определяет подписанный комплект. Ранее выпущенное ядро
# не умеет сохранять журнал DFlash2 при размере кеша больше 203.
MID_MAX_SLOTS={'mid-sm86-v1':203,MID_POLICY:256,RTX_POLICY:256}
MID_CARDS={
    'NVIDIA GeForce RTX '+model:sizes for model,sizes in {
        '3050':(6,8), '3060':(8,12), '3060 Ti':(8,), '3070':(8,), '3070 Ti':(8,),
        '3080':(10,12), '3080 Ti':(12,), '3090':(24,), '3090 Ti':(24,),
    }.items()
}

def mid_metadata():
    # Предварительный расчёт до установки. Для запуска действует манифест пакета.
    return dict(os='linux',cpu='x86_64',glibc='2.38',backend='sm86',driver='620.85.02',
                devices=list(MID_CARDS),memory_policy=MID_POLICY)

# Семейство и доступный бюджет определяются независимо. Ни одна запись
# в каталоге не считается измерением на реальной карте.
RTX_CARDS={name:('8.6',sizes) for name,sizes in MID_CARDS.items()}
for cc,models in [
    ('8.9',{'4060':(8,), '4060 Ti':(8,16), '4070':(12,), '4070 SUPER':(12,),
            '4070 Ti':(12,), '4070 Ti SUPER':(16,), '4080':(16,), '4080 SUPER':(16,),
            '4090':(24,), '4090 D':(24,)}),
    ('12.0',{'5050':(8,), '5060':(8,), '5060 Ti':(8,16),'5070':(12,),
             '5070 Ti':(16,), '5080':(16,), '5090':(32,), '5090 D':(32,), '5090 D V2':(24,)})]:
    RTX_CARDS.update({'NVIDIA GeForce RTX '+model:(cc,sizes) for model,sizes in models.items()})

def rtx_metadata(system='linux'):
    require(system in ('linux','win32'),'Неизвестная платформа выпуска')
    fields=dict(os=system,cpu='x86_64',backend='rtx',devices=sorted(RTX_CARDS),
                architectures=[86,89,120],memory_policy=RTX_POLICY)
    if system=='linux':fields.update(glibc='2.38',driver='620.85.02')
    else:fields.update(windows_build=19045,driver='620.00')
    return fields

def mid_limits(slots):
    """МиБ. Эталон 190 слотов, 7885 МиБ кодов на GPU и 2739 МиБ в RAM."""
    require(type(slots) is int and 32<=slots<=256,'Число слотов вне диапазона ядра')
    # Один дополнительный слот в каждом из 40 слоёв занимает 41,5 МиБ.
    # Считаем в половинах МиБ, округляем вверх только на границе лимита.
    gpu_half=83*slots
    host_half=83*(256-slots)
    guard=3123+(gpu_half+1)//2
    # Даже без кодов в RAM оставляем запас на загрузчик, CUDA и сервер.
    maximum=max(2048,((1357+(host_half+1)//2+127)//128)*128)
    return dict(slots=slots,context=4096,dflash=True,expert_gpu_mib=gpu_half/2,
                pinned_mib=host_half/2,vram_limit_mib=guard,min_vram_free_mib=guard+592,
                high_mib=maximum-256,max_mib=maximum,min_available_mib=maximum+8192,
                min_free_mib=maximum+3584,swap_max_mib=0)

def mid_plan(info,slots=None,policy=MID_POLICY):
    """Выбираем максимальный кеш при сохранении запаса на рабочий стол и RAM."""
    require(len(info['gpu'])==1,info.get('gpu_error') or 'Требуется одна совместимая NVIDIA')
    g=info['gpu'][0]
    if policy==RTX_POLICY:
        cc,sizes=RTX_CARDS.get(g['name'],(None,()))
        require(sizes and cc==g['cc'],'Нужна поддерживаемая настольная GeForce RTX 30, 40 или 50')
    else:
        sizes=MID_CARDS.get(g['name'],())
        require(sizes and g['cc']=='8.6','Нужна настольная RTX 30 с SM86')
    total,free=g['total'],g['free']
    require(0<=free<=total,'Противоречивые показания VRAM')
    require(any(0<=size*1024-total<=256 for size in sizes),'Неизвестный объём VRAM для этой карты')
    # При системном резерве ядра MemAvailable иногда меньше MemFree.
    require(all(0<=info[k]<=info['total_ram'] for k in ('ram','free_ram')),
            'Противоречивые показания RAM')
    # Две независимые границы. Не вычитаем занятый рабочим столом объём дважды.
    # В WDDM текущий бюджет CUDA зависит и от памяти диспетчера окон.
    # Учитываем ещё 512 МиБ до создания контекста, затем ядро сверяет фактический остаток.
    extra=512 if info.get('os')=='win32' else 0
    budget=min(total-1280,free-592)-extra
    require(policy in MID_MAX_SLOTS,'Неизвестный профиль памяти')
    ceiling=min(MID_MAX_SLOTS[policy],(budget-3123)*2//83)
    require(ceiling>=32,'Недостаточно VRAM даже для минимального кеша из 32 слотов')
    plan=mid_limits(ceiling if slots is None else slots)
    if extra:
        plan['min_vram_free_mib']+=extra
        plan['swap_max_mib']=None
    require(plan['slots']<=ceiling,'Свободная VRAM изменилась. Повторите запуск')
    # Меньший кеш увеличивает закреплённую RAM. При дефиците RAM это не выход.
    plan.update(vram_budget_mib=budget,reference=(not extra and g['name']=='NVIDIA GeForce RTX 3060'
                and total==12288 and plan['slots']==190))
    return plan

def check_ram(info,plan):
    for field,key,label in [('ram','min_available_mib','доступной'),('free_ram','min_free_mib','свободной')]:
        missing=plan[key]-info[field]
        require(missing<=0,f'Не хватает {missing} МиБ {label} RAM. Требуется {plan[key]} МиБ')

def compatible(info,a,slots=None):
    require((info['os'],info['cpu'])==(a['os'],a['cpu']),'Нет сборки для этой платформы')
    if info.get('os')=='win32':
        require(a.get('backend')=='rtx' and info['windows_build']>=a['windows_build'],
                'Нужна Windows 10 22H2 или Windows 11 x64')
    else:
        require(info['libc'][0]=='glibc' and version(info['libc'][1])>=version(a['glibc']),'Требуется более новая glibc')
    if a['backend']=='client':return
    require(a['backend'] in ('sm86','rtx') and len(info['gpu'])==1,
            info.get('gpu_error') or 'Требуется одна совместимая NVIDIA')
    g=info['gpu'][0]
    if a['backend']=='rtx':
        require(a.get('memory_policy')==RTX_POLICY and g['name'] in a['devices'] and
                g['cc'] in ('8.6','8.9','12.0') and int(g['cc'].replace('.','')) in a['architectures'],
                'Нет CUDA-ядер для этой видеокарты')
    else:
        require(g['cc']=='8.6' and g['name'] in a['devices'],'Непроверенный GPU')
    require(version(g['driver'])>=version(a['driver']),'Проверьте версию NVIDIA Driver')
    if 'memory_policy' in a:
        plan=mid_plan(info,slots,a['memory_policy'])
        check_ram(info,plan)
        return plan
    require(g['total']>=12288 and g['free']>=11600,'Недостаточно свободной видеопамяти')
    require(info['ram']>=12288 and info['free_ram']>=7680,'Недостаточно свободной RAM')
    return mid_limits(190)

def install_profile(info,meta):
    # Установка не загружает модель. Проверяем, что на этой машине вообще
    # возможен запуск. Живые лимиты остаются обязательными для plan и serve.
    if meta.get('memory_policy') not in (MID_POLICY,RTX_POLICY):
        return compatible(info,meta)
    capacity=dict(info,ram=info['total_ram'],free_ram=info['total_ram'],
                  gpu=[dict(g,free=g['total']) for g in info['gpu']])
    return compatible(capacity,meta)

def plan_report(info,meta):
    report=dict(machine=info,profile=None,reason=None,eligible=False)
    try:
        if meta.get('memory_policy') in MID_MAX_SLOTS:
            report['profile']=mid_plan(info,policy=meta['memory_policy'])
        plan=compatible(info,meta)
        require(plan is not None,'В этой сборке нет вычислительного ядра')
        report.update(profile=plan,eligible=True)
    except ValueError as exc:
        report['reason']=str(exc)
    return report

def describe(report):
    info=report['machine']
    for g in info['gpu']:
        print(f"{g['name']}, SM {g['cc']}, драйвер {g['driver']}, VRAM свободно {g['free']} из {g['total']} МиБ")
    print(f"RAM {info['total_ram']} МиБ, доступно {info['ram']}, свободно {info['free_ram']} МиБ")
    if info['os']=='win32':
        print(f"Резерв выделения памяти Windows {info['commit_free']} МиБ")
    else:
        print(f"Swap занят {info['swap_total']-info['swap_free']} из {info['swap_total']} МиБ")
    p=report['profile']
    if p:
        print(f"Qwen4 Mid + DFlash2, контекст {p['context']}, слотов на слой {p['slots']}")
        print(f"Коды экспертов на GPU {p['expert_gpu_mib']:g} МиБ, в RAM {p['pinned_mib']:g} МиБ")
        if p['slots']==256:
            print('Все 256 экспертов каждого слоя помещаются на GPU. Обмен кодами с RAM отключён.')
        if info.get('os')=='win32':
            print(f"Расчётное размещение до {p['vram_limit_mib']} МиБ VRAM и {p['max_mib']} МиБ RAM. Подкачкой управляет Windows.")
        else:
            print(f"Лимиты процесса: VRAM {p['vram_limit_mib']} МиБ, RAM {p['max_mib']} МиБ, swap 0")
        if not p.get('reference',True):
            print('Расчётный профиль. На этой конфигурации требуется аппаратная проверка.')
        print(f"Для старта свободно VRAM от {p['min_vram_free_mib']} МиБ, RAM доступно от "
              f"{p['min_available_mib']} МиБ, свободно от {p['min_free_mib']} МиБ")
    print(report['reason'] or 'Проверка памяти пройдена. Перед запуском ресурсы проверяются повторно.')

class SecureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        require(newurl.startswith('https://'),'Перенаправление за пределы HTTPS')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def open_https(req,timeout):
    return urllib.request.build_opener(SecureRedirect()).open(req,timeout=timeout)

def catalog(url):
    with open_https(urllib.request.Request(url),timeout=30) as res:
        body=res.read(2**20+1)
        require(res.status==200 and len(body)<=2**20,'Неверный ответ каталога Hugging Face')
    return json.loads(body)

def model_sources():
    # Идентификатор репозитория не зависит от названия. Берём только
    # проверенную ревизию и сопоставляем файлы по размеру и полному SHA-256.
    hub='https://huggingface.co/'
    revision='b87e3f82263b3d333f1bf9f017223cea60b38db1'
    models=catalog(hub+'api/models?author=YourHighnessLA&search=Qwen4-35B-A3B-Mid&full=true')
    matches=[m['id'] for m in models if m.get('_id')=='6b1d52d75b9fb3c9ec536660']
    require(len(matches)==1 and re.fullmatch(r'YourHighnessLA/[\w.-]+',matches[0]),
            'Источник Mid не найден. Можно подключить локальные файлы.')
    repo=matches[0]
    data=catalog(hub+'api/models/'+repo+'/revision/'+revision+'?blobs=true')
    require(data['sha']==revision,'Изменилась ревизия модели')
    urls={}
    for name,size,digest in WEIGHTS:
        files=[f['rfilename'] for f in data['siblings']
               if f.get('size')==size and f.get('lfs',{}).get('sha256')==digest]
        require(len(files)==1 and re.fullmatch(r'[\w.-]+\.gguf',files[0]),
                'В каталоге отсутствует проверенный файл '+name)
        urls[name]=hub+repo+'/resolve/'+revision+'/'+urllib.parse.quote(files[0])
    return urls

def fetch(url,dest,total,expected):
    require(url is None or url.startswith('https://'),'Требуется HTTPS')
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
        require(url is not None,'Файл докачки изменился, повторите команду')
        req=urllib.request.Request(url,headers={'Range':f'bytes={offset}-'} if offset else {})
        with open_https(req,timeout=60) as res:
            require(res.url.startswith('https://'),'Небезопасный переход')
            if res.status==200:
                require(shutil.disk_usage(dest.parent).free+offset>=total,'Недостаточно места')
                offset=0
            else:
                require(res.status==206 and res.headers.get('Content-Range')==f'bytes {offset}-{total-1}/{total}',
                        'Сервер не подтвердил диапазон')
            with part.open('ab' if offset else 'wb') as f:
                try:
                    last=offset
                    for block in iter(lambda:res.read(2**20),b''):
                        require(f.tell()+len(block)<=total,'Размер загрузки превышен')
                        f.write(block)
                        if f.tell()-last>=256*2**20 or f.tell()==total:
                            print(f'{dest.name}  {f.tell()/total:.1%}',flush=True)
                            last=f.tell()
                except http.client.IncompleteRead as exc:
                    raise ValueError('Загрузка прервана, повторите команду для продолжения') from exc
    require(part.stat().st_size==total,'Загрузка прервана, повторите команду')
    if sha(part)!=expected:
        part.unlink()
        raise ValueError('Не совпала SHA-256')
    os.replace(part,dest)

def verify_weight(f,row):
    name,size,digest=row
    require(f.is_file(),'Файл не найден. Нужен '+name)
    actual=f.stat().st_size
    require(actual==size,f'{name} — размер {actual} байт, ожидается {size}. Проверьте полноту загрузки.')
    with f.open('rb') as stream:
        require(stream.read(4)==b'GGUF',f'{name} — неверный заголовок GGUF.')
    print('Проверяю SHA-256',name,flush=True)
    require(sha(f)==digest,f'{name} — не совпадает SHA-256. Файл повреждён или это другая версия.')
    return f.resolve(strict=True)

def selected_weights(answer,rows):
    value=answer.strip()
    if len(value)>=2 and value[0] in ('"',"'") and value[-1]==value[0]:
        value=value[1:-1]
    require(value,'Путь не указан.')
    path=Path(value).expanduser()
    paths={}
    if path.is_file():
        matches=[row for row in rows if path.stat().st_size==row[1]]
        require(len(matches)==1,'Размер указанного файла не соответствует выбранной модели.')
        row=matches[0]
        paths[row[0]]=verify_weight(path,row)
        path=path.parent
    require(path.is_dir(),'Папка или файл не найдены.')
    for row in rows:
        name,size,_=row
        if name in paths:continue
        candidates=sorted(f for f in path.glob('*'+name) if f.is_file())
        if not candidates:
            candidates=sorted(f for f in path.glob('*.gguf') if f.is_file() and f.stat().st_size==size)
        require(candidates,'В папке отсутствует '+name)
        if len(candidates)>1:
            candidates=[f for f in candidates if f.stat().st_size==size]
            require(len(candidates)==1,'Укажите точный файл '+name)
        paths[name]=verify_weight(candidates[0],row)
    return paths

def local_weights(rows):
    home=Path.home()
    folders=[STORE,home/'models',home/'Downloads',home/'Downloads/models']
    # Только каталоги моделей на первом уровне, без обхода всего диска.
    folders.extend(p/'models' for p in sorted(home.iterdir()) if not p.name.startswith('.')
                   and not p.is_symlink() and p.is_dir())
    hf=Path(os.environ.get('HF_HOME',home/'.cache/huggingface')).expanduser()
    cache=Path(os.environ.get('HF_HUB_CACHE',hf/'hub')).expanduser()
    hubs=sorted(cache.glob('models--*--*Qwen4-35B-A3B-Mid'))
    try:previous=read(INDEX) if INDEX.is_file() else []
    except ValueError:previous=[]
    if not isinstance(previous,list):previous=[]
    paths={}
    for row in rows:
        name,size,digest=row
        i=WEIGHTS.index(row)
        candidates=[]
        if i<len(previous) and isinstance(previous[i],str) and Path(previous[i]).is_absolute():
            candidates.append(Path(previous[i]))
        for folder in dict.fromkeys(folders):
            if folder.is_dir():
                candidates.extend(sorted(folder.glob('*'+name)))
        candidates.extend(repo/'blobs'/digest for repo in hubs)
        seen=set()
        for item in candidates:
            if not item.is_file() or item.stat().st_size!=size:continue
            f=item.resolve()
            if f in seen:continue
            seen.add(f)
            try:paths[name]=verify_weight(f,row)
            except (OSError,ValueError) as exc:
                print('Пропускаю файл.',exc)
                continue
            break
    return paths

def format_size(n):
    if n>=10**9:return f'{n/1e9:.2f} ГБ'.replace('.',',')
    if n>=10**6:return f'{n/1e6:.2f} МБ'.replace('.',',')
    return f'{n} байт'

def acquire_weights(rows,base=None,offline=False):
    paths=local_weights(rows)
    missing=[row for row in rows if row[0] not in paths]
    if not missing:return paths
    require(not offline,'Не найдены проверенные файлы — '+', '.join(row[0] for row in missing))
    need=0
    for name,size,_ in missing:
        dest,part=STORE/name,STORE/(name+'.part')
        require(not os.path.lexists(dest),'Существующий файл не прошёл проверку, сохранён '+name)
        require(not part.is_symlink() and (not part.exists() or part.is_file()),
                'Неверный файл докачки '+name)
        offset=part.stat().st_size if part.exists() else 0
        require(offset<=size,'Частичная загрузка больше ожидаемого размера')
        need+=size-offset
    require(shutil.disk_usage(STORE).free>=need,'Недостаточно места для всех частей модели')
    print(f'Осталось загрузить {format_size(need)}. Прерванную загрузку можно продолжить.',flush=True)
    if base:
        require(base.startswith('https://'),'Требуется HTTPS')
        urls={name:base.rstrip('/')+'/'+name for name,_,_ in missing}
    elif need:
        urls=model_sources()
    else:
        # Файлы уже целиком на диске. Остаётся проверить их после прерывания.
        urls={name:None for name,_,_ in missing}
    for name,size,digest in missing:
        print('Загружаю и проверяю',name,flush=True)
        fetch(urls[name],STORE/name,size,digest)
        f=(STORE/name).resolve(strict=True)
        with f.open('rb') as stream:require(stream.read(4)==b'GGUF','Неверный заголовок '+name)
        paths[name]=f
    return paths

def weight_step(ask,step,total,title,rows):
    volume=sum(row[1] for row in rows)
    size=format_size(volume)
    prompt='папке с двумя частями или к одной из них' if len(rows)>1 else 'файлу GGUF или к папке'
    while True:
        print(f'\nШаг {step} из {total}. {title} ({size})')
        print('  1. Скачать с Hugging Face только недостающие файлы')
        print('  2. Указать путь к '+prompt)
        print('  3. Найти на этом ПК без скачивания')
        print('  0. Отложить подключение модели')
        choice=ask('Ваш выбор [1/2/3/0] ').strip()
        if choice=='0':return None
        try:
            if choice=='2':
                paths=selected_weights(ask('Путь к '+prompt+' > '),rows)
            elif choice in ('1','3'):
                paths=acquire_weights(rows,offline=choice=='3')
            else:
                print('Введите номер варианта.')
                continue
            print(title+' — проверка пройдена.')
            return paths
        except (ValueError,OSError,KeyError,http.client.HTTPException) as exc:
            print('Проверка или загрузка не удалась.',exc)
            print('Повторите этот шаг или выберите другой способ.')

def pull_weights(base=None,ask=None,first_step=1):
    STORE.mkdir(parents=True,exist_ok=True)
    fd=(os.open(STORE/'.download.lock',os.O_RDWR|os.O_CREAT,0o600) if os.name=='nt'
        else os.open(STORE,os.O_RDONLY|os.O_DIRECTORY))
    try:
        try:
            if os.name=='nt':msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            else:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:raise ValueError('Уже выполняется загрузка модели') from exc
        if ask is None:
            paths=acquire_weights(WEIGHTS,base)
        else:
            paths={}
            groups=[('Qwen4 Mid · две части GGUF',WEIGHTS[:2]),('DFlash2 Q6_K',WEIGHTS[2:])]
            for step,(title,rows) in enumerate(groups,first_step):
                group=weight_step(ask,step,first_step+1,title,rows)
                if group is None:
                    print('Регистрация модели не изменена. Уже скачанные файлы сохранены.')
                    return False
                paths.update(group)
        # Заменяем регистрацию лишь после успешной проверки всех трёх файлов.
        save(INDEX,json.dumps([str(paths[n]) for n,_,_ in WEIGHTS]).encode())
        print('Qwen4 Mid и DFlash2 подключены.')
        return True
    finally:
        os.close(fd)

# Конец общего кода подключения весов


def install(tmp, archive):
    key = tmp / 'hoshiro.pub'
    key.write_bytes(KEY)
    if archive is None:
        print('Загружаю HoshiroEngine 0.4.13 с GitHub (439 МиБ)…', flush=True)
        archive = tmp / (NAME + '.tar')
        download(NAME + '.tar.sig', str(archive) + '.sig', 4096)
        download(NAME + '.tar', archive, 459960320)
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
            '--key', key, '--channel', 'stable'], check=True)


def main():
    parser = argparse.ArgumentParser(prog='sh install.sh', description='Установка HoshiroEngine для настольных GeForce RTX 30, 40 и 50')
    parser.add_argument('--archive', type=Path, help='Локальный .tar с подписью .tar.sig рядом')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--models', type=Path, help='Сразу подключить каталог Qwen4 Mid и DFlash2')
    group.add_argument('--model-only', action='store_true', help='Только пошаговое подключение моделей')
    group.add_argument('--no-models', action='store_true', help='Установить только движок')
    group.add_argument('--check', action='store_true', help='Только проверить системные требования')
    args = parser.parse_args()
    os.umask(0o077)
    os.environ['HOME'] = str(HOME)
    if args.models:
        require(args.models.is_dir(), 'Укажите существующий каталог модели.')
    if args.model_only:
        require(not args.archive, 'Для настройки модели архив не нужен.')
        require(os.geteuid() != 0, 'Запустите от обычного пользователя без sudo.')
    else:
        preflight(args.archive is None, args.check)
        if args.check:
            print('Системные требования выполнены.')
            return
        if not (args.models or args.no_models) and os.isatty(3):
            print('Шаг 1 из 3. Установка HoshiroEngine', flush=True)
        ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='setup-', dir=ROOT) as folder:
            install(Path(folder), args.archive)
    if args.models:
        print('Проверяю файлы модели. Это может занять несколько минут…', flush=True)
        sp.run([CLI, 'import', args.models], check=True)
    elif args.no_models or (not args.model_only and not os.isatty(3)):
        print('Подключить модель позже можно командой sh install.sh --model-only')
        return
    else:
        with os.fdopen(3, 'r') as answers:
            def ask(message):
                print(message, end='', flush=True)
                line=answers.readline()
                if not line:raise EOFError()
                return line.rstrip('\n')
            if not pull_weights(ask=ask, first_step=1 if args.model_only else 2):
                print('Продолжить можно командой sh install.sh --model-only')
                return
    if not CLI.is_file():
        return
    print('Запуск веб-чата и API на http://127.0.0.1:8080/')
    print('  ~/.local/bin/hoshiro serve')


try:
    main()
except (EOFError, KeyboardInterrupt):
    sys.exit('Подключение прервано. Продолжить можно командой sh install.sh --model-only')
except (OSError, ValueError, KeyError, tarfile.TarError, sp.SubprocessError) as error:
    sys.exit('HoshiroEngine. ' + str(error))
PY
