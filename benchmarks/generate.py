#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Собирает открытый запрос Qwen4 из context.txt. Достаточно CPU и первой части GGUF.

В Linux выполните python3 -I -S -B generate.py --model "/путь/к/первой/части.gguf".
Для другого каталога установки добавьте --runtime с путём к каталогу версии 0.5.0.
Проверить существующие результаты без записи можно параметром --check.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PREFIX = "<|im_start|>system\nReasoning effort is set to off.<|im_end|>\n<|im_start|>user\n"
SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think></think>"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def query(proc, line):
    proc.stdin.write(line.encode("ascii") + b"\n")
    proc.stdin.flush()
    result = proc.stdout.readline().decode("ascii").split()
    require(result[:1] == ["OK"], "Ошибка ответа CPU-токенизатора")
    return result[1:]


def encode(proc, text):
    return list(map(int, query(proc, "E 1 0 " + text.encode().hex())))


def decode(proc, ids):
    result = query(proc, "D 1 " + " ".join(map(str, ids)))
    return bytes.fromhex(result[0]).decode()


def stats(ids, n):
    counts = Counter(zip(*(ids[k:] for k in range(n))))
    total = sum(counts.values())
    return dict(n=n, total=total, distinct=len(counts),
                singletons=sum(v == 1 for v in counts.values()), max_occurrences=max(counts.values()))


def build(runtime, model, text):
    tokenizer = runtime / "hoshiro-tokenizer"
    meta = json.loads((runtime / "manifest.json").read_bytes())
    require(meta["version"] == "0.5.0", "Для воспроизведения нужна версия 0.5.0")
    for path in (tokenizer, runtime / "hoshiro-client.zip"):
        require(sha(path.read_bytes()) == meta["files"][path.name]["sha256"], "Отличается комплект клиента")
    sys.path.insert(0, str(runtime / "hoshiro-client.zip"))
    from client.chat_models import Format
    with subprocess.Popen([tokenizer, model], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            # Один процесс читает словарь, извлекает шаблон и проверяет обратимость.
            source, *fields = query(proc, "J 1")
            markers = {int(k): bytes.fromhex(v).decode()
                       for k, v in (pair.split("=", 1) for pair in fields)}
            fmt = Format("qwen4", bytes.fromhex(source), markers)
            request = dict(messages=[dict(role="user", content=text)], reasoning_effort="off")
            prompt = fmt.render(request, "off")
            require(prompt == PREFIX + text + SUFFIX, "Изменились системная строка или рамка чата")
            ids = encode(proc, prompt)
            start, end = encode(proc, PREFIX), encode(proc, SUFFIX)
            require(ids[:len(start)] == start and ids[-len(end):] == end, "Границы шаблона не совпали")
            require(decode(proc, ids) == prompt and encode(proc, decode(proc, ids)) == ids,
                    "Повторная токенизация даёт иной запрос")
        finally:
            proc.stdin.close()
        require(proc.wait() == 0, "Ошибка при выходе из токенизатора")
    return prompt, ids, start, end, sha(bytes.fromhex(source))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="Первая часть GGUF Qwen4-35B-A3B V4-Mid")
    parser.add_argument("--runtime", type=Path,
                        default=Path.home() / ".local/share/hoshiro/versions/stable-0.5.0")
    parser.add_argument("--check", action="store_true", help="Сравнить с сохранёнными файлами без записи")
    args = parser.parse_args()
    text = (ROOT / "context.txt").read_text(encoding="utf-8").removesuffix("\n")
    require(text == text.strip() and "<|" not in text, "Неожиданные пробелы или специальные маркеры")
    prompt, ids, start, end, template_sha = build(args.runtime.resolve(), args.model, text)
    grams = stats(ids, 16)
    print(f"Всего {len(ids)} ID, различных последовательностей из 16 токенов "
          f"{grams['distinct']} из {grams['total']}.")
    require(len(ids) == 3984, "Ожидается 3984 токена с полным шаблоном")
    require(grams["distinct"] == grams["total"], "Повтор последовательности из 16 токенов")
    line = ",".join(map(str, ids))
    raw = (line + "\n").encode("ascii")
    # Поле sha256 следует соглашению генератора замеров. У файла есть конечный LF.
    info = dict(profile="qwen4-mid-12gb", task="transport-ru", effort="off", length=len(ids),
                sha256=sha(line.encode("ascii")), ids_file_sha256=sha(raw),
                prompt_sha256=sha(prompt.encode()), user_sha256=sha(text.encode()),
                template_sha256=template_sha, opening_ids=start, closing_ids=end,
                ngrams=[stats(ids, 4), stats(ids, 8), grams], language="ru",
                synthetic=True, release="0.5.0")
    files = {"context.prompt.txt": prompt.encode(), "context.ids": raw,
             "context.json": (json.dumps(info, ensure_ascii=False, indent=2) + "\n").encode()}
    for name, blob in files.items():
        path = ROOT / name
        if args.check:
            require(path.read_bytes() == blob, f"Отличается {name}")
        else:
            path.write_bytes(blob)
    print("Контрольная сумма последовательности ID без перевода строки", info["sha256"])


if __name__ == "__main__":
    main()
