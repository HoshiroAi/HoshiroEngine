# SPDX-License-Identifier: Apache-2.0
"""Защита одной сессии SM86. Действует до остановки дочернего процесса."""
import ctypes as c
import fcntl
import os
from pathlib import Path
import pwd
import threading
import time


class App(c.Structure):
    _fields_ = [('pid', c.c_uint), ('mem', c.c_ulonglong), ('gi', c.c_uint), ('ci', c.c_uint)]


class Memory(c.Structure):
    _fields_ = [('total', c.c_ulonglong), ('free', c.c_ulonglong), ('used', c.c_ulonglong)]


def check(status):
    if status:
        raise RuntimeError(f'Ошибка NVML {status}')


def swap_pages():
    return int(Path('/proc/vmstat').read_text().split('pswpout ')[1].split()[0])


def available():
    stats = Path('/proc/meminfo').read_text()
    return tuple(int(stats.split(k + ':')[1].split()[0]) // 1024 for k in ('MemAvailable', 'MemFree'))


def scope(plan):
    rel = next(line[3:] for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::'))
    root = Path('/sys/fs/cgroup') / rel.lstrip('/')
    limits = {'memory.high': plan['high_mib'], 'memory.max': plan['max_mib'], 'memory.swap.max': 0}
    if not all((root / k).read_text().strip() == str(v << 20) for k, v in limits.items()):
        raise RuntimeError('Не применены ограничения памяти cgroup')


class Guard:
    def __init__(self, plan):
        self.plan = plan
        self.locks = []
        self.done = threading.Event()
        self.nv = None
        self.gpu = c.c_void_p()
        self.deadline = 0
        self.watcher = None
        self.error = None

    def acquire(self):
        scope(self.plan)
        # Второй путь привязан к пользователю ОС, в том числе при установке
        # с изолированным HOME. Существующие файлы никогда не удаляются.
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        for path in (home / 'DoryBF16Bench/run.lock', Path(os.environ['XDG_RUNTIME_DIR']) / 'hoshiro-sm86.lock'):
            if not path.parent.is_dir() and path.name == 'run.lock':
                continue
            fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            self.locks.append(fd)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError('Карта занята другим запуском') from exc
        lib = c.CDLL('libnvidia-ml.so.1')
        check(lib.nvmlInit_v2())
        self.nv = lib
        check(lib.nvmlDeviceGetHandleByIndex_v2(0, c.byref(self.gpu)))
        self.swap = swap_pages()
        for i in range(3):
            if i:
                time.sleep(1)
            self.inspect(None)

    def inspect(self, pid):
        count, procs = c.c_uint(64), (App * 64)()
        check(self.nv.nvmlDeviceGetComputeRunningProcesses_v3(self.gpu, c.byref(count), procs))
        gpu = {p.pid: p.mem for p in procs[:count.value]}
        t = c.c_uint()
        check(self.nv.nvmlDeviceGetTemperature(self.gpu, 0, c.byref(t)))
        pressure = float(Path('/proc/pressure/memory').read_text().split('full avg10=')[1].split()[0])
        mem, free = available()
        p = self.plan
        deadline = self.deadline
        blocked = []
        if gpu.keys() - {pid}:
            blocked.append('другой процесс GPU')
        if swap_pages() - self.swap > 4096:
            blocked.append('выгрузка в swap')
        if pid is None:
            vram = Memory()
            check(self.nv.nvmlDeviceGetMemoryInfo(self.gpu, c.byref(vram)))
            if vram.free < p['min_vram_free_mib'] << 20:
                blocked.append('недостаточно VRAM')
            if mem < p['min_available_mib'] or free < p['min_free_mib']:
                blocked.append('недостаточно RAM')
            if t.value >= 58 or pressure >= 1:
                blocked.append('температура или нагрузка на память перед запуском')
        else:
            if gpu.get(pid, 0) > p['vram_limit_mib'] << 20:
                blocked.append('лимит VRAM')
            if mem < 8192 or free < 2048 or pressure > 2:
                blocked.append('давление на RAM')
            if t.value >= 80:
                blocked.append('температура')
            if deadline and time.monotonic() > deadline:
                blocked.append('превышено время ожидания')
        if blocked:
            raise RuntimeError(', '.join(blocked))

    def watch(self, process):
        def loop():
            while not self.done.wait(.05) and process.poll() is None:
                try:
                    self.inspect(process.pid)
                except Exception as exc:
                    self.error = str(exc)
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
        while self.locks:
            os.close(self.locks.pop())
