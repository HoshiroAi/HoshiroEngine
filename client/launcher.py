# SPDX-License-Identifier: Apache-2.0
"""Команды подписанного настольного клиента для Windows и Linux."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import time

from . import model_server as server, registry
from models.weights import CAT, paths, resolve


def memory(h,info,meta,profile):
    """Резерв процесса. Конкретную раскладку тензоров выбирает само ядро."""
    h.install_profile(info,meta)
    gpu=info['gpu'][0]
    total,free=gpu['total'],gpu['free']
    extra=512 if info['os']=='win32' else 0
    # Для исходной 3060 оставляем тот же запас, что и на стенде.
    start=max(5120,min(11600,total-688))
    limit=min(total-704,free-256)-extra
    h.require(free>=start and limit>=4096,
              f'Недостаточно VRAM. Доступно {free} МиБ, для старта нужно {start} МиБ.')
    # При меньшем объёме VRAM растёт доля кодов, закреплённых в RAM.
    host=max(0,12288-total)
    plan=dict(high_mib=12288+host,max_mib=14336+host,min_available_mib=16384+host,
              min_free_mib=8192+host,min_vram_free_mib=start,vram_limit_mib=limit,
              profile=profile.key,context=profile.context,depth=profile.depth)
    if getattr(profile,'dynamic_kv',False):
        plan.update(context_mode='auto',context_step=server.AUTO_STEP,
                    gpu_context_limit=server.GPU_CONTEXT,kv_bits=4)
    h.check_ram(info,plan)
    return plan


def enter_scope(h,plan,argv):
    import sm86_guard
    try:
        sm86_guard.scope(plan)
    except RuntimeError:
        if '--in-scope' in argv:
            raise
        os.execvp('systemd-run',['systemd-run','--user','--scope','--collect','--quiet',
                '-p',f'MemoryHigh={plan["high_mib"]}M','-p',f'MemoryMax={plan["max_mib"]}M',
                '-p','MemorySwapMax=0',sys.executable,'-I','-B',str(h.HERE/'hoshiro.py'),
                *argv,'--in-scope'])


@contextlib.contextmanager
def worker(h,profile,plan):
    windows=os.name=='nt'
    if windows:
        from hoshiro_windows import Guard
    else:
        from sm86_guard import Guard
    guard=Guard(plan)
    env={k:v for k,v in os.environ.items()
         if not k.startswith(('LD_','GGML_','LLAMA_','CUDA_','HOSHIRO_'))}
    args={}
    try:
        guard.acquire()
        if windows:
            env['HOSHIRO_CANCEL_EVENT']=guard.event_name
            env['PATH']=os.pathsep.join((str(h.HERE),str(Path(os.environ['SystemRoot'])/'System32')))
        else:
            env['LD_LIBRARY_PATH']=str(h.HERE)
            args['pass_fds']=tuple(guard.locks)
        cmd=profile.command(plan['vram_limit_mib'],windows=windows)
        with sp.Popen(cmd,stdin=sp.PIPE,stdout=sp.PIPE,env=env,cwd=h.HERE,**args) as p:
            try:
                guard.watch(p)
                yield p,guard if windows else None
            finally:
                if p.poll() is None:
                    with contextlib.suppress(BrokenPipeError):
                        p.stdin.close()
                    try:
                        p.wait(8)
                    except sp.TimeoutExpired:
                        p.terminate()
                        try:
                            p.wait(6)
                        except sp.TimeoutExpired:
                            p.kill()
                            p.wait()
                if guard.error:
                    raise RuntimeError('Остановлено защитой, '+guard.error)
    finally:
        guard.close()


def serve(h,profile,args,plan,argv):
    if os.name!='nt':
        enter_scope(h,plan,argv)
    server.WEB=h.HERE
    registry.check(h.STORE,profile,False)
    if profile.vision:
        from .vision_setup import enable
        enable(h.ROOT)
    if args.slots is not None or args.tune:
        if not profile.mid:
            raise ValueError('Настройки кеша экспертов доступны для Qwen4')
        if args.slots is not None:
            if not 32<=args.slots<=256 or args.layer_slots:
                raise ValueError('Выберите один режим кеша, --slots принимает значения от 32 до 256')
            profile.argv+=['--slots',str(args.slots)]
        for tune in args.tune:
            path=tune.resolve(strict=True)
            if not path.is_file() or path.stat().st_size>32768:
                raise ValueError('Нужен файл TunePack до 32 КиБ')
            profile.argv+=['--tune',str(path)]
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,stop)
    if profile.dynamic_kv:
        print('Авто 1М · шаг 16К · KV4 на GPU до 64К по запасу памяти, затем RAM',flush=True)
    print(f'{profile.title} · D{profile.depth} · контекст {profile.context}. Загрузка…',flush=True)
    start=time.monotonic()
    fmt=profile.format()
    with worker(h,profile,plan) as (p,event):
        session=server.Session(profile,fmt,p,event=event)
        with server.Local(args.port,session) as srv:
            url=f'http://127.0.0.1:{srv.server_port}/'
            print(f'Готово за {time.monotonic()-start:.2f} с\n{url}',flush=True)
            if not args.no_browser and os.name=='nt':
                with contextlib.suppress(OSError):
                    os.startfile(url)
            srv.timeout=.5
            while p.poll() is None:
                srv.handle_request()
            if p.returncode:
                raise RuntimeError('Вычислительный процесс завершился с кодом '+str(p.returncode))


def options(meta):
    p=argparse.ArgumentParser(prog='hoshiro',description='Локальный чат и OpenAI-совместимый API')
    p.add_argument('--version',action='version',version=meta['version'])
    sub=p.add_subparsers(dest='cmd',required=True)
    common=argparse.ArgumentParser(add_help=False)
    common.add_argument('--profile',choices=sorted(set(CAT['profiles'])|set(CAT['models'])))
    common.add_argument('--depth',type=int)
    common.add_argument('--draft-head',action=argparse.BooleanOptionalAction)
    common.add_argument('--vision',action=argparse.BooleanOptionalAction)
    for cmd,label in [('setup','Выбрать загрузку или путь к весам'),('import','Проверить и подключить свои файлы'),
                      ('pull','Скачать и проверить файлы'),('prepare','Подключить модель без запуска')]:
        c=sub.add_parser(cmd,help=label,parents=[common])
        if cmd=='import':
            c.add_argument('paths',type=Path,nargs='+')
        c.add_argument('--source',type=Path,action='append',default=[])
        if cmd=='prepare':
            c.add_argument('--download',action='store_true')
    ls=sub.add_parser('models',help='Показать каталог моделей')
    ls.add_argument('--profiles',action='store_true')
    sub.add_parser('remove',help='Убрать регистрацию, сохранив GGUF',parents=[common])
    for name in ('serve','doctor','plan'):
        c=server.options(sub.add_parser(name,help={'serve':'Запустить чат и API','doctor':'Проверить файлы и оборудование',
                        'plan':'Показать бюджет процесса'}[name]),installed=True)
        c.set_defaults(port=8080,profile=None,vision=None)
        c.add_argument('--slots',type=int)
        c.add_argument('--tune',type=Path,action='append',default=[])
        c.add_argument('--no-browser',action='store_true')
        c.add_argument('--in-scope',action='store_true',help=argparse.SUPPRESS)
        c.add_argument('--json',action='store_true')
    return p


def main(h,meta,argv):
    p=options(meta)
    args=p.parse_args(argv)
    data=registry.read(h.STORE)
    if args.cmd=='models':
        known=registry.known(data)
        for key in CAT['profiles'] if args.profiles else CAT['models']:
            files=paths(key,h.STORE,head=False)
            found=sum(known.get(f.name,f).is_file() and known.get(f.name,f).stat().st_size==
                      CAT['files'][f.name]['bytes'] for f in files.values())
            spec=CAT['profiles'].get(key)
            extra=f" · D{spec['draft']} · до {spec['context']} по каталогу" if spec else ''
            active=(data['default'] if args.profiles else resolve(data['default']))==key
            print(f'{"*" if active else " "} {key:22} {found}/{len(files)} · {server.TITLES[resolve(key)]}{extra}')
        return
    # Явное имя активного профиля не должно сбрасывать выбранные при подключении параметры.
    if args.profile is None or (args.cmd in ('serve','doctor','plan') and args.profile==data['default']):
        args.profile=data['default']
        if args.depth is None:
            args.depth=data.get('depth')
        if args.vision is None:
            args.vision=data.get('vision',False)
        if args.draft_head is None:
            args.draft_head=data.get('head')
    key=args.profile
    if args.cmd=='remove':
        names=CAT['models'][resolve(key)]
        keep={CAT['files'][n]['sha256'] for model,entries in CAT['models'].items()
              if model!=resolve(key) for n in entries.values()}
        for name in names.values():
            digest=CAT['files'][name]['sha256']
            if digest not in keep:
                data['files'].pop(digest,None)
        registry.write(h.STORE,data)
        print('Регистрация снята, файлы весов сохранены.')
        return
    if args.cmd in ('setup','import','pull','prepare'):
        if args.depth is not None and not 0<=args.depth<=(3 if resolve(key).startswith('qwen4-') else 7):
            p.error('Неподдерживаемая глубина DFlash2')
        if args.draft_head and 'draft_head' not in CAT['models'][resolve(key)]:
            p.error('Для этой модели нет отдельной головы драфтера')
        sources=getattr(args,'paths',[])+args.source
        for path in sources:
            if not path.exists():
                p.error('Не найден источник весов')
        if args.vision:
            from .vision_setup import enable
            enable(h.ROOT,fetch=args.cmd in ('setup','pull') or getattr(args,'download',False))
        registry.connect(h.STORE,key,sources=sources,fetch=args.cmd=='pull' or getattr(args,'download',False),
                        vision=bool(args.vision),depth=args.depth,head=bool(args.draft_head),
                        ask=input if args.cmd=='setup' else None)
        return
    if not 1<=args.port<=65535:
        p.error('Недопустимый порт')
    args.weights=h.STORE
    profile=server.Profile(args,registered=registry.known(data),runtime=h.HERE)
    if args.cmd=='serve' and not profile.weights['model'].is_file() and sys.stdin.isatty():
        if not registry.connect(h.STORE,key,vision=profile.vision,depth=args.depth,head=profile.use_head,ask=input):
            return
        profile=server.Profile(args,registered=registry.known(registry.read(h.STORE)),runtime=h.HERE)
    plan=memory(h,h.machine(),meta,profile)
    if args.cmd=='serve':
        try:
            return serve(h,profile,args,plan,argv)
        except KeyboardInterrupt:
            return
    if args.cmd=='doctor':
        registry.check(h.STORE,profile,True)
        plan['weights_verified']=True
    if args.json:
        print(json.dumps(plan,ensure_ascii=False,indent=2))
    else:
        print(f'{profile.title} · D{profile.depth} · {profile.context} токенов')
        if profile.dynamic_kv:
            print('Авто 1М · шаг 16К · KV4 на GPU до 64К по запасу памяти, затем RAM')
        print(f'Лимит процесса {plan["max_mib"]} МиБ RAM, {plan["vram_limit_mib"]} МиБ VRAM.')
        print('Размер кеша будет рассчитан ядром после открытия весов.')
        if args.cmd=='doctor':
            print('Файлы проверены.')
