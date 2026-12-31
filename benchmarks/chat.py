#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Два запроса к локальному чату. TTFT и продолжительность измеряются у клиента."""
import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import time

MODEL = 'hoshiro-qwen4-v4-mid'
N = 96
MESSAGE_SHA256 = '8984a4342c0650dd5bf001d441c3394c2521d03c919f541ffa51f6fc28643286'


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def payload():
    data = json.loads(Path(__file__).with_name('chat.json').read_bytes())
    messages = json.dumps(data['messages'], sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    check(sha256(messages.encode()).hexdigest() == data['message_sha256'] == MESSAGE_SHA256,
          'Сообщение отличается от исходного')
    params = dict(seed=42, temperature=0, cache_prompt=False, max_tokens=N, reasoning_effort='off')
    check(all(data[key] == value for key, value in params.items()), 'Изменены параметры чата')
    return dict(messages=data['messages'], stream=True, **params, model=MODEL,
                chat_template_kwargs=dict(enable_thinking=False), stream_options=dict(include_usage=True))


def get(port, endpoint):
    client = HTTPConnection('127.0.0.1', port, timeout=15)
    try:
        client.request('GET', endpoint)
        with client.getresponse() as response:
            check(response.status == 200, f'HTTP {response.status} при запросе {endpoint}')
            return json.loads(response.read(1 << 20))
    finally:
        client.close()


def parse(reader, start):
    first = usage = timers = finish = None
    size = 0
    while True:
        line = reader.readline(1 << 20)
        check(line.endswith(b'\n'), 'Поток оборван')
        size += len(line)
        check(size < 16 << 20, 'Слишком большой поток')
        if not line.startswith(b'data:'):
            continue
        chunk = line[5:].strip()
        if chunk == b'[DONE]':
            break
        row = json.loads(chunk)
        check('error' not in row, 'Ошибка в потоке')
        timers = row.get('timings') or timers
        usage = row.get('usage') or usage
        if not row.get('choices'):
            continue
        check(len(row['choices']) == 1, 'Нужен один вариант ответа')
        choice = row['choices'][0]
        finish = choice.get('finish_reason') or finish
        delta = choice.get('delta', {})
        check(not any(delta.get(k) for k in ('reasoning', 'reasoning_content', 'tool_calls')),
              'В ответе есть рассуждения или вызов инструмента')
        part = delta.get('content')
        if part:
            check(isinstance(part, str), 'Нужен текстовый ответ')
            if first is None:
                first = time.monotonic_ns()

    end = time.monotonic_ns()
    check(first and start < first < end, 'Пустой ответ')
    check(usage and finish == 'length' and usage.get('completion_tokens') == N, 'Ожидалось 96 токенов')
    n = usage.get('prompt_tokens')
    check(n == 47 and usage.get('total_tokens') == n + N, 'Ожидалось 47 входных токенов')
    check(not (usage.get('completion_tokens_details') or {}).get('reasoning_tokens'), 'Есть скрытые токены')
    timers = timers or {}
    check(timers.get('prompt_n', n) == n and timers.get('predicted_n', N) == N, 'Счётчики не совпали')
    cache = (timers.get('cache_n'), (usage.get('prompt_tokens_details') or {}).get('cached_tokens'))
    observed = [v for v in cache if v is not None]
    check(observed and all(type(v) is int and v == 0 for v in observed) and not timers.get('prefix_hit'),
          'Есть повтор префикса или нет счётчика кеша')
    return dict(prompt_n=n, predicted_n=N, ttft_ms=round((first - start) / 1e6, 2),
                decode_tps=round((N - 1) * 1e9 / (end - first), 2), total_ms=round((end - start) / 1e6, 2))


def measure(port, body):
    client = HTTPConnection('127.0.0.1', port, timeout=120)
    try:
        start = time.monotonic_ns()
        client.request('POST', '/v1/chat/completions', json.dumps(body).encode(),
                       {'Content-Type': 'application/json', 'Connection': 'close'})
        with client.getresponse() as response:
            check(response.status == 200, f'HTTP {response.status}')
            check('text/event-stream' in response.getheader('Content-Type', ''), 'Требуется SSE')
            return parse(response, start)
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--check', action='store_true', help='Только сверить сообщение и параметры из chat.json')
    args = parser.parse_args()
    check(0 < args.port < 65536, 'Некорректный номер порта')
    body = payload()
    print(body['messages'][0]['content'], flush=True)
    if args.check:
        return
    health = get(args.port, '/health')
    check(health['ready'] and health['model'] == MODEL, 'Нужен сервер с Qwen4 V4-Mid')
    check(health['context'] == 1024, 'Запустите сервер с --ctx-size 1024')
    info = get(args.port, '/v1/models/' + MODEL)
    check(info['draft_depth'] == 3 and not info['vision'], 'Ожидаются --depth 3 --no-vision')
    for phase in ('first', 'repeat'):
        print(json.dumps(dict(phase=phase, **measure(args.port, body))), flush=True)


if __name__ == '__main__':
    main()
