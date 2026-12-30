# SPDX-License-Identifier: Apache-2.0
"""Канал сервера и резидентного процесса. Один запрос в каждый момент времени."""
import codecs
import os
from pathlib import Path
import subprocess as sp
import threading
import time

from chat_timings import parse_done

ROOT = Path(__file__).resolve().parent
CLOSE = 248069
VOCAB = 248320


def process(argv, cancel_event=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('LD_', 'CUDA_', 'HOSHIRO_'))}
    env['HOSHIRO_STREAM_WEIGHTS'] = '1'
    if os.name == 'nt':
        argv = [Path(argv[0]).with_suffix('.exe'), *argv[1:]]
        if cancel_event:
            env['HOSHIRO_CANCEL_EVENT'] = cancel_event
        env['PATH'] = os.pathsep.join((str(ROOT), str(Path(os.environ['SystemRoot'])/'System32')))
        return sp.Popen(argv, stdin=sp.PIPE, stdout=sp.PIPE, env=env, cwd=ROOT, creationflags=sp.CREATE_NO_WINDOW)
    env['LD_LIBRARY_PATH'] = str(ROOT)
    return sp.Popen(argv, stdin=sp.PIPE, stdout=sp.PIPE, env=env)


def close_child(p):
    if p is None:
        return
    try:
        try:
            p.stdin.close()
        except BrokenPipeError:
            pass
        try:
            p.wait(timeout=5)
        except sp.TimeoutExpired:
            p.terminate()
            try:
                p.wait(timeout=3)
            except sp.TimeoutExpired:
                p.kill()
                p.wait()
    finally:
        p.stdout.close()


class Tokenizer:
    def __init__(self, path, inline=None):
        self.path = path
        self.inline = inline
        self.p = None
        self.lock = threading.Lock()

    def close(self):
        with self.lock:
            close_child(self.p)
            self.p = None

    def __call__(self, text):
        payload = text.encode('utf-8')
        with self.lock:
            # Поиск специальных токенов на длинной истории может занять секунды.
            # Такие запросы по-прежнему выполняет отдельный процесс со своим таймером.
            if self.inline and len(payload) <= 32768 and payload.count(b'<') <= 512:
                return self.inline(payload)
            data = b'E 1 0 ' + payload.hex().encode('ascii') + b'\n'
            for attempt in range(2):
                if self.p is None:
                    self.p = process([ROOT / 'hoshiro-tokenizer', self.path])
                timer = threading.Timer(12, self.p.kill)
                timer.start()
                try:
                    self.p.stdin.write(data)
                    self.p.stdin.flush()
                    row = self.p.stdout.readline()
                    if not row.endswith(b'\n'):
                        raise BrokenPipeError()
                    if not row.startswith(b'OK '):
                        raise ValueError('Не удалось токенизировать запрос')
                    ids = list(map(int, row.split()[1:]))
                    if not 0 < len(ids) < 4096 or min(ids) < 0 or max(ids) >= VOCAB:
                        raise ValueError('Недопустимый ввод или превышение контекста')
                    return ids
                except BrokenPipeError:
                    close_child(self.p)
                    self.p = None
                    if attempt:
                        raise ValueError('Токенизатор недоступен')
                finally:
                    timer.cancel()
                    timer.join()


