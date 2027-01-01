# SPDX-License-Identifier: Apache-2.0
"""Локальный протокол нескольких семейств. Выдача инструментов только в виде JSON."""
from __future__ import annotations

import argparse
import codecs
import io
import json
import os
import secrets
import select
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .chat_models import Answer, Format, as_json, fail
from .chat_timings import parse_done
from .vision import picture
from . import groups
from models.weights import CAT, paths, resolve
from models.tuning import configure, fast_option

WEB = Path(__file__).with_name('web')
TITLES = {
    'qwen4-v4-low': 'Qwen4 V4-Low', 'qwen4-v4-mid': 'Qwen4 V4-Mid', 'qwen4-v4-high': 'Qwen4 V4-High',
    'glimmer-v3-low': 'Muse Glimmer 1.5 30B V3-Low', 'glimmer-v3-mid': 'Muse Glimmer 1.5 30B V3-Mid v2',
    'glimmer-v3-high': 'Muse Glimmer 1.5 30B V3-High', 'inkling-2-mini': 'Inkling 2 Mini',
    'qwen38-low': 'Qwen3.8 27B Low', 'qwen38-mid': 'Qwen3.8 27B Mid',
}
ASSETS = {'/': ('index.html', 'text/html'), '/index.html': ('index.html', 'text/html'),
          '/v4.js': ('v4.js','text/javascript'),
          '/app.js': ('app.js', 'text/javascript'), '/style.css': ('style.css', 'text/css')}


AUTO_CONTEXT = 1048576
AUTO_STEP = 16384
GPU_CONTEXT = 65536


def context_size(value):
    if value == 'auto':
        return value
    n = int(value)
    if n < 32:
        raise argparse.ArgumentTypeError('Контекст должен быть от 32 токенов или auto')
    return n


def context_policy(args):
    # Повторный запуск после подключения весов использует те же параметры.
    if hasattr(args, '_dynamic_kv'):
        return args._dynamic_kv
    allowed = (resolve(args.profile)=='qwen4-v4-mid' and
               args.profile in ('qwen4-mid-12gb','qwen4-mid-1m','qwen4-v4-mid') and
               args.kv_bits in (None,4) and not (args.prefix or args.vision or args.baseline))
    if args.ctx_size=='auto' and not allowed:
        fail('Авто 1M требует текстовый V4-Mid, KV4 и запуск без --prefix и --baseline')
    args._dynamic_kv = allowed and args.ctx_size in (None,'auto')
    if args._dynamic_kv:
        args.ctx_size = AUTO_CONTEXT
        args.kv_bits = 4
    return args._dynamic_kv


