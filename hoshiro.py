#!/usr/bin/python3 -I
# SPDX-License-Identifier: Apache-2.0
"""Локальный клиент и установщик HoshiroEngine."""
import argparse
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
if os.name=='nt':
    import msvcrt
    ROOT=Path(os.environ['LOCALAPPDATA']).resolve()/'HoshiroEngine'
else:
    import fcntl
    ROOT=Path.home().resolve()/'.local/share/hoshiro'
BIN=Path.home().resolve()/'.local/bin/hoshiro'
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

LIBS='''libpcre2-8.so.0 libcrypto.so.4 liburing.so.2 libstdc++.so.6 libgcc_s.so.1
libz.so.1 libbrotlienc.so.1 libbrotlidec.so.1 libbrotlicommon.so.1 libzstd.so.1 libgomp.so.1
libggml-base.so.1 libggml-cuda.so.1 libcudart.so.13 libcublas.so.13 libcublasLt.so.13'''.split()
NATIVE=set(LIBS)|{'runtime','dflash','hoshiro-tokenizer','chat_timings.py','NOTICE-runtime',
                  'index.html','app.js','style.css'}
EXECUTABLES={'hoshiro.py','runtime','dflash','hoshiro-tokenizer','hoshiro-mid-cli','hoshiro-family-cli'}
V4_CLIENT='catalog-v4-1'
V4_EXTRA={'hoshiro-client.zip','v4.js'}


def mid_weight_verification():
    # Только поставляемая пара reader Mid + DFlash2 умеет проверять все
    # три отпечатка на тех же дескрипторах до открытия сессии.
    return dict(stage='mid-before-ready-v1',sha256=[digest for _,_,digest in WEIGHTS])


MODULAR={'hoshiro-mid-cli','sm86_guard.py','mid_transport.py'}
# У прежней беты свой список. В ней libcrypto собрана без сжатия, а
# чтение файлов не требует liburing. Состав старого nightly не меняем.
BETA_EXTRA={'liburing.so.2','libz.so.1','libbrotlienc.so.1','libbrotlidec.so.1',
            'libbrotlicommon.so.1','libzstd.so.1'}


def package_files(meta):
    """Манифест выбирает один полный набор. Имена из архива не расширяют список."""
    layout=meta.get('runtime_layout')
    beta=meta.get('channel')=='beta'
    stable=meta.get('channel')=='stable'
    if stable:
        v=meta.get('version')
        require(meta.get('schema')==1 and isinstance(v,str) and
                re.fullmatch(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)',v) and
                meta.get('release_tag')=='v'+v and layout=='mid-modular-v1',
                'Не совпадает версия выпуска и подписанная метка')
    else:
        require('release_tag' not in meta,'Метка выпуска допустима только для stable')
    extra=set()
    if 'model_catalog' in meta:
        require(stable and version(meta['version'])>=(0,5,0) and meta['model_catalog']==V4_CLIENT,
                'Неизвестный каталог выпуска')
        extra=V4_EXTRA|{'hoshiro-family-cli.exe' if meta['os']=='win32' else 'hoshiro-family-cli'}
    if 'weight_verification' in meta:
        require(layout=='mid-modular-v1' and meta['weight_verification']==mid_weight_verification(),
                'Неизвестный протокол проверки весов')
    if 'runtime_layout' not in meta:
        if meta['backend']=='client':return FILES
        require(meta['backend']=='sm86','Неизвестный backend')
        return FILES|(NATIVE-BETA_EXTRA if beta else NATIVE)
    require(layout=='mid-modular-v1' and meta['backend']==('rtx' if stable else 'sm86') and
            meta.get('memory_policy')==(RTX_POLICY if stable else MID_POLICY) and meta.get('channel') in CHANNELS,
            'Неизвестная компоновка пакета')
    external={'liburing.so.2','libggml-base.so.1','libggml-cuda.so.1','libgomp.so.1','dflash'}
    if beta or stable:
        expected=rtx_metadata(meta.get('os')) if stable else mid_metadata()
        require('weight_verification' in meta and all(meta.get(k)==v for k,v in expected.items()),
                'Требуется подписанный профиль с контролем весов до запуска')
        if stable and meta['os']=='win32':
            return FILES|extra|{'hoshiro-mid-cli.exe','hoshiro-tokenizer.exe','hoshiro_windows.py',
                          'mid_transport.py','chat_timings.py','NOTICE-runtime','LICENSE-BINARY.txt',
                          'index.html','app.js','style.css','cudart64_13.dll','cublas64_13.dll','cublasLt64_13.dll'}
        external.update(BETA_EXTRA)
    return FILES|(NATIVE-external)|MODULAR|extra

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

