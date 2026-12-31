#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Два запроса к локальному серверу с опубликованными синтетическими ID Qwen4."""
from __future__ import annotations

import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import time


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def inputs(task):
    fixture = json.loads(Path(__file__).with_name(task + '.json').read_bytes())
    if task == 'context':
        raw = Path(__file__).with_name('context.ids').read_bytes()
        check(sha256(raw).hexdigest() == fixture['ids_file_sha256'], 'Повреждён файл context.ids')
        ids = [int(x) for x in raw.strip().split(b',')]
        check(len(ids) == fixture['length'] == 3984, 'Повреждена длина входа')
        digest = sha256(','.join(map(str, ids)).encode('ascii')).hexdigest()
        check(digest == fixture['sha256'] and all(0 <= x < 248320 for x in ids), 'Повреждён вход')
        return ids, 4096, digest
    if task == 'code':
        ids = fixture['base']
    else:
        base = fixture['base']
        check(len(base) == 171, 'Неверная длина исходного фрагмента')
        ids = [base[(i + i // 171) % 171] for i in range(3984)]
    digest = sha256(','.join(map(str, ids)).encode('ascii')).hexdigest()
    check(digest == fixture['sha256'] and len(ids) == fixture['input_tokens'], 'Повреждён вход')
    check(all(type(x) is int and 0 <= x < 248320 for x in ids), 'Недопустимый ID')
    return ids, fixture['context'], digest


def measure(port, ids, model, llama):
    # Отсчёт начинается перед отправкой HTTP-запроса. Токенизация исключена.
    body = dict(prompt=ids, temperature=0, seed=42, stream=True, cache_prompt=False)
    if llama:
        body.update(n_predict=96, ignore_eos=True, return_tokens=True, special=True)
    else:
        body.update(max_tokens=96, model=model)
    raw = json.dumps(body).encode()
    client = HTTPConnection('127.0.0.1', port, timeout=180)
    first, timers, complete = None, None, False
    try:
        start = time.monotonic_ns()
        client.request('POST', '/completion' if llama else '/v1/completions',
                       raw, {'Content-Type': 'application/json'})
        response = client.getresponse()
        check(response.status == 200, f'Сервер ответил HTTP {response.status}')
        for line in response:
            if not line.startswith(b'data:'):
                continue
            packet = line[5:].strip()
            if packet == b'[DONE]':
                complete = True
                break
            row = json.loads(packet)
            if llama:
                produced = row.get('tokens') or row.get('content')
                complete = complete or bool(row.get('stop'))
            else:
                produced = row.get('choices') and row['choices'][0].get('text')
            if first is None and produced:
                first = time.monotonic_ns()
            if 'timings' in row:
                timers = row['timings']
        finish = time.monotonic_ns()
    finally:
        client.close()
    check(complete and timers and first is not None, 'Ответ не завершён или не получены счётчики')
    check(timers.get('cache_n') == 0 and not timers.get('prefix_hit'), 'Нужен сброс кеша префикса')
    check(timers.get('prompt_n') == len(ids), 'Сервер изменил входные ID или их количество')
    check(timers.get('predicted_n') == 96, 'Генерация остановлена раньше 96 токенов')
    return dict(ttft_ms=round((first-start)/1e6, 2), input_tps=round(len(ids)*1e9/(first-start), 2),
                decode_tps=round(95e9/(finish-first), 2), total_ms=round((finish-start)/1e6, 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task', choices=['code', 'long', 'context'])
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--llama', action='store_true', help='Для серверов с /completion и возвратом ID')
    parser.add_argument('--ids', action='store_true', help='Только напечатать вектор ID в JSON')
    args = parser.parse_args()
    ids, context, digest = inputs(args.task)
    if args.ids:
        print(json.dumps(ids))
        return
    check(0 < args.port < 65536, 'Некорректный номер порта')
    model = None
    if not args.llama:
        client = HTTPConnection('127.0.0.1', args.port, timeout=15)
        try:
            client.request('GET', '/health')
            ready = json.load(client.getresponse())
        finally:
            client.close()
        check(ready['ready'] and ready['model'] == 'hoshiro-qwen4-v4-mid', 'Нужен сервер с Qwen4 V4-Mid')
        check(ready['context'] == context, f'Запустите сервер с --ctx-size {context}')
        model = ready['model']
        client = HTTPConnection('127.0.0.1', args.port, timeout=15)
        try:
            client.request('GET', '/v1/models/' + model)
            info = json.load(client.getresponse())
        finally:
            client.close()
        check(info['draft_depth'] == 3 and not info['vision'], 'Ожидаются --depth 3 --no-vision')
    print(f'{args.task} · {len(ids)} + 96 · SHA-256 {digest}', flush=True)
    for label in ('first', 'repeat'):
        print(json.dumps(dict(phase=label, **measure(args.port, ids, model, args.llama))), flush=True)


if __name__ == '__main__':
    main()
