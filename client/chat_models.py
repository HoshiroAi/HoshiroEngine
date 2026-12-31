# SPDX-License-Identifier: Apache-2.0
"""Текстовые форматы GGUF. Выполнение инструментов остаётся на стороне клиента."""
from __future__ import annotations

import hashlib
import html
import json
import re
import subprocess
import time
from pathlib import Path

TEMPLATES = {
    'qwen4': 'fa5c7fb06ab489f810663114f507c0473460162d89721c3b6b85081a1b65da4f',
    'qwen38': 'c3cf9e34abf4f9e36c2d72165aa9c132d3e2a725b6c2586aaa3a8af9d7a81041',
    'glimmer': 'ea996e9c9830d740c1527fbd51a3dd88ef2633bbfce9a6e969b2d617af5f5be3',
    'inkling': '53a9035f3255945704b5857657cfb00c1165090c0641c4f782a0cbf268cc16dc',
}


def fail(message):
    raise ValueError(message)


def as_json(value, **kwargs):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, **kwargs)


def render_data(messages):
    if not isinstance(messages, list) or not messages:
        fail('Нужны сообщения')
    out = []
    for msg in messages:
        if not isinstance(msg, dict) or msg.get('role') not in ('user', 'assistant', 'tool', 'system', 'developer'):
            fail('Неизвестная роль')
        data = msg.copy()
        value = msg.get('content') or ''
        if isinstance(value, list):
            parts = []
            for part in value:
                if isinstance(part,dict) and part.get('type') in ('text','input_text') and isinstance(part.get('text'),str):
                    parts.append(dict(type='text', text=part['text']))
                elif (isinstance(part,dict) and part.get('type') in ('image','image_url','input_image')
                      and msg['role']=='user'):
                    parts.append(dict(type='image'))
                else:
                    fail('Неподдерживаемая часть сообщения')
            value = parts if any(p['type']=='image' for p in parts) else ''.join(p['text'] for p in parts)
        if not isinstance(value, (str,list)):
            fail('Тип сообщения')
        data['content'] = value
        if data.get('tool_calls'):
            items = []
            for call in data['tool_calls']:
                fn = call['function'].copy()
                args = fn.get('arguments') or {}
                fn['arguments'] = json.loads(args) if isinstance(args, str) else args
                if not isinstance(fn['arguments'], dict):
                    fail('Аргументы функции должны быть объектом')
                items.append(dict(call, function=fn))
            data['tool_calls'] = items
        out.append(data)
    return out


class Format:
    def __init__(self, family, source, special):
        from jinja2.sandbox import ImmutableSandboxedEnvironment
        if hashlib.sha256(source).hexdigest() != TEMPLATES[family]:
            fail('Шаблон GGUF не соответствует выбранной ревизии')
        self.source = source.decode()
        self.family = family
        self.special = special
        env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True, autoescape=False)
        env.globals.update(raise_exception=fail, strftime_now=time.strftime)
        env.filters['tojson'] = as_json
        # В разметке обучения generation выделяет токены ассистента.
        # Убираем только директивы, сохраняя значимые пробелы.
        body = re.sub(r'(\{%-?\s*)(?:end)?generation(\s*-?%\})', r'\1set _mask = false\2', self.source)
        self.template = env.from_string(body)

    @classmethod
    def load(cls, family: str, tokenizer: Path, model: Path):
        raw = subprocess.check_output([tokenizer, model], input=b'J 1\n', timeout=60, stderr=subprocess.PIPE)
        fields = raw.decode('ascii').split()
        if len(fields) < 2 or fields[0] != 'OK':
            fail('Нужен токенизатор с чтением шаблона GGUF')
        markers = {}
        for pair in fields[2:]:
            key, value = pair.split('=', 1)
            markers[int(key)] = bytes.fromhex(value).decode()
        return cls(family, bytes.fromhex(fields[1]), markers)

    def render(self, request, default):
        options = request.get('chat_template_kwargs') or {}
        effort = options.get('reasoning_effort', request.get('reasoning_effort', default))
        thinking = options.get('enable_thinking', request.get('enable_thinking', True))
        if not thinking or effort in ('none', 'off'):
            effort = 'off'
        if self.family == 'glimmer' and effort == 'off':
            fail('У Glimmer минимальный reasoning_effort равен low')
        if self.family == 'qwen38':
            effort = {'high': 'xhigh', 'off': 'low'}.get(effort, effort)
            thinking = thinking and options.get('reasoning_effort', request.get('reasoning_effort', default)) not in ('off','none')
        elif self.family == 'inkling' and effort == 'off':
            effort = 'none'
        elif self.family == 'qwen4' and effort == 'medium':
            effort = 'high'
        tools = [] if request.get('tool_choice') == 'none' else request.get('tools') or []
        if not isinstance(tools, list):
            fail('Нужен массив tools')
        preserve = options.get('preserve_thinking', options.get('preserve_reasoning', True))
        messages=render_data(request.get('messages'))
        if messages[-1]['role']=='user':
            prefix=[]
            if request.get('review'):
                prefix.append('Перед ответом перепроверь расчёты и единицы измерения. Округляй только в конце.')
            if (request.get('response_format') or {}).get('type')=='json_object':
                prefix.append('Ответ должен содержать один объект JSON без разметки Markdown.')
            if prefix:
                intro='\n'.join(prefix)+'\n\n'
                if isinstance(messages[-1]['content'],list):
                    messages[-1]['content'].insert(0,dict(type='text',text=intro))
                else:messages[-1]['content']=intro+messages[-1]['content']
        text = self.template.render(
            messages=messages, tools=tools, add_generation_prompt=True,
            bos_token=self.special.get(200000, '') if self.family == 'glimmer' else '',
            reasoning_effort=effort, enable_thinking=thinking and effort not in ('off','none'),
            preserve_thinking=preserve, preserve_reasoning=preserve,
        )
        if self.family=='glimmer' and any(isinstance(m['content'],list) for m in messages):
            text=text.replace('<|patch|>','<|image_start|><|image|><|image_end|>')
        return text


