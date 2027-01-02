# Клиент HoshiroEngine 0.5.2

Здесь опубликованы исходники клиента Blood, платформенного кода C и мастеров установки Windows. Для запуска готового приложения см. [Linux](RUN.md), [Windows](WINDOWS.md) или [быстрый старт](../README.md#start). Отдельно описаны [проверки версии](VALIDATION.md).

## Как проходит запрос

1. При подключении модели файл проверяется по размеру и SHA-256 из [закреплённого каталога](../models/catalog.json). В реестр сохраняется путь к файлу.
2. Перед запуском проверяются подпись и состав поставки. Планировщик учитывает видеокарту, драйвер, оперативную и видеопамять. Для Linux применяются ограничения cgroup v2, для Windows используется Job Object.
3. Клиент запускает вычислительный процесс. Порт на 127.0.0.1 открывается после получения READY. Шаблон сообщения выбирается по семейству и сверяется с известной ревизией. Изображение декодируется на CPU, при необходимости поворачивается и масштабируется для проектора.
4. Во время генерации клиент обрабатывает запросы о состоянии и отдаёт части ответа по SSE. Одновременно выполняется одна генерация. При разрыве соединения клиент инициирует отмену и ждёт окончания обработки. Нарушение протокола завершает сеанс.

| Участок | Основные файлы |
| --- | --- |
| Команды и профили | [main.blood](main.blood), [options.blood](options.blood), [tuning.blood](tuning.blood), [plan](plan) |
| Проверка пакета и веса | [runtime.blood](runtime.blood), [setup.blood](setup.blood), [import.blood](import.blood) |
| Шаблоны и инструменты | [dialog.blood](dialog.blood), [calls.blood](calls.blood), glimmer.blood, inkling.blood, qwen38.blood |
| Запросы и выдача | [http.blood](http.blood), [web.blood](web.blood), [generate.blood](generate.blood), [stream.blood](stream.blood) |
| Сеанс вычислителя | [worker.blood](worker.blood), [frames.blood](frames.blood), [group.blood](group.blood) |
| Декодирование и масштабирование | [vision.blood](vision.blood), [native/image.c](native/image.c), [resample.blood](resample.blood) |
| Интеграция с ОС | [Linux](native), [Windows](native/windows), [NSIS](installer) |

Вычислительные модули C++/CUDA и токенизатор доступны в [бинарной поставке](https://github.com/HoshiroAi/HoshiroEngine/releases/tag/v0.5.2). Их исходники и файлы моделей в этот репозиторий не входят. [Клиент 0.5.1 на Python](https://github.com/HoshiroAi/HoshiroEngine/tree/v0.5.1) доступен по тегу.

## Сборка клиента

Инструкция рассчитана на Linux x86-64. Проверены [Blood](https://github.com/anomalyco/blood) 0.0.30, Clang 23.1.5, GNU coreutils, компилятор C, заголовки OpenSSL, jq, CMake, make, tar, gzip и curl. Добавьте каталог SDK с командой `blood` в PATH. Для другого пути к компилятору задайте `BLOOD_CC`. Сборка использует универсальный профиль CPU и уровень оптимизации 1.

Выполните из корня репозитория.

```bash
work=$(mktemp -d)
bash client/codecs.sh fetch "$work/archives"
bash client/codecs.sh linux "$work/archives" "$work/libs"
export HOSHIRO_CODECS="$work/libs/vendor"
bash client/build.sh "$work/build"
"$work/build/hoshiro" --version
```

Сценарий загрузки проверяет [SHA-256 исходных архивов](codecs.sha256). Для повторной сборки с уже полученными архивами пропустите `fetch` и используйте новые каталоги вывода. `build.sh` генерирует каталог весов, проверяет синтаксис C, выполняет проверку типов, линтер и встроенные тесты Blood. Самостоятельная сборка не содержит ключей подписи. Для проверки клиента с установленным официальным комплектом используйте отдельный путь.

```bash
"$work/build/hoshiro" verify --runtime-root "$HOME/.local/share/hoshiro"
"$work/build/hoshiro" config --profile qwen4-v4-mid --ctx-size auto
bash client/check-release.sh "$HOME/.local/share/hoshiro/current"
```

Подмена файлов внутри подписанной установки нарушит проверку целостности. При работе из исходников не заменяйте ими компоненты установленной версии.

## Кросс-сборка для Windows x64

Дополнительно нужны MinGW-w64, LLD, GNU binutils, zip, unzip, iconv и NSIS с целевой платформой amd64-unicode. Выполните в том же терминале.

```bash
bash client/codecs.sh windows "$work/archives" "$work/win-libs"
export HOSHIRO_WIN_CODECS="$work/win-libs/vendor"
bash client/build.sh "$work/both" --windows
bash client/installer/models.sh "$work/gui"
```

Сценарий `windows.sh` использует LLVM IR из Blood и статически связывает кодеки. Список импортируемых DLL сохраняется в `$work/both/windows/imports.txt`. Мастер `Models.exe` вызывает команду `prepare` в том же каталоге.

Для воспроизведения упаковки из уже проверенного и распакованного официального ZIP передайте путь к этому каталогу как `WIN_BUNDLE`. Дистрибутив собирается в новом каталоге. Условия для бинарного ядра изложены в [LICENSE-BINARY.txt](../LICENSE-BINARY.txt).

```bash
bash client/installer/package.sh "$WIN_BUNDLE" "$work/package"
bash client/installer/online.sh "$work/package/HoshiroEngine-0.5.2-Windows-x64-Offline.exe" "$work/bootstrap"
```

Сетевой мастер проверяет точный размер и SHA-256 автономного EXE перед его запуском. Подпись пакета независимо проверяется клиентом. Драйвер NVIDIA и модель устанавливаются отдельно.