class Engine:
    widths = True

    def __init__(self, paths, guard, profiles=()):
        self.profiles = tuple(profiles)
        self.depth_mask = 0
        self.guard = guard
        self.paths = paths
        self.p = None
        self.timings = {}

    def start(self):
        first, second, draft = self.paths
        self.guard.deadline = time.monotonic() + (600 if os.name == 'nt' else 195)
        args = [ROOT / 'hoshiro-mid-cli', '--model', first, '--second', second, '--dflash', draft,
                '--prefix', '--slots', str(self.guard.plan['slots']), '--capabilities', '--encode-input']
        for profile in self.profiles:
            args.extend(['--tune', profile])
        self.p = process(args, self.guard.event_name) if os.name == 'nt' else process(args)
        self.guard.watch(self.p)
        line = self.p.stdout.readline()
        if line not in {f'DEPTH_MASK {mask}\n'.encode() for mask in (1, 2, 4, 8, 15)}:
            raise RuntimeError(self.guard.error or 'Нет списка разрешённых глубин Mid')
        self.depth_mask = int(line.split()[1])
        if self.p.stdout.readline() != b'ENCODE_HEX 1\n':
            raise RuntimeError(self.guard.error or 'Нет поддержки токенизации в процессе Mid')
        if self.p.stdout.readline() != b'READY WIDTHS\n':
            raise RuntimeError(self.guard.error or 'Не удалось подготовить Mid')
        self.guard.deadline = 0

    def close(self):
        close_child(self.p)
        self.p = None

    def encode(self, payload):
        # LocalServer держит busy от проверки запроса до конца выдачи.
        # До начала генерации этот обмен не меняет сессию и не создаёт префикс.
        command = b'E 1 0 ' + payload.hex().encode('ascii') + b'\n'
        self.guard.deadline = time.monotonic() + 12
        try:
            self.p.stdin.write(command)
            self.p.stdin.flush()
            # До 4095 ID, по шесть цифр с разделителем, «OK» и LF.
            row = self.p.stdout.readline(3 + 7 * 4095)
            if row == b'ERR SIZE\n':
                raise ValueError('Недопустимый ввод или превышение контекста')
            if row == b'ERR INPUT\n':
                raise ValueError('Не удалось токенизировать запрос')
            if not row.startswith(b'OK ') or not row.endswith(b'\n'):
                raise BrokenPipeError()
            parts = row[3:-1].split(b' ')
            if not 0 < len(parts) < 4096 or not all(v.isdigit() and len(v) <= 6 for v in parts):
                raise BrokenPipeError()
            ids = list(map(int, parts))
            if max(ids) >= VOCAB:
                raise BrokenPipeError()
            return ids
        except OSError as exc:
            # При потере границы кадра следующая генерация уже небезопасна.
            if self.p.poll() is None:
                self.p.terminate()
            raise ValueError('Нет корректного ответа токенизатора') from exc
        finally:
            self.guard.deadline = 0

    @staticmethod
    def admit(ids, limit):
        if not ids or not 1 <= limit <= 4096 - len(ids):
            raise ValueError('Запрос с резервом ответа превышает 4096 токенов. Уменьшите max_tokens.')
        if any(type(t) is not int or t < 0 or t >= VOCAB for t in ids):
            raise ValueError('Недопустимый ID')

    def admit_depth(self, depth):
        if depth is not None and (type(depth) is not int or depth not in range(4)
                                  or not self.depth_mask & (1 << depth)):
            allowed = [i for i in range(4) if self.depth_mask & (1 << i)]
            raise ValueError(f'План допускает глубины DFlash2 {allowed}')

    def generate(self, ids, limit, json_mode, emit, progress=None, depth=None, raw=False):
        self.admit(ids, limit)
        self.admit_depth(depth)
        payload = [int(json_mode), limit, -1 if depth is None else depth, *ids]
        self.guard.deadline = time.monotonic() + 195
        self.timings = {}
        decoder = codecs.getincrementaldecoder('utf-8')('replace')
        result, parts = [], []
        visible = raw
        try:
            if os.name == 'nt':
                # Отмена могла прийти после последней проверки в ядре. Пока
                # сервер держит busy, сбрасываем её до отправки новой команды.
                self.guard.reset_cancel()
            self.p.stdin.write((' '.join(map(str, payload)) + '\n').encode())
            self.p.stdin.flush()
            for line in self.p.stdout:
                if line.startswith(b'DONE '):
                    eos, t = parse_done(line, len(result))
                    if ('stop_reason' not in t or t['prefix_saved'] >= len(ids) or
                            t['stop_reason'] == 'limit' and len(result) != limit or
                            depth is not None and t['stop_reason'] != 'cancelled' and t['dflash']['depth'] != depth):
                        raise RuntimeError('Несогласованный результат Mid')
                    self.timings = t
                    if visible:
                        tail = decoder.decode(b'', final=True)
                        if tail:
                            emit(tail)
                            parts.append(tail)
                    return result, ''.join(parts), '', eos
                tag, token, data = line.rstrip(b'\n').split(b' ', 2)
                token = int(token)
                if tag != b'T' or not 0 <= token < VOCAB or len(result) >= limit:
                    raise RuntimeError('Некорректный кадр Mid')
                result.append(token)
                if progress:
                    progress(len(result))
                if not raw and token == CLOSE:
                    visible = True
                elif visible:
                    value = decoder.decode(bytes.fromhex(data.decode('ascii')))
                    if not parts and not raw:
                        value = value.lstrip()
                    if value:
                        emit(value)
                        parts.append(value)
            raise RuntimeError(self.guard.error or 'Обрыв ответа Mid')
        except BaseException:
            # При потере границы кадра повторное использование процесса опасно.
            if self.p.poll() is None:
                self.p.terminate()
            raise
        finally:
            self.guard.deadline = 0
