#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Локальный API для одной резидентной модели Qwen4 Mid."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import select
import signal
import socket
import threading
import time
import uuid
from urllib.parse import urlsplit
import math
REVIEW='Перед ответом перепроверь каждый расчёт и единицы измерения. Округляй только в конце. Соблюдай заданный формат ответа.'
USER='<|im_start|>user\n'
END='<|im_end|>\n<|im_start|>assistant\n<think>'
def is_object(text):
    """Строгий разбор всего ответа. Поля и их правильность здесь неизвестны."""
    def pairs(items):
        obj=dict(items)
        if len(obj)!=len(items):
            raise ValueError('повтор ключа')
        return obj
    def finite(value):
        n=float(value)
        if not math.isfinite(n):
            raise ValueError('значение вне диапазона')
        return n
    try:
        return type(json.loads(text.decode('utf-8'),object_pairs_hook=pairs,
                               parse_constant=finite,parse_float=finite)) is dict
    except (ValueError,RecursionError,OverflowError):
        return False

NAME='hoshiro-qwen4-mid'
MODEL={'id':NAME,'object':'model','created':int(time.time()),'owned_by':'hoshiro'}
WEB=Path(__file__).with_name('web')
ASSETS={'/':('index.html','text/html'),'/app.js':('app.js','text/javascript'),
        '/style.css':('style.css','text/css')}


def require(ok,msg):
    if not ok:
        raise ValueError(msg)


def render(messages,default,review):
    require(type(messages) is list and 1<=len(messages)<=256,'Нужен массив messages')
    system=[]
    dialog=[]
    for msg in messages:
        require(type(msg) is dict and not msg.get('tool_calls'),'Поддерживаются только текстовые сообщения')
        role=msg.get('role')
        text=msg.get('content')
        if type(text) is list:
            require(all(type(item) is dict and item.get('type')=='text'
                        and type(item.get('text')) is str for item in text),'Поддерживается только текст')
            text=''.join(item['text'] for item in text)
        require(type(text) is str and text.strip() and '<|' not in text,'Пустой текст или служебный тег')
        if role in ('system','developer') and not dialog:
            system.append(text)
        else:
            require(role in ('user','assistant'),'Роль сообщения не поддерживается')
            dialog.append((role,text))
    require(dialog and dialog[-1][0]=='user','Завершите запрос сообщением user')
    prefix='<|im_start|>system\n'+'\n\n'.join(system)+'<|im_end|>\n' if system else default
    for role,text in dialog[:-1]:
        prefix+='<|im_start|>'+role+'\n'+text+'<|im_end|>\n'
    return prefix+USER+(REVIEW+'\n\n' if review else '')+dialog[-1][1]+END


def chat_limit(req, limit, count):
    # Встроенный чат задаёт верхнюю границу ответа. В обычном API
    # запрошенный резерв остаётся строгим и проверяется исполнителем.
    if not req.get('fit_context', False):
        return limit
    require(0 < count < 4096, 'В контексте нет места для ответа. Сократите сообщение или начните новый чат.')
    return min(limit, 4096 - count)


def validate(req):
    require(req.get('model')==NAME,'Неизвестная модель')
    require(type(req.get('stream',False)) is bool and type(req.get('review',False)) is bool,
            'stream и review должны быть логическими')
    options=req.get('stream_options') or {}
    require(type(options) is dict and type(options.get('include_usage',False)) is bool,'Неверный stream_options')
    require(not (req.get('max_completion_tokens') is not None and req.get('max_tokens') is not None),
            'Укажите один лимит генерации')
    limit=req.get('max_completion_tokens')
    if limit is None:limit=req.get('max_tokens')
    if limit is None:limit=2048
    require(type(limit) is int and 1<=limit<=4096,'Допустимый лимит от 1 до 4096 токенов')
    require(req.get('temperature') in (None,0) and req.get('top_p') in (None,1)
            and req.get('n') in (None,1) and not req.get('presence_penalty')
            and not req.get('frequency_penalty') and not req.get('logit_bias'),
            'Доступен жадный выбор, temperature=0, top_p=1, n=1')
    require(not any(req.get(k) for k in ('tools','functions','logprobs','audio','store'))
            and req.get('tool_choice') in (None,'none') and req.get('modalities') in (None,['text']),
            'Инструменты, хранение и мультимодальность не поддерживаются')
    fmt=req.get('response_format') or {'type':'text'}
    require(type(fmt) is dict and fmt.get('type') in ('text','json_object'),'Нужен text или json_object')
    stop=req.get('stop')
    if stop is None:stop=[]
    if type(stop) is str:stop=[stop]
    require(type(stop) is list and len(stop)<=4 and all(type(x) is str and 0<len(x)<=256 for x in stop),
            'stop должен содержать до четырёх непустых строк')
    strict=fmt['type']=='json_object'
    require(not strict or not stop,'Для объекта JSON уберите stop')
    return limit,strict,stop,options.get('include_usage',False)


