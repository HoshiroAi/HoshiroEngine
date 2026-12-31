# SPDX-License-Identifier: Apache-2.0
"""Локальная сессия Windows x64. Вычисления выполняются в нативном процессе."""
import argparse
from contextlib import ExitStack
import ctypes as c
from ctypes import wintypes as w
import json
import msvcrt
import os
from pathlib import Path
import platform
import shutil
import subprocess as sp
import sys
import threading
import time
import uuid

import hoshiro as h

ROOT = Path(__file__).resolve().parent
SYSTEM = Path(os.environ['SystemRoot'])/'System32'
K = c.WinDLL('kernel32.dll', use_last_error=True, winmode=0x800)
K.CreateEventW.argtypes = [c.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR]
K.CreateEventW.restype = w.HANDLE
K.SetEvent.argtypes = K.ResetEvent.argtypes = K.CloseHandle.argtypes = [w.HANDLE]
K.GetProcessAffinityMask.argtypes = [w.HANDLE, c.POINTER(c.c_size_t), c.POINTER(c.c_size_t)]
K.GetCurrentProcess.restype = w.HANDLE


class Status(c.Structure):
    _fields_ = [('length', w.DWORD), ('load', w.DWORD)] + [
        (name, c.c_ulonglong) for name in
        ('total', 'available', 'limit', 'commit', 'virtual', 'free_virtual', 'extended')]


class Memory(c.Structure):
    _fields_ = [(name, c.c_ulonglong) for name in ('total', 'free', 'used')]


class App(c.Structure):
    _fields_ = [('pid', c.c_uint), ('used', c.c_ulonglong), ('gi', c.c_uint), ('ci', c.c_uint)]


def memory():
    s = Status()
    s.length = c.sizeof(s)
    if not K.GlobalMemoryStatusEx(c.byref(s)):
        raise c.WinError(c.get_last_error())
    return s.total >> 20, s.available >> 20, s.commit >> 20


def processors():
    available, system = c.c_size_t(), c.c_size_t()
    if not K.GetProcessAffinityMask(K.GetCurrentProcess(), c.byref(available), c.byref(system)):
        raise c.WinError(c.get_last_error())
    return available.value.bit_count()


def machine():
    h.require(c.sizeof(c.c_void_p) == 8 and platform.machine().lower() in ('amd64','x86_64'),
              'Установите 64-разрядный Python для Windows x64')
    ram, available, commit = memory()
    count = processors()
    gpu, error = [], None
    try:
        # Используется исполняемый файл драйвера, а не случайный файл из текущей папки.
        out = sp.check_output([str(SYSTEM/'nvidia-smi.exe'),
            '--query-gpu=name,compute_cap,driver_version,memory.total,memory.free',
            '--format=csv,noheader,nounits'], text=True, encoding='utf-8', timeout=10,
            stderr=sp.DEVNULL, creationflags=sp.CREATE_NO_WINDOW)
        for line in out.splitlines():
            name, cc, driver, total, free = map(str.strip, line.split(','))
            gpu.append(dict(name=name, cc=cc, driver=driver, total=int(total), free=int(free)))
    except (OSError,ValueError,sp.SubprocessError):
        gpu, error = [], 'Не удалось прочитать данные видеокарты. Проверьте драйвер NVIDIA и nvidia-smi.'
    return dict(os='win32',cpu='x86_64',windows_build=sys.getwindowsversion().build,
                total_ram=ram,ram=min(available,commit),free_ram=available,commit_free=commit,
                cpu_threads=count,gpu=gpu,gpu_error=error,disk=shutil.disk_usage(ROOT).free>>20)


def check(status):
    if status:
        raise RuntimeError(f'Ошибка NVML {status}')


class Guard:
    def __init__(self, plan):
        self.plan = plan
        self.event_name = 'Local\\HoshiroEngine-' + uuid.uuid4().hex
        self.done = threading.Event()
        self.watcher = self.lock = self.nv = self.event = self.error = None
        self.gpu = c.c_void_p()
        self.deadline = 0

    def acquire(self):
        self.lock = (h.ROOT/'hoshiro-sm86.lock').open('a+b')
        self.lock.seek(0)
        try:
            msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError('Другой сеанс HoshiroEngine уже использует карту') from exc
        self.event = K.CreateEventW(None, False, False, self.event_name)
        if not self.event:
            raise c.WinError(c.get_last_error())
        nv = c.WinDLL(str(SYSTEM/'nvml.dll'), winmode=0x800)
        check(nv.nvmlInit_v2())
        self.nv = nv
        check(nv.nvmlDeviceGetHandleByIndex_v2(0, c.byref(self.gpu)))
        for i in range(3):
            if i:
                time.sleep(1)
            self.inspect(None)

    def inspect(self, pid):
        t, vram = c.c_uint(), Memory()
        check(self.nv.nvmlDeviceGetTemperature(self.gpu, 0, c.byref(t)))
        check(self.nv.nvmlDeviceGetMemoryInfo(self.gpu, c.byref(vram)))
        count, data = c.c_uint(128), (App*128)()
        rc = self.nv.nvmlDeviceGetComputeRunningProcesses_v3(self.gpu, c.byref(count), data)
        # В WDDM память отдельного процесса может быть недоступна.
        # Глобальный контроль свободной VRAM и температуры обязателен.
        if rc != 3:
            check(rc)
            for entry in data[:count.value]:
                if entry.pid != pid:
                    raise RuntimeError('Обнаружен другой процесс вычислений на GPU')
                if entry.used != 2**64-1 and entry.used > self.plan['vram_limit_mib'] << 20:
                    raise RuntimeError('Превышен расчётный бюджет VRAM')
        _, physical, commit = memory()
        before = pid is None
        if t.value >= (58 if before else 80):
            raise RuntimeError('Температура видеокарты выше порога запуска или работы')
        if vram.free < (self.plan['min_vram_free_mib'] if before else 256) << 20:
            raise RuntimeError('Недостаточно свободной видеопамяти')
        if min(physical,commit) < (self.plan['min_available_mib'] if before else 8192):
            raise RuntimeError('Недостаточно физической памяти или резерва выделения Windows')
        deadline = self.deadline
        if deadline and time.monotonic() > deadline:
            raise RuntimeError('Истекло время ожидания ядра')

    def cancel(self):
        if not K.SetEvent(self.event):
            raise c.WinError(c.get_last_error())

    def reset_cancel(self):
        if not K.ResetEvent(self.event):
            raise c.WinError(c.get_last_error())

    def watch(self, process):
        def loop():
            while not self.done.wait(.2) and process.poll() is None:
                try:
                    self.inspect(process.pid)
                except Exception as exc:
                    self.error = str(exc)
                    if process.poll() is None:
                        process.terminate()
                    return
        self.watcher = threading.Thread(target=loop, daemon=True)
        self.watcher.start()

    def close(self):
        self.done.set()
        if self.watcher:
            self.watcher.join()
        if self.nv:
            self.nv.nvmlShutdown()
            self.nv = None
        if self.event:
            K.CloseHandle(self.event)
            self.event = None
        if self.lock:
            self.lock.close()
            self.lock = None