def serve_command(binary,paths,meta,info,slots=None,profiles=()):
    if slots is not None or profiles:
        require(meta.get('runtime_layout')=='mid-modular-v1','Для --slots и --tune нужен модульный runtime')
    plan=compatible(info,meta,slots)
    argv=['systemd-run','--user','--scope','--collect','--quiet',
          '-p',f"MemoryHigh={plan['high_mib']}M",'-p',f"MemoryMax={plan['max_mib']}M",
          '-p','MemorySwapMax=0',str(binary),'serve','--host','127.0.0.1',*paths]
    if 'memory_policy' in meta:
        argv.append(str(plan['slots']))
    for path in profiles:
        path=Path(path).expanduser().resolve(strict=True)
        require(path.is_file() and path.stat().st_size<=32768,'Ожидается файл TunePack до 32 КиБ')
        argv.extend(['--tune',str(path)])
    return argv

def verified_runtime(check_machine=True):
    require((HERE/'runtime').is_file(),'В пакете только клиент. Для генерации нужен проверенный runtime.')
    with (HERE/'manifest.json').open('rb') as f:
        data=f.read(65537)
    require(len(data)<=65536,'Превышен размер манифеста')
    sp.run(['openssl','dgst','-sha256','-verify',ROOT/'trusted.pub','-signature',
            HERE/'manifest.sig'],input=data,check=True,stdout=sp.DEVNULL)
    a=json.loads(data)
    require(a['backend'] in ('sm86','rtx'),'Неизвестный backend')
    if check_machine:compatible(machine(),a)
    require(set(a['files'])==package_files(a),'Неполная сборка')
    for name,meta in a['files'].items():
        f=HERE/name
        require(not f.is_symlink() and sha(f)==meta['sha256'],'Изменён файл '+name)
    return HERE/'runtime',a

def runtime():
    return verified_runtime()[0]

def select(target):
    # current заменяется одним rename на том же разделе.
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        tmp=Path(td)/'link'
        tmp.symlink_to(target)
        os.replace(tmp,ROOT/'current')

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
        install_profile(machine(),a)
        files=a['files']
        require(set(files)==package_files(a),'Неожиданный состав пакета')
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
                with dest.open('xb') as f:
                    shutil.copyfileobj(tar.extractfile(item),f)
                    if '.so.' in item.name:
                        f.flush()
                        os.fdatasync(f.fileno())
                if item.name in EXECUTABLES:dest.chmod(0o755)
        with package.open('rb') as f:release_pages(f)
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
            require(not dst.is_symlink() and (dst/'manifest.json').is_file() and
                    not (dst/'manifest.json').is_symlink() and sha(dst/'manifest.json')==sha(manifest),
                    'Подмена версии')
            require(not (dst/'manifest.sig').is_symlink() and (dst/'manifest.sig').is_file() and
                    sp.run(['openssl','dgst','-sha256','-verify',key,'-signature',dst/'manifest.sig',
                            dst/'manifest.json'],capture_output=True).returncode==0,
                    'Повреждена подпись установленной версии')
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

def registered_files():
    # Ранняя проверка расположения и размеров. На этом этапе содержимое
    # не считается проверенным и не может публиковаться как готовая модель.
    require(INDEX.is_file(),'Сначала импортируйте модель')
    paths=read(INDEX)
    require(isinstance(paths,list) and len(paths)==len(WEIGHTS),'Повреждена регистрация модели')
    for path,(_,size,_) in zip(paths,WEIGHTS):
        require(isinstance(path,str),'Повреждена регистрация модели')
        f=Path(path)
        require(f.is_absolute() and f.is_file() and f.stat().st_size==size,
                'Изменены файлы модели. Проверьте весовые файлы и повторите импорт.')
    return paths

def paths_checked():
    paths=registered_files()
    for path,(_,_,digest) in zip(paths,WEIGHTS):
        require(sha(Path(path))==digest,'Изменены файлы модели. Проверьте весовые файлы и повторите импорт.')
    return paths

def serve_paths(verified):
    # Только проверенный манифест может передать проверку загрузчику.
    # В прежних пакетах и для doctor вся проверка остаётся в клиенте.
    if 'weight_verification' not in verified:
        return paths_checked()
    package_files(verified)
    return registered_files()

def catalog_client(meta,argv):
    # Добавляем в импорт только проверенные файлы текущего выпуска.
    require(meta.get('model_catalog')==V4_CLIENT,'В выпуске нет каталога V4')
    sys.dont_write_bytecode=True
    sys.path[:0]=[str(HERE/'hoshiro-client.zip'),str(HERE)]
    from client.launcher import main as launch
    return launch(sys.modules[__name__],meta,argv)