def parameters(tools, name, pairs):
    fn = next((t.get('function', t) for t in tools if t.get('function', t).get('name') == name), {})
    props = fn.get('parameters', {}).get('properties', {})
    result = {}
    for key, raw in pairs:
        value = raw
        kind = props.get(key, {}).get('type')
        if kind != 'string':
            try:
                value = json.loads(raw)
            except ValueError:
                pass
        result[key] = value
    return result


def call(name, args, index):
    return dict(id=f'call_{index}', type='function', function=dict(name=name, arguments=as_json(args)))


class Answer:
    """Разделяем поля протокола нескольких диалектов без запуска кода ответа."""
    def __init__(self, family, prompt, tools):
        self.family, self.tools = family, tools or []
        self.reasoning = ''
        self.text = ''
        self.calls = []
        self.pending = ''
        self.channel = 'reasoning' if prompt.rstrip().endswith('<think>') else 'content'
        if family in ('glimmer', 'inkling'):
            self.channel = 'header'

    def append(self, value, final=False):
        before = (len(self.text), len(self.reasoning))
        self.pending += value
        if self.family.startswith('qwen'):
            self._qwen(final)
        elif self.family == 'glimmer':
            self._glimmer(final)
        else:
            self._inkling(final)
        return self.text[before[0]:], self.reasoning[before[1]:]

    def _put(self, value):
        if self.channel == 'content':
            self.text += value
        elif self.channel == 'reasoning':
            self.reasoning += value

    def _take(self, marker, final):
        if marker in self.pending:
            chunk, self.pending = self.pending.split(marker, 1)
            self._put(chunk)
            return True
        keep = 0 if final else next((i for i in range(len(marker)-1,0,-1)
                                    if self.pending.endswith(marker[:i])), 0)
        end = len(self.pending) - keep
        self._put(self.pending[:end])
        self.pending = self.pending[end:]
        return False

    def _qwen(self, final):
        while self.pending:
            if self.channel == 'reasoning':
                if not self._take('</think>', final):
                    return
                self.channel = 'content'
            elif self.channel == 'content':
                if not self.tools:
                    self._put(self.pending)
                    self.pending = ''
                    return
                if not self._take('<tool_call>', final):
                    return
                self.channel = 'tool'
            else:
                if '</tool_call>' not in self.pending and not final:
                    return
                raw, _, self.pending = self.pending.partition('</tool_call>')
                match = re.search(r'<function=([^>\n]+)>(.*?)</function>', raw, re.S)
                if match:
                    name = match[1].strip()
                    pairs = re.findall(r'<parameter=([^>\n]+)>\n?(.*?)\n?</parameter>', match[2], re.S)
                    args = parameters(self.tools, name, pairs)
                    self.calls.append(call(name, args, len(self.calls)))
                else:
                    try:
                        obj = json.loads(raw)
                        self.calls.append(call(obj['name'], obj['arguments'], len(self.calls)))
                    except (ValueError, KeyError, TypeError):
                        self.text += '<tool_call>' + raw + '</tool_call>'
                self.channel = 'content'

    def _glimmer(self, final):
        while self.pending:
            if self.channel == 'header':
                if '<|message|>' not in self.pending:
                    return
                header, self.pending = self.pending.split('<|message|>', 1)
                who = header.rsplit('to=', 1)[-1].strip()
                self.channel = {'self':'reasoning', 'user':'content', 'commentary':'content'}.get(who,'tool')
            elif self.channel == 'tool':
                if '<|eom|>' not in self.pending and not final:
                    return
                body, _, self.pending = self.pending.partition('<|eom|>')
                items = re.findall(r'<atem:invoke name="([^"]+)">(.*?)</atem:invoke>', body,re.S)
                for name, value in items:
                    pairs = re.findall(r'<atem:parameter name="([^"]+)">(.*?)</atem:parameter>',value,re.S)
                    args = parameters(self.tools, name, [(k,html.unescape(v)) for k,v in pairs])
                    self.calls.append(call(name,args,len(self.calls)))
                if not items:
                    self.text += body
                self.channel = 'header'
            else:
                if not self._take('<|eom|>', final):
                    return
                self.channel = 'header'

    def _inkling(self, final):
        while self.pending:
            if self.channel == 'header':
                match = re.search(r'<\|content_(thinking|text|invoke_tool_json)\|>', self.pending)
                if not match:
                    return
                self.pending = self.pending[match.end():]
                self.channel = {'thinking':'reasoning','text':'content','invoke_tool_json':'tool'}[match[1]]
            elif self.channel == 'tool':
                if '<|end_message|>' not in self.pending and not final:
                    return
                raw, _, self.pending = self.pending.partition('<|end_message|>')
                try:
                    obj = json.loads(raw)
                    self.calls.append(call(obj['name'], obj['args'], len(self.calls)))
                except (ValueError, KeyError, TypeError):
                    self.text += raw
                self.channel = 'header'
            else:
                if not self._take('<|end_message|>', final):
                    return
                self.channel = 'header'