def serve(meta, args):
    import hoshiro_api
    from mid_transport import Engine, Tokenizer, CLOSE
    h.install_profile(machine(),meta)
    if not h.INDEX.is_file() and sys.stdin.isatty():
        if not h.pull_weights(ask=input):
            return
    files = h.serve_paths(meta)
    info = machine()
    plan = h.compatible(info, meta, args.slots)
    h.describe(h.plan_report(info, meta) | {'profile': plan})
    profiles = []
    for path in args.tune:
        path = path.resolve(strict=True)
        h.require(path.is_file() and path.stat().st_size <= 32768, 'Нужен файл TunePack до 32 КиБ')
        profiles.append(str(path))
    hoshiro_api.WEB = ROOT
    prefix = '<|im_start|>system\nReasoning effort is set to low.<|im_end|>\n'
    gpu = info['gpu'][0]
    device = f"{gpu['name'].removeprefix('NVIDIA GeForce ')} · {round(gpu['total']/1024)} ГиБ"
    with ExitStack() as stack:
        guard = Guard(plan)
        stack.callback(guard.close)
        guard.acquire()
        engine = Engine(files, guard, profiles)
        stack.callback(engine.close)
        tokenizer = Tokenizer(files[0], engine.encode)
        stack.callback(tokenizer.close)
        server = stack.enter_context(hoshiro_api.LocalServer(8080,engine,prefix,tokenizer,CLOSE,
                                    defer_listen=True,device_label=device))
        print('Проверка весов и загрузка модели…', flush=True)
        engine.start()
        server.server_activate()
        url = 'http://127.0.0.1:8080'
        print('HoshiroEngine',url,flush=True)
        if not args.no_browser:
            try:
                os.startfile(url)
            except OSError:
                print('Откройте указанный адрес в браузере.')
        server.timeout = .5
        while engine.p.poll() is None:
            server.handle_request()
        raise RuntimeError(guard.error or 'Вычислительное ядро завершило работу')


def main(meta, argv):
    h.require(set(meta['files']) == h.package_files(meta), 'Неожиданный состав комплекта')
    if argv[:1]==['legacy']:
        argv=argv[1:]
    elif meta.get('model_catalog')==h.V4_CLIENT:
        return h.catalog_client(meta,argv)
    p = argparse.ArgumentParser(prog='hoshiro.cmd')
    p.add_argument('--version',action='version',version=meta['version'])
    commands = p.add_subparsers(dest='action',required=True)
    s = commands.add_parser('serve',help='Запустить локальный чат и API')
    s.add_argument('--slots',type=int)
    s.add_argument('--tune',type=Path,action='append',default=[])
    s.add_argument('--no-browser',action='store_true')
    commands.add_parser('setup',help='Подключить Qwen4 Mid и DFlash2')
    commands.add_parser('pull',help='Скачать и проверить веса')
    commands.add_parser('import',help='Подключить файлы без копирования').add_argument('path',type=Path)
    commands.add_parser('doctor',help='Проверить сборку и веса')
    commands.add_parser('plan',help='Рассчитать размещение модели').add_argument('--json',action='store_true')
    args = p.parse_args(argv)
    if args.action == 'serve':
        serve(meta,args)
    elif args.action == 'setup':
        h.pull_weights(ask=input)
    elif args.action == 'pull':
        h.pull_weights()
    elif args.action == 'import':
        h.register(args.path)
    else:
        report = h.plan_report(machine(),meta)
        if args.action == 'plan' and args.json:
            print(json.dumps(report,ensure_ascii=False,indent=2))
        else:
            h.describe(report)
        if args.action == 'doctor':
            if h.INDEX.is_file():
                h.paths_checked()
                print('Контрольные суммы трёх файлов весов совпали.')
            else:
                print('Веса пока не подключены. Выполните hoshiro.cmd setup.')
            if report['eligible']:
                sp.run([ROOT/'hoshiro-mid-cli.exe','--check-device'],cwd=ROOT,check=True)
        if not report['eligible']:
            raise SystemExit(1)
