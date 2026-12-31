#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Сверка measurements.csv и summary.json без модели, GPU и сторонних пакетов.

Из корня репозитория запустите python3 benchmarks/check.py или добавьте --table.
Программа проверяет опубликованные числа. Исходные ID по SHA-256 не восстанавливаются.
"""
import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import re
from statistics import median


HERE = Path(__file__).resolve().parent
# В CSV числа округлены до пяти знаков, в JSON сохранена исходная точность.
EPS = 0.0000051
META = "engine version weights transport kv draft input_n output_n context sha256 input_sha256 reference".split()
METRICS = ("ttft_ms input_tps decode_tps total_ms load_s load_and_first_ms gpu_mib "
           "rss_mib swap_mib max_temp rx_mean_kbs tx_mean_kbs matches common_prefix").split()
INTS = ("order round input_n output_n context cache_n draft_n accepted samples pswpout_delta "
        "rx_n tx_n first_diff matches common_prefix").split()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(row, line):
    require(None not in row and None not in row.values(), f"CSV, строка {line} — число полей")
    for field in ("sha256", "input_sha256", "output_sha256"):
        require(re.fullmatch("[0-9a-f]{64}", row[field]), f"CSV, строка {line} — {field}")
    for field in INTS:
        row[field] = int(row[field]) if row[field] else None
    for field in METRICS:
        if field not in INTS:
            row[field] = float(row[field]) if row[field] else None
        x = row[field]
        require(x is None or (math.isfinite(x) and x >= 0), f"CSV, строка {line} — {field}")
    row["reference"] = row["reference"] or None
    n, m = row["input_n"], row["output_n"]
    t, total = row["ttft_ms"], row["total_ms"]
    require(0 < n and 1 < m and n + m <= row["context"], f"CSV, строка {line} — длины")
    require(row["round"] > 0 and row["cache_n"] == 0, f"CSV, строка {line} — раунд или префиксный кеш")
    require(0 < t < total and row["load_s"] > 0, f"CSV, строка {line} — время")
    # Для генерации вычитаются две округлённые метки. Допуск учитывает обе.
    for field, count, ms, k in [("input_tps", n, t, 1), ("decode_tps", m - 1, total - t, 2)]:
        rate = row[field]
        require(abs(rate * ms - count * 1000) <= EPS * (ms + k * rate), f"CSV, строка {line} — {field}")
    combined = row["load_and_first_ms"]
    if row["phase"] == "first":
        require(abs(combined - total - row["load_s"] * 1000) <= 1002 * EPS, f"CSV, строка {line} — старт")
    else:
        require(row["phase"] == "repeat" and combined is None, f"CSV, строка {line} — повтор")
    return row["case"], row["series"], row["phase"]


def check_tokens(index):
    compared = equal = 0
    known = {}
    for (case, series, phase, run), row in index.items():
        ref = row["reference"]
        prefix, diff, matches = (row[k] for k in ("common_prefix", "first_diff", "matches"))
        where = f"{case} {series} {phase} №{run}"
        if ref is None:
            require(prefix is diff is matches is None, f"{where} — нет опорной серии")
            continue
        base = index.get((case, ref, phase, run))
        require(base and base["reference"] == ref, f"{where} — опорная серия не найдена")
        hashes = tuple(sorted([row["output_sha256"], base["output_sha256"]]))
        length = row["output_n"]
        if hashes[0] == hashes[1]:
            require(prefix == matches == length and diff is None, f"{where} — одинаковые SHA-256 ответа")
        else:
            require(0 <= prefix <= matches < length and diff == prefix, f"{where} — границы различий ID")
        # Первая разница нумеруется от нуля. Одна пара ответов даёт одни и те же счётчики.
        require(known.setdefault(hashes, (prefix, matches)) == (prefix, matches), f"{where} — разные счётчики ID")
        if series != ref:
            compared += 1
            equal += int(hashes[0] == hashes[1])
    return compared, equal


def summarize(rows, field, target, key):
    values = [r[field] for r in rows if r[field] is not None]
    where = f"{key} — {field}"
    if not values:
        require(target is None, where)
        return "—"
    require(type(target["n"]) is int and target["n"] == len(values), where + ", число измерений")
    stats = {"min": min(values), "median": median(values), "max": max(values)}
    for name, value in stats.items():
        reported = target[name]
        require(type(reported) in (float, int) and abs(reported - value) <= EPS, where + ", " + name)
    return f"{stats['median']:.2f} [{stats['min']:.2f}…{stats['max']:.2f}]"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", action="store_true", help="Показать медиану и диапазон для каждой группы")
    args = parser.parse_args()
    groups, runs, inputs = defaultdict(list), {}, {}
    with (HERE / "measurements.csv").open(encoding="utf-8-sig", newline="") as stream:
        table = csv.DictReader(stream, strict=True)
        require(table.fieldnames and len(set(table.fieldnames)) == len(table.fieldnames), "Заголовок CSV")
        for line, row in enumerate(table, 2):
            key = parse(row, line)
            req = key + (row["round"],)
            require(req not in runs and row["order"] == line - 1, f"CSV, строка {line} — порядок или дубль")
            signature = tuple(row[k] for k in ("input_n", "output_n", "context", "input_sha256"))
            require(inputs.setdefault(row["case"], signature) == signature, f"{key} — смешаны входы")
            runs[req] = row
            groups[key].append(row)
    require(runs, "В CSV нет запросов")
    compared, equal = check_tokens(runs)
    summary = json.loads((HERE / "summary.json").read_bytes())
    require(isinstance(summary, list) and len(summary) == len(groups), "Число групп CSV и JSON")
    output = ["Сценарий\tСерия\tЭтап\tn\tTTFT, мс\tТок/с\tВсего, мс\tОбщий префикс\tСовпало ID"]
    for entry in summary:
        key = entry["case"], entry["series"], entry["phase"]
        rows = groups.pop(key, None)
        require(rows and type(entry["n"]) is int and len(rows) == entry["n"], f"{key} — группа или n")
        for field in META:
            require(all(r[field] == entry[field] for r in rows), f"{key} — {field}")
        values = {k: summarize(rows, k, entry[k], key) for k in METRICS}
        columns = ["ttft_ms", "decode_tps", "total_ms", "common_prefix", "matches"]
        output.append("\t".join([*key, str(len(rows)), *(values[k] for k in columns)]))
    if args.table:
        print("\n".join(output))
    print(f"Проверено запросов {len(runs)}, групп {len(summary)}. Совпало SHA-256 ответов в {equal} из {compared} сравнений.")
    print("Для разных хешей проверены границы и согласованность счётчиков. Сами ID в отчёт не входят.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, csv.Error, OverflowError) as error:
        raise SystemExit(f"Проверка не пройдена — {error}")