class Cut:
    """Не передавать клиенту даже начало стоп-строки из соседнего пакета."""
    def __init__(self,stops):
        self.stops=stops
        self.pending=''
        self.stopped=False

    def add(self,text,final=False):
        if self.stopped:return ''
        self.pending+=text
        s=self.pending
        pos=min((s.index(t) for t in self.stops if t in s),default=None)
        if pos is not None:
            self.stopped=True
            self.pending=''
            return s[:pos]
        k=0
        if not final:
            for t in self.stops:
                for i in range(min(len(t)-1,len(s)),k,-1):
                    if s.endswith(t[:i]):
                        k=i
                        break
        self.pending=s[len(s)-k:]
        return s[:len(s)-k]


def pack(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()


class LocalServer(ThreadingHTTPServer):
    def __init__(self,port,engine,prefix,encode,close_id,*,defer_listen=False,device_label=None):
        super().__init__(('127.0.0.1',port),Handler,bind_and_activate=not defer_listen)
        if defer_listen:
            # Резервируем порт до загрузки. Слушать разрешено после проверки весов.
            try:self.server_bind()
            except BaseException:
                self.server_close()
                raise
        self.engine=engine
        self.prefix=prefix
        self.encode=encode
        self.close_id=close_id
        self.device_label=device_label
        self.busy=threading.Lock()

    def options(self,req):
        return None

    def metrics(self,ids,result,options):
        return {k:self.engine.timings[k] for k in ('ttft_ms','decode_ms','total_ms','tokens_per_second')
                if k in self.engine.timings}

    def handle_error(self,*_):
        # Не журналируем запросы и ответы пользователей.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version='Hoshiro'
    sys_version=''

    def log_message(self,*_):pass

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def headers_for(self,status,typ,length=None):
        self.send_response(status)
        self.send_header('Content-Type',typ+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        if length is not None:self.send_header('Content-Length',str(length))
        self.end_headers()

    def reply(self,obj,status=200):
        data=pack(obj)
        self.headers_for(status,'application/json',len(data))
        self.wfile.write(data)

    def error(self,status,message):
        typ={429:'rate_limit_error',503:'server_error',500:'server_error'}.get(status,'invalid_request_error')
        self.reply({'error':{'message':message,'type':typ,'param':None,'code':None}},status)

    def local(self):
        hosts=[f'{name}:{self.server.server_port}' for name in ('127.0.0.1','localhost')]
        host=self.headers.get('Host')
        if host not in hosts or self.headers.get('Origin') not in (None,'http://'+host):
            self.error(403,'Только локальные запросы')
            return False
        return True

    def do_GET(self):
        if not self.local():return
        path=urlsplit(self.path).path
        if path in ASSETS and WEB.is_dir():
            name,typ=ASSETS[path]
            data=(WEB/name).read_bytes()
            self.headers_for(200,typ,len(data))
            self.wfile.write(data)
        elif path=='/v1/models':
            self.reply({'object':'list','data':[MODEL]})
        elif path=='/v1/models/'+NAME:self.reply(MODEL)
        elif path=='/health':
            ready=self.server.engine.p.poll() is None
            status=dict(ready=ready,busy=self.server.busy.locked(),model=NAME,context=4096)
            if self.server.device_label:
                status['device']=self.server.device_label
            self.reply(status,200 if ready else 503)
        else:self.error(404,'Путь не найден')

    def do_POST(self):
        if not self.local():return
        path=urlsplit(self.path).path
        raw=path=='/v1/completions'
        if not raw and path!='/v1/chat/completions':
            return self.error(404,'Путь не найден')
        if self.headers.get_content_type()!='application/json':
            return self.error(415,'Нужен Content-Type application/json')
        try:
            require(not self.headers.get('Transfer-Encoding'),'Нужен Content-Length')
            length=int(self.headers.get('Content-Length','0'))
            require(0<length<=131072,'Нужен запрос до 128 КиБ')
            data=self.rfile.read(length)
            require(len(data)==length and is_object(data),'Нужен корректный объект JSON')
            req=json.loads(data)
            limit,strict,stops,usage=validate(req)
            require(type(req.get('fit_context',False)) is bool and not (raw and req.get('fit_context')),
                    'fit_context доступен для чата и должен быть логическим')
            depth=req.get('draft_depth')
            if depth is not None:
                require(type(depth) is int and depth in range(4),'draft_depth от 0 до 3')
                require(getattr(self.server.engine,'widths',False),'Нужна сборка с --widths')
            compare=self.server.options(req)
            if raw:
                text=req.get('prompt')
                require(type(text) is str and text and not strict and not req.get('echo') and
                        not req.get('suffix') and req.get('best_of',1)==1,'Нужен один текстовый prompt без echo и suffix')
            else:
                text=render(req.get('messages'),self.server.prefix,req.get('review',False))
            text.encode('utf-8')
        except (ValueError,TypeError,OverflowError,RecursionError) as e:
            return self.error(400,str(e) if type(e) is ValueError else 'Проверьте параметры запроса')
        if not self.server.busy.acquire(False):
            return self.error(429,'Модель уже отвечает. Повторите запрос позже.')
        try:
            if self.server.engine.p.poll() is not None:
                return self.error(503,'Движок остановился')
            try:
                if hasattr(self.server.engine,'admit_depth'):
                    self.server.engine.admit_depth(depth)
                ids=self.server.encode(text)
                limit=chat_limit(req,limit,len(ids))
                if hasattr(self.server.engine,'admit'):
                    self.server.engine.admit(ids,limit)
            except ValueError as e:return self.error(400,str(e))
            self.complete(ids,limit,strict,stops,req.get('stream',False),usage,depth,compare,raw)
        finally:
            self.server.busy.release()

    def complete(self,ids,limit,strict,stops,stream,include_usage,depth,compare,raw):
        engine=self.server.engine
        common=dict(id='chatcmpl-'+uuid.uuid4().hex,created=int(time.time()),model=NAME)
        if raw:
            common.update(id='cmpl-'+uuid.uuid4().hex)
        cut=Cut(stops)
        pieces=[]
        disconnected=False
        cancelled=False
        if hasattr(select,'poll'):
            poll=select.poll()
            poll.register(self.connection,select.POLLRDHUP|select.POLLHUP|select.POLLERR)
            def peer_closed():
                return bool(poll.poll(0))
        else:
            # В WinSock нет poll/POLLRDHUP. Не забираем следующий запрос
            # с живого соединения, проверяем только EOF или сброс сокета.
            def peer_closed():
                try:
                    ready,_,broken=select.select([self.connection],[],[self.connection],0)
                    return bool(broken or (ready and not self.connection.recv(1,socket.MSG_PEEK)))
                except OSError:
                    return True

        def event(obj):
            nonlocal disconnected
            if disconnected:return
            try:self.wfile.write(b'data: '+(pack(obj) if obj is not None else b'[DONE]')+b'\n\n')
            except OSError:disconnected=True

        def chunk(delta,finish=None):
            value=dict(**common,object='chat.completion.chunk',
                       choices=[dict(index=0,delta=delta,finish_reason=finish)])
            if raw:
                value['object']='text_completion'
                value['choices']=[dict(index=0,text=delta.get('content',''),finish_reason=finish,logprobs=None)]
            if include_usage:value['usage']=None
            event(value)

        def progress(_):
            nonlocal disconnected,cancelled
            if peer_closed():disconnected=True
            if (disconnected or cut.stopped) and not cancelled:
                cancelled=True
                if hasattr(signal,'SIGUSR1'):
                    engine.p.send_signal(signal.SIGUSR1)
                else:
                    engine.guard.cancel()

        def emit(s):
            part=cut.add(s)
            if part:
                pieces.append(part)
                if stream and not strict:chunk({'content':part})

        if stream:
            self.headers_for(200,'text/event-stream')
            chunk({'role':'assistant','content':''})
        try:
            result,_,_,eos=engine.generate(ids,limit,strict,emit,progress,depth=depth,**({"raw":True} if raw else {}))
        except Exception:
            msg='Ошибка генерации. Проверьте ресурсы движка.'
            if not stream:return self.error(503,msg)
            event({'error':{'message':msg,'type':'server_error'}})
            return event(None)
        if disconnected:return
        rest=cut.add('',True)
        pieces.append(rest)
        content=''.join(pieces)
        end='stop' if cut.stopped or eos else 'length'
        if strict and not is_object(content.encode()):
            msg='Модель не выдала полный объект JSON. Уточните формат или увеличьте лимит.'
            if not stream:return self.error(422,msg)
            event({'error':{'message':msg,'type':'invalid_response'}})
            return event(None)
        hidden=0 if raw else result.index(self.server.close_id)+1 if self.server.close_id in result else len(result)
        timings=self.server.metrics(ids,result,compare)
        stats=dict(prompt_tokens=len(ids),completion_tokens=len(result),total_tokens=len(ids)+len(result),
                   completion_tokens_details={'reasoning_tokens':hidden})
        if stream:
            if strict:chunk({'content':content})
            elif rest:chunk({'content':rest})
            chunk({},end)
            if include_usage:
                event(dict(**common,object='chat.completion.chunk',choices=[],usage=stats,timings=timings))
            event(None)
        else:
            if raw:
                return self.reply(dict(**common,object='text_completion',choices=[dict(index=0,text=content,
                                       logprobs=None,finish_reason=end)],usage=stats,timings=timings))
            message=dict(role='assistant',content=content)
            self.reply(dict(**common,object='chat.completion',choices=[dict(index=0,message=message,
                            finish_reason=end)],usage=stats,timings=timings))