def main():
    os.umask(0o077)
    management={'install','update','rollback','uninstall','run','--version'}
    if HERE.parent==ROOT/'versions' and sys.argv[1:2] and sys.argv[1]=='legacy':
        del sys.argv[1]
    elif HERE.parent==ROOT/'versions' and (not sys.argv[1:] or sys.argv[1] not in management):
        _,verified=verified_runtime(check_machine=False)
        if verified.get('model_catalog')==V4_CLIENT:
            return catalog_client(verified,sys.argv[1:])
    p=argparse.ArgumentParser()
    p.add_argument('--version',action='version',version=read(HERE/'manifest.json')['version'] if HERE.parent==ROOT/'versions' else 'dev')
    sub=p.add_subparsers(dest='cmd',required=True)
    for name in ['install','update']:
        c=sub.add_parser(name)
        c.add_argument('source')
        c.add_argument('--key',type=Path)
        c.add_argument('--channel',choices=CHANNELS,default='stable')
    for name in ('rollback','uninstall','doctor','models'):sub.add_parser(name)
    c=sub.add_parser('serve',help='Запустить локальный сервер')
    c.add_argument('--slots',type=int,help='Обязательное число слотов в каждом слое Mid')
    c.add_argument('--tune',type=Path,action='append',default=[],help='Дополнительный профиль Mid')
    c=sub.add_parser('plan',help='Рассчитать профиль памяти без загрузки модели')
    c.add_argument('--json',action='store_true')
    sub.add_parser('import').add_argument('folder',type=Path)
    sub.add_parser('setup',help='Пошаговое подключение Qwen4 Mid и DFlash2')
    sub.add_parser('remove').add_argument('model',choices=[MODEL])
    c=sub.add_parser('pull')
    c.add_argument('model',nargs='?',default=MODEL,choices=[MODEL])
    c.add_argument('--from-url',help='Свой каталог HTTPS вместо Hugging Face')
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
            for name in (FILES|NATIVE|MODULAR|V4_EXTRA|{'hoshiro-family-cli'}).intersection(read(folder/'manifest.json')['files'])|{'manifest.json','manifest.sig'}:
                (folder/name).unlink(missing_ok=True)
            if not any(folder.iterdir()):folder.rmdir()
    elif a.cmd=='plan':
        meta=read(HERE/'manifest.json') if (HERE/'manifest.json').is_file() else rtx_metadata(sys.platform)
        report=plan_report(machine(),meta)
        report['source']=meta.get('version','preview')
        if a.json:print(json.dumps(report,ensure_ascii=False,indent=2))
        else:describe(report)
        if not report['eligible']:sys.exit(1)
    elif a.cmd=='doctor':
        info=machine()
        print(json.dumps(info,ensure_ascii=False,indent=2))
        if (HERE/'manifest.json').is_file():
            describe(plan_report(info,read(HERE/'manifest.json')))
        print(MODEL,'зарегистрирована' if INDEX.exists() else 'не импортирована')
        runtime()
        paths_checked()
        print('Доступен локальный runtime')
    elif a.cmd=='models':print(MODEL if INDEX.exists() else 'Нет установленных моделей')
    elif a.cmd=='import':register(a.folder)
    elif a.cmd=='remove':
        INDEX.unlink(missing_ok=True)
        print('Регистрация удалена. Файлы весов сохранены.')
    elif a.cmd=='setup':pull_weights(ask=input)
    elif a.cmd=='pull':pull_weights(a.from_url)
    elif a.cmd=='serve':
        binary,meta=verified_runtime()
        paths=serve_paths(meta)
        cmd=serve_command(binary,paths,meta,machine(),a.slots,a.tune)
        os.execvp(cmd[0],cmd)
    elif a.cmd=='run':
        print(chat(a.prompt or input('> ')))

def install_rollback(prev):
    require(prev.parent==ROOT/'versions' and prev.is_dir() and not prev.is_symlink() and
            not (prev/'manifest.json').is_symlink() and not (prev/'manifest.sig').is_symlink(),
            'Неизвестный каталог предыдущей версии')
    sp.run(['openssl','dgst','-sha256','-verify',ROOT/'trusted.pub','-signature',prev/'manifest.sig',prev/'manifest.json'],check=True)
    a=read(prev/'manifest.json')
    require(a['schema']==1 and a['channel'] in CHANNELS and prev.name==a['channel']+'-'+a['version']
            and set(a['files'])==package_files(a),'Неизвестный состав предыдущей версии')
    install_profile(machine(),a)
    for name,meta in a['files'].items():
        require(not (prev/name).is_symlink() and sha(prev/name)==meta['sha256'],'Повреждена предыдущая версия')
    select(prev)
    (ROOT/'previous').unlink()

if __name__=='__main__':
    try:main()
    except (EOFError,KeyboardInterrupt):sys.exit('Подключение прервано. Для продолжения повторите команду.')
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,tarfile.TarError,sp.SubprocessError) as e:
        sys.exit('Hoshiro: '+str(e))