def check_dynamic_memory(n):
    if n <= AUTO_STEP:
        return
    if os.name=='nt':
        from hoshiro_windows import memory
        _,free,commit=memory()
        available=min(free,commit)
    else:
        stats=Path('/proc/meminfo').read_text()
        available,free=(int(stats.split(k+':')[1].split()[0])//1024 for k in ('MemAvailable','MemFree'))
    pages=(n+AUTO_STEP-1)//AUTO_STEP
    # Это предварительная проверка только фактического ввода. Ядро повторно
    # проверяет свободную память при каждом росте и переходе на RAM.
    extra=pages*12+(110*pages if n>GPU_CONTEXT else 0)
    if min(available-8576,free-2432)<extra:
        fail(f'Недостаточно RAM для {n} токенов. Освободите память или сократите запрос.')


class Profile:
    def __init__(self, args, *, registered=None, runtime=None):
        self.key = args.profile
        self.dynamic_kv = context_policy(args)
        self.model = configure(args, args.depth != 0)
        if args.sparse and (self.model.startswith('qwen4-') or args.fanout!=1 or args.split_kv!=2):
            fail('Для --sparse нужны Glimmer, Inkling или Qwen3.8, один запрос и --split-kv 2')
        self.family = self.model.split('-')[0]
        self.name = 'hoshiro-' + self.model
        self.title = TITLES[self.model]
        self.mid = self.family == 'qwen4'
        if getattr(args,'chunk',None) is not None:
            if self.mid:fail("Для Qwen4 размер панели задаётся через --prefill-panel")
            if not 1<=args.chunk<=(256 if self.family=='inkling' else 1024):
                fail("Размер --chunk вне диапазона")
        if self.mid and args.walk is not None and args.walk>4:
            fail("Для Qwen4 поддерживаются режимы --walk 0…4")
        if args.layer_slots and not self.mid:
            fail("Карта слотов доступна только в V4")
        if args.draft_mma and not self.mid:
            fail('Режим --draft-mma доступен для Qwen4 V4')
        if (args.quant_mma or 0)>=3 and self.model!='qwen4-v4-low':
            fail('Упаковка головы Q5_K предназначена для Qwen4 V4-Low')
        self.depth = (3 if self.mid else 7) if args.depth is None else args.depth
        if not 0 <= self.depth <= (3 if self.mid else 7):
            fail('Глубина DFlash2 не поддерживается')
        self.branches = args.branches or 1
        args.tree_rows = args.tree_rows or 8
        self.max_proposals = args.tree_rows-1 if self.branches>1 else None
        if self.branches>1 and (not self.depth or self.family not in ('glimmer','inkling','qwen38')):
            fail('Ветвление требует Glimmer, Inkling или Qwen3.8 с DFlash2')
        if args.prefix and not self.mid:
            fail('Снимок префикса доступен у Qwen4')
        self.use_head = args.draft_head and self.depth>0
        if self.use_head and self.family!='glimmer':
            fail('Дополнительная голова доступна в Glimmer')
        self.vision = bool(args.vision)
        self.grid = args.image_grid
        self.fanout,self.tail=args.fanout,args.fanout_tail
        if self.fanout>1:
            if self.family!='glimmer' or self.vision or args.graph:
                fail('Группа запросов требует текстовый Glimmer без CUDA Graph')
            if not 1<=self.tail<=32768:
                fail('Размер личного окна для ответа вне диапазона')
        files=paths(self.key,args.weights.absolute(),vision=self.vision,draft=self.depth>0,head=self.use_head)
        self.weights=files if registered is None else {k:registered.get(p.name,p) for k,p in files.items()}
        self.context = args.ctx_size or (4096 if self.mid else 2048)
        published=max(spec['context'] for spec in CAT['profiles'].values() if spec['model']==self.model)
        cap=CAT['profiles'].get(self.key,{}).get('context',published)
        if not self.mid and args.kv_bits not in (None,4,8,16):
            fail('В данном семействе поддерживаются KV 4, 8 и 16 бит')
        if not 32 <= self.context <= cap:
            fail('Размер контекста выходит за границы текущего ядра')
        self.effort = args.effort
        suffix='.exe' if os.name=='nt' else ''
        self.tokenizer = (runtime or args.bin)/('hoshiro-tokenizer'+suffix)
        self.binary = (runtime or args.bin/'engine')/(('hoshiro-mid-cli' if self.mid else 'hoshiro-family-cli')+suffix)
        self.argv = [str(self.binary), '--model', str(self.weights['model']), '--encode-input']
        if self.mid:
            self.argv.extend(['--second', str(self.weights['model_2']), '--context',str(self.context),
                              '--reserve',str(min(96,self.context-1))])
            if self.dynamic_kv:
                self.argv.append('--dynamic-kv')
            if args.kv_bits is not None:
                self.argv.extend(['--kv-bits',str(args.kv_bits)])
            if args.draft_mma is not None:
                self.argv.extend(['--draft-mma',str(args.draft_mma)])
            if args.selector_scale is not None:
                self.argv.extend(['--selector-scale',str(args.selector_scale)])
            if args.quant_mma is not None:
                self.argv.extend(['--quant-mma',str(args.quant_mma)])
            if args.short_panel is not None:
                self.argv.extend(['--short-panel',str(args.short_panel)])
            if args.prefill_panel is not None:
                self.argv.extend(['--prefill-panel',str(args.prefill_panel)])
            if args.moe_unroll is not None:
                self.argv.extend(['--moe-unroll',str(args.moe_unroll)])
            if args.stage_misses is not None:
                self.argv.extend(['--stage-misses',str(args.stage_misses)])
            if args.routed_pack is not None:
                self.argv.extend(['--routed-pack',str(args.routed_pack)])
            if args.router_panel is not None:
                self.argv.extend(['--router-panel',str(args.router_panel)])
            if args.walk is not None:
                self.argv.extend(['--walk',str(args.walk)])
            if args.layer_slots:
                self.argv.extend(['--layer-slots',args.layer_slots])
            if args.cache_bands is not None:
                self.argv.extend(['--cache-bands',str(args.cache_bands)])
            if args.qsa_mode is not None:
                self.argv.extend(['--qsa-mode',str(args.qsa_mode)])
            if args.bf_panel is not None:
                self.argv.extend(['--bf-panel',str(args.bf_panel)])
            if args.hc_mma is not None:
                self.argv.extend(['--hc-mma',str(args.hc_mma)])
            if args.prefix:
                self.argv.append('--prefix')
        else:
            self.argv.extend(['--ctx-size',str(self.context),'--chunk',str(args.chunk),
                              '--quant-mma',str(2 if args.quant_mma is None else args.quant_mma),
                              '--accum',str(args.accum),'--grouped',str(args.grouped),
                              '--kv-bits',str(args.kv_bits or (4 if self.context>32768 else 8 if self.context>8192 else 16)),
                              '--prefetch',str(args.prefetch),'--graph',str(args.graph),
                              '--split-kv',str(args.split_kv),'--split-k',str(args.split_k),'--walk',str(args.walk),'--packed-quant',str(args.packed_quant),
                              '--branches',str(self.branches),'--tree-rows',str(args.tree_rows)])
            if args.sparse:self.argv.extend(['--sparse',str(args.sparse)])
            if args.tree_scale is not None:self.argv.extend(['--tree-scale',str(args.tree_scale)])
            if args.selector_scale is not None:self.argv.extend(['--selector-scale',str(args.selector_scale)])
            if self.fanout>1:
                self.argv.extend(['--fanout',str(self.fanout),'--fanout-tail',str(self.tail)])
        if self.depth:
            self.argv.extend(['--dflash', str(self.weights['draft'])])
        if self.vision:
            self.argv.extend(['--mmproj',str(self.weights['mmproj'])])
        if self.use_head:
            self.argv.extend(['--draft-head',str(self.weights['draft_head'])])
        glimmer = self.family == 'glimmer'
        self.defaults = dict(temperature=args.temperature, top_k=64 if glimmer else 20,
                             top_p=.95, min_p=.05 if glimmer else 0, repeat_penalty=1,
                             presence_penalty=0, frequency_penalty=0)
        self.info = dict(id=self.name, object='model', created=0, owned_by='HoshiroEngine',
                         name=self.title, draft_depth=self.depth, vision=self.vision,
                         context_length=self.context, max_model_len=self.context,fanout=self.fanout)

    def command(self, vram_limit_mib, *, windows=False):
        """Передать ядру бюджет размещения с учётом памяти вне его аллокатора."""
        reserve = 512 if windows else 0
        # На длинном входе Qwen3.8 Mid расход процесса на SM86 превышал
        # учёт аллокатора на 600 МиБ. Оставляем запас ещё на округление.
        if self.model == 'qwen38-mid' and self.context > 1024:
            reserve = 768
        cmd = self.argv.copy()
        if reserve:
            if vram_limit_mib <= reserve:
                fail('Недостаточно VRAM для запуска профиля')
            cmd.extend(['--vram-mib', str(vram_limit_mib - reserve)])
        return cmd

    def format(self):
        return Format.load(self.family, self.tokenizer, self.weights['model'])


def options(p, *, installed=False):
    p.add_argument('--profile', default=CAT['default'], choices=sorted(set(CAT['profiles'])|set(CAT['models'])))
    if not installed:
        p.add_argument('--bin', type=Path, default=Path('build'))
        p.add_argument('--weights', type=Path, default=Path(os.environ.get('HOSHIRO_MODELS', 'results/models-v4')))
    p.add_argument('--depth', type=int)
    p.add_argument('--baseline', action='store_true',help='Базовые ядра без профиля ускорений')
    fast_option(p)
    p.add_argument('--layer-slots',help='Карта размеров кеша V4 по слоям через запятую')
    p.add_argument('--ctx-size',type=context_size,metavar='N|auto',
                   help='Число токенов для фиксированного окна. Текстовый V4-Mid по умолчанию использует auto до 1M.')
    p.add_argument('--effort', choices=['off','low','medium','high','xhigh'], default='low')
    p.add_argument('--temperature', type=float, default=1.0)
    p.add_argument('--draft-mma',type=int,choices=[0,1,2],help='Проекции DFlash2 у Qwen4 V4')
    p.add_argument('--quant-mma', type=int, choices=range(6))
    p.add_argument('--kv-bits',type=int,choices=(4,8,16,32))
    p.add_argument('--sparse',type=int,choices=(0,1,2),default=0,help='Для других семейств по достижении 8193 позиций. 1 с нормировкой индекса, 2 без неё')
    p.add_argument('--split-kv',type=int,choices=range(8))
    p.add_argument('--short-panel',type=int,help='Пропуск сплошной загрузки слоёв до этого числа токенов, 0–127')
    p.add_argument('--prefill-panel',type=int,choices=[128,256,512,768,1024])
    p.add_argument('--moe-unroll',type=int,choices=[1,2,4,8])
    p.add_argument('--stage-misses',type=int,choices=range(8))
    p.add_argument('--routed-pack',type=int,choices=[0,1,2,3,4])
    p.add_argument('--router-panel',type=int,choices=[0,1,2,3])
    p.add_argument('--cache-bands', type=int, choices=[0,1,2])
    p.add_argument('--qsa-mode',type=int,choices=range(8))
    p.add_argument('--bf-panel',type=int,choices=[0,1,2])
    p.add_argument('--hc-mma', type=int, choices=[0,1,2,3])
    p.add_argument('--vision',action=argparse.BooleanOptionalAction,default=False,help='Подключить проектор для локального изображения')
    p.add_argument('--image-grid',type=int,choices=(8,12,16,20,24,28,32),default=32)
    p.add_argument('--prefix', action='store_true', help='Снимок истории Qwen4 для продолжения чата')
    p.add_argument('--fanout',type=int,choices=(1,2,3,4),default=1,help='Группа запросов к Glimmer через /v1/completions')
    p.add_argument('--fanout-tail',type=int,default=512,help='Приватные токены каждого запроса вместе с ответом')
    p.add_argument('--walk', type=int, choices=range(12))
    p.add_argument('--chunk', type=int,help='Строк на шаг ввода для дополнительных семейств, у Inkling до 256')
    p.add_argument('--graph',type=int,choices=(0,1,2),help='Граф целей или цели и драфтера для дополнительных семейств')
    p.add_argument('--prefetch',type=int,choices=range(4))
    p.add_argument('--split-k', type=int, choices=[1,2])
    p.add_argument('--packed-quant', type=int, choices=[0,1,2,3])
    p.add_argument('--tree-scale', type=float)
    p.add_argument('--selector-scale', type=float)
    p.add_argument('--branches', type=int, choices=range(1,17))
    p.add_argument('--tree-rows', type=int, choices=(8,16,24,32))
    p.add_argument('--grouped', type=int, choices=range(11))
    p.add_argument('--draft-head', action=argparse.BooleanOptionalAction)
    p.add_argument('--accum', type=int, choices=[0,1,2,3])
    p.add_argument('--port', type=int, default=8081)
    return p


class Session:
    def __init__(self, profile, template, process, *, event=None):
        self.event = event
        self.p = process
        self.profile = profile
        self.fmt = template
        self.lock = threading.Lock()
        self.r = process.stdout if isinstance(process.stdout, io.BufferedReader) else io.BufferedReader(process.stdout)
        self.record = None
        while self.get() != b'READY WIDTHS':
            pass

    def cancel(self):
        if self.event is not None:
            self.event.cancel()
        else:
            self.p.send_signal(signal.SIGUSR1)

    def send(self, line):
        if self.event is not None and line.startswith(('0 ', 'F ')):
            self.event.reset_cancel()
        data=memoryview(line.encode('ascii')+b'\n')
        while data:
            written=self.p.stdin.write(data)
            if not written:
                raise BrokenPipeError()
            data=data[written:]
        self.p.stdin.flush()

    def get(self):
        result = self.r.readline()
        if not result:
            raise RuntimeError('Остановлен вычислительный процесс')
        return result.strip()

    def encode(self, text):
        self.send('E 1 0 '+text.encode('utf8').hex())
        row = self.get().split()
        if row[:1]!=[b'OK']:
            fail('Вход не помещается в контекст или содержит недопустимые маркеры')
        return [int(i) for i in row[1:]]

    def prepare(self, req, raw):
        p = self.profile
        model=req.get('model',p.name)
        if model!=p.name and not (p.model=='qwen4-v4-mid' and model=='hoshiro-qwen4-mid'):
            fail('Запущена другая модель')
        if req.get('n',1)!=1:
            fail('Поддерживается один ответ')
        prompt = req.get('prompt') if raw else self.fmt.render(req,p.effort)
        if raw and isinstance(prompt,list):
            if not all(type(i) is int and 0<=i<dict(qwen4=248320,qwen38=248320,inkling=200058,glimmer=202048)[p.family]
                       for i in prompt):
                fail('Некорректный ID')
            ids = prompt
        else:
            if not isinstance(prompt,str) or not prompt:
                fail('Нужен непустой текст')
            ids = self.encode(prompt)
            if raw and p.family=='glimmer' and ids[0]!=200000:
                ids.insert(0,200000)
        img = None if raw else picture(req,p)
        visual = img.insert(p.family,ids) if img else None
        if not ids or len(ids)>=p.context:
            fail(f'Контекст {p.context}, на входе {len(ids)}')
        if getattr(p,'dynamic_kv',False):
            check_dynamic_memory(len(ids))
        requested = req.get('max_completion_tokens') or req.get('max_tokens') or p.context
        if type(requested) is not int or requested<1:
            fail('Недопустимый лимит ответа')
        limit = min(p.context-len(ids), requested)
        seed = req.get('seed')
        if seed is None or seed==-1:
            seed = secrets.randbits(32)
        params = p.defaults | req
        temp, top, k, low = (params[name] for name in ('temperature','top_p','top_k','min_p'))
        if not (type(seed) is int and 0<=seed<2**64 and type(k) is int and
                0<=temp<=5 and 0<top<=1 and 1<=k<=64 and 0<=low<1):
            fail('Неверные параметры выборки')
        self.send(f'S {temp} {top} {k} {low} {seed}')
        if self.get()!=b'OK':
            fail('Сборка не поддерживает заданную выборку')
        answer = None if raw else Answer(p.family,prompt,req.get('tools'))
        return ids,limit,seed,visual,answer

    def run(self, prepared, publish, stops=(), abandoned=None):
        ids,limit,seed,visual,answer = prepared
        start = time.monotonic()
        if visual:
            self.send(visual)
            if self.get()!=b'OK':
                fail('Проектор не принял изображение')
        image_ms=1000*(time.monotonic()-start) if visual else 0
        self.send('0 %d %d '%(limit,self.profile.depth)+' '.join(map(str,ids)))
        reader = codecs.getincrementaldecoder('utf8')(errors='replace')
        count = 0
        pending = ''
        cancelled = False
        disconnected = False
        while True:
            row = self.get()
            if row.startswith(b'DONE '):
                break
            parts = row.split()
            if parts[0]!=b'T':
                raise RuntimeError('Ошибка протокола выдачи')
            count += 1
            if cancelled:
                continue
            # Пакетный HTTP-клиент мог выйти по тайм-ауту, пока ни одного
            # байта ответа ещё не записано. После отмены вычитываем канал
            # до DONE, чтобы следующий запрос начал с чистого протокола.
            if abandoned and count%8==1 and abandoned():
                self.cancel()
                cancelled=disconnected=True
                continue
            token = int(parts[1])
            data = bytes.fromhex(parts[2].decode()) if len(parts)>2 else self.fmt.special.get(token,'').encode()
            pending += reader.decode(data)
            end = min((pending.index(s) for s in stops if s in pending),default=-1)
            if end>=0:
                pending = pending[:end]
                cancelled = True
            hold = 0 if cancelled else max((k for s in stops for k in range(1,len(s))
                                      if pending.endswith(s[:k])),default=0)
            cut = len(pending)-hold
            if cut:
                try:
                    publish(pending[:cut],False)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    cancelled = disconnected = True
                pending = pending[cut:]
            if cancelled:
                self.cancel()
        if not disconnected:
            publish(pending+reader.decode(b'',final=True), True)
        eos,t = parse_done(row,count,max_depth=7,context=self.profile.context,
                           max_proposals=self.profile.max_proposals)
        if visual:
            t['image_ms']=image_ms
            t['ttft_ms']+=image_ms
            t['total_ms']+=image_ms
        t.update(wall_ms=(time.monotonic()-start)*1000,seed=seed,
                 prompt_n=len(ids),cache_n=t.get("prefix_hit",0),predicted_n=count,predicted_per_second=t['tokens_per_second'],
                 prompt_ms=t['ttft_ms'],predicted_ms=t['decode_ms'])
        if self.record:
            self.record(t)
        if disconnected:
            raise BrokenPipeError()
        usage = dict(prompt_tokens=len(ids), completion_tokens=count,total_tokens=len(ids)+count)
        finish = 'tool_calls' if answer and answer.calls else 'stop' if eos or cancelled else 'length'
        return finish,t,usage


class Local(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, port, session, abort_on_eof=False):
        self.session = session
        self.abort_on_eof = abort_on_eof
        super().__init__(('127.0.0.1',port), Handler)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def local(self):
        port = self.server.server_port
        host = self.headers.get('Host','')
        return (host in (f'127.0.0.1:{port}',f'localhost:{port}') and
                self.headers.get('Origin') in (None,'http://'+host))

    def headers_for(self, code, typ, size=None):
        self.send_response(code)
        self.send_header('Content-Type',typ+'; charset=utf-8')
        self.send_header('Connection','close')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        if size is not None:
            self.send_header('Content-Length',str(size))
        self.end_headers()

    def reply(self, body, code=200):
        data = as_json(body).encode()
        self.headers_for(code,'application/json',len(data))
        self.wfile.write(data)

    def error(self, code, text):
        self.reply(dict(error=dict(message=text,type='invalid_request_error' if code<500 else 'server_error',code=code)),code)

    def do_GET(self):
        if not self.local():
            return self.error(403,'Только локальные запросы')
        s = self.server.session
        p = s.profile
        path = urlsplit(self.path).path
        if path in ASSETS:
            name,typ = ASSETS[path]
            body = (WEB/name).read_bytes()
            if name in ('app.js','index.html'):
                data=body.decode().replace('hoshiro-qwen4-mid',p.name).replace('Qwen4 Mid',p.title)
                data=data.replace('4096',str(p.context))
                data=data.replace('На входах от 2052 токенов включается прямая генерация без черновика.',
                                  f'Глубина DFlash2 — {p.depth}.' if p.depth else 'Черновик отключён.')
                data=data.replace('>DFlash2<', f'>DFlash2 D{p.depth}<' if p.depth else '>D0<')
                if name=='index.html':
                    if p.dynamic_kv:
                        data=data.replace(f'Контекст — {p.context} токенов вместе с историей.',
                            'Авто 1М. Контекст растёт шагом 16К. До 64К кеш остаётся на GPU, если есть место. '
                            'Далее он переходит в оперативную память. Доступная длина зависит от свободной RAM.')
                    ext=(f'<script src="/v4.js" defer data-vision="{int(p.vision)}" '
                         f'data-family="{p.family}" data-effort="{p.effort}" '
                         f'data-temp="{float(p.defaults["temperature"])}"></script>')
                    data=data.replace('<script src="/app.js"',ext+'<script src="/app.js"')
                    data=data.replace('Температура — 0. ','').replace(' Используй temperature = 0.','')
                    data=data.replace('шаблон Qwen4','шаблон модели')
                body=data.encode()
            self.headers_for(200,typ,len(body))
            return self.wfile.write(body)
        if path=='/health':
            ready=s.p.poll() is None
            return self.reply(dict(status='ok' if ready else 'error',ready=ready,busy=s.lock.locked(),
                                   model=p.name,context=p.context,device='CUDA · '+p.title,
                            context_mode='auto' if p.dynamic_kv else 'fixed',
                            **(dict(context_step=AUTO_STEP,gpu_context_limit=GPU_CONTEXT) if p.dynamic_kv else {})),200 if ready else 503)
        if path=='/props':
            return self.reply(dict(model_path=p.name,chat_template=s.fmt.source,total_slots=1,
                                   default_generation_settings=dict(n_ctx=p.context,params=p.defaults)))
        if path=='/v1/models':
            return self.reply(dict(object='list',data=[p.info]))
        if path=='/v1/models/'+p.name:
            return self.reply(p.info)
        return self.error(404,'Путь не найден')

    def do_POST(self):
        if not self.local():
            return self.error(403,'Только локальные запросы')
        s = self.server.session
        p = s.profile
        path = urlsplit(self.path).path
        if path not in ('/v1/chat/completions','/v1/completions','/tokenize','/apply-template'):
            return self.error(404,'Путь не найден')
        started = False
        try:
            if self.headers.get('Transfer-Encoding') or self.headers.get_content_type()!='application/json':
                return self.error(415,'Нужен application/json')
            length=int(self.headers.get('Content-Length',0))
            if not 0<length<=(2**24 if p.vision or p.context>131072 else 2**21):
                return self.error(413,'Неверная длина запроса')
            req=json.loads(self.rfile.read(length))
            if not isinstance(req,dict):
                fail('Нужен объект JSON')
            if hasattr(select,'poll'):
                gone=select.poll()
                mask=select.POLLERR|select.POLLHUP
                # Обычный HTTP-клиент вправе закрыть только запись.
                if self.server.abort_on_eof:
                    mask|=getattr(select,'POLLRDHUP',0)
                gone.register(self.connection,mask)
                def abandoned():
                    return bool(gone.poll(0))
            else:
                # На Windows недоступен poll. Разрыв также обнаруживается
                # при очередной записи потока SSE.
                def abandoned():
                    return bool(select.select([],[],[self.connection],0)[2])
            with s.lock:
                if abandoned():return
                if path=='/tokenize':
                    return self.reply(dict(tokens=s.encode(req['content'])))
                if path=='/apply-template':
                    return self.reply(dict(prompt=s.fmt.render(req,p.effort)))
                raw=path=='/v1/completions'
                prompt=req.get('prompt')
                if raw and isinstance(prompt,list) and prompt and isinstance(prompt[0],(str,list)):
                    result=groups.complete(s,req)
                    return self.reply(dict(id='cmpl-'+secrets.token_hex(8),object='text_completion',
                                           created=int(time.time()),model=p.name,**result))
                stream=bool(req.get('stream'))
                stop=req.get('stop') or []
                if isinstance(stop,str):
                    stop=[stop]
                if not isinstance(stop,list) or len(stop)>32 or not all(isinstance(t,str) and 1<=len(t)<=256 for t in stop):
                    fail('Неверные строки остановки')
                prepared=s.prepare(req,raw)
                answer=prepared[-1]
                extra=[]
                envelope=dict(id=('cmpl-' if raw else 'chatcmpl-')+secrets.token_hex(8),
                              object='text_completion' if raw else ('chat.completion.chunk' if stream else 'chat.completion'),
                              created=int(time.time()),model=p.name)
                def event(data):
                    self.wfile.write(('data: '+as_json(data)+'\n\n').encode())
                    self.wfile.flush()
                def chunk(delta, reason=None, **meta):
                    choice=dict(index=0,finish_reason=reason)
                    if raw:
                        choice['text']=delta.get('content','')
                    else:
                        choice['delta']=delta
                    event(dict(envelope,choices=[choice],**meta))
                if stream:
                    self.headers_for(200,'text/event-stream')
                    started=True
                    chunk({} if raw else {'role':'assistant'})
                def publish(text, final):
                    if raw:
                        if stream and text:
                            chunk(dict(content=text))
                        else:
                            extra.append(text)
                    else:
                        output,thinking=answer.append(text,final)
                        if stream and thinking:
                            chunk(dict(reasoning_content=thinking))
                        if stream and output:
                            chunk(dict(content=output))
                reason,t,usage=s.run(prepared,publish,stop,abandoned)
                if stream:
                    if not raw and answer.calls:
                        chunk(dict(tool_calls=[dict(c,index=i) for i,c in enumerate(answer.calls)]))
                    chunk({},reason,timings=t)
                    if (req.get('stream_options') or {}).get('include_usage'):
                        event(dict(envelope,choices=[],usage=usage,timings=t))
                    self.wfile.write(b'data: [DONE]\n\n')
                    self.wfile.flush()
                else:
                    choice=dict(index=0,finish_reason=reason)
                    if raw:
                        choice['text']=''.join(extra)
                    else:
                        msg=dict(role='assistant',content=answer.text)
                        if answer.reasoning:
                            msg['reasoning_content']=answer.reasoning
                        if answer.calls:
                            msg['tool_calls']=answer.calls
                        choice['message']=msg
                    self.reply(dict(envelope,choices=[choice],usage=usage,timings=t))
        except (BrokenPipeError,ConnectionResetError):
            return
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            if not started:
                self.error(400,str(exc)[:280])
        except Exception as exc:
            if not started:
                self.error(500,'Ошибка выполнения '+type(exc).__name__)
