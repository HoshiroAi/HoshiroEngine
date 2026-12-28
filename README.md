![HoshiroEngine — звезда над горной вершиной на фоне восходящего солнца](assets/hoshiro.webp)

<p align="center">
  <strong>Локальный запуск Qwen4 Mid с DFlash2 на GeForce RTX 3060 12 ГиБ</strong><br>
  Linux x86-64 &nbsp;·&nbsp; 0.3.0 beta 1 &nbsp;·&nbsp; Веб-чат, терминал и API
</p>

<p align="center">
  <a href="#start">Быстрый старт</a> &nbsp;·&nbsp;
  <a href="#weights">Файлы модели</a> &nbsp;·&nbsp;
  <a href="#api">API</a> &nbsp;·&nbsp;
  <a href="#offline">Установка без сети</a> &nbsp;·&nbsp;
  <a href="https://github.com/HoshiroAi/HoshiroEngine/releases/tag/v0.3.0-beta.1">Скачать релиз</a>
</p>

**HoshiroEngine** запускает языковую модель на вашем компьютере. Задайте вопрос
в браузере, вызовите модель из терминала или подключите приложение с поддержкой
OpenAI API. После установки и импорта весов можно отключить интернет.

В комплект входят вычислительное ядро, токенизатор, библиотеки CUDA и веб-чат.
Для ускорения генерации DFlash2 предлагает продолжение, а основная модель
проверяет предложенные токены. Собирать проект и устанавливать CUDA Toolkit не нужно.

<a id="start"></a>
## Быстрый старт

> **Перед установкой** проверьте, что у вас Linux x86-64 и одна RTX 3060 **12 ГиБ**.
> Бета работает с [тремя конкретными файлами GGUF](#weights). Веса в архив не входят.
> [Все требования →](#requirements)

**1. Установите движок** в обычном терминале без `sudo`.

```sh
curl -fsSL https://github.com/HoshiroAi/HoshiroEngine/releases/download/v0.3.0-beta.1/install.sh -o hoshiro-install.sh && sh hoshiro-install.sh
```

Установщик проверит систему, скачает примерно 465 МиБ, сверит SHA-256 и подпись
перед распаковкой. Программа появится в `~/.local/bin`. Можно также
[прочитать сценарий](install.sh) или [скачать его отдельно](https://github.com/HoshiroAi/HoshiroEngine/releases/download/v0.3.0-beta.1/install.sh).

**2. Подключите модель.** Замените путь в кавычках на папку с весами.
Клиент проверит файлы на месте и запомнит пути. Вторая копия весов не нужна.

```sh
~/.local/bin/hoshiro import "/путь/к/весам"
```

**3. Запустите чат.**

```sh
~/.local/bin/hoshiro serve
```

Дождитесь сообщения о готовности и откройте **[http://127.0.0.1:8080](http://127.0.0.1:8080/)**.
Оставьте терминал открытым. Чтобы остановить сервер, нажмите Ctrl+C.
При следующем запуске достаточно повторить шаг 3.

<details>
<summary>Установить движок и подключить модель за один запуск</summary>

Если вы уже [скачали установщик](https://github.com/HoshiroAi/HoshiroEngine/releases/download/v0.3.0-beta.1/install.sh)
и сохранили его как `install.sh`, передайте путь к папке с весами.

```sh
sh install.sh --models "/путь/к/весам"
~/.local/bin/hoshiro serve
```

Для проверки системных требований без загрузки пакета выполните `sh install.sh --check`.

</details>

<a id="weights"></a>
## Файлы модели

Нужны обе части **Qwen4-35B-A3B-Mid** и модель **DFlash2 Q6_K**. Получите их
из доступного вам источника с правом использования весов. Сложите все три файла
в одну папку. Общий размер — около 29,7 ГБ.

```text
models/
├── Qwen4-35B-A3B-Mid-00001-of-00002.gguf
├── Qwen4-35B-A3B-Mid-00002-of-00002.gguf
└── qwen4-dflash2-q6_k.gguf
```

Другие варианты квантования, включая стандартный IQ4_XS, пока не поддерживаются.
Переименование несовместимого файла не изменит его формат.

<details>
<summary>Контрольные суммы и загрузка со своего сервера</summary>

| Файл | SHA-256 |
| --- | --- |
| Qwen4-35B-A3B-Mid-00001-of-00002.gguf | `6f0d5b252a043f52ee75ae1f20a36471b4cdd3ddd053bf1a7e9815b418605869` |
| Qwen4-35B-A3B-Mid-00002-of-00002.gguf | `bc58fdf89fe61b1cb99a79ec907778730437de24202f5b5c3eb32b51cbb5aa24` |
| qwen4-dflash2-q6_k.gguf | `f265f6b9730911b63b854e4c15de740205300dcce5b8effcab51f0334c33d169` |

Если файлы доступны в одном каталоге на вашем HTTPS-сервере, укажите его адрес
вместо примера. Клиент проверит скачанные файлы и зарегистрирует модель.
При поддержке диапазонов сервером прерванную загрузку можно продолжить.

```sh
~/.local/bin/hoshiro pull hoshiro-qwen4-mid --from-url https://example.org/models
```

</details>

<a id="api"></a>
## Терминал и API

Пока сервер работает, во втором терминале можно отправить вопрос без браузера.

```sh
~/.local/bin/hoshiro run hoshiro-qwen4-mid "Объясни двоичный поиск в двух предложениях"
```

Для приложений с поддержкой OpenAI API задайте базовый адрес
`http://127.0.0.1:8080/v1` и имя модели `hoshiro-qwen4-mid`.
Сервер принимает только локальные подключения. Ключ не требуется.
Не открывайте этот порт во внешнюю сеть.

```sh
curl -fsS http://127.0.0.1:8080/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "hoshiro-qwen4-mid",
    "messages": [{"role": "user", "content": "Почему звёзды мерцают?"}],
    "temperature": 0,
    "max_tokens": 256
  }'
```

| Метод | Назначение |
| --- | --- |
| `GET /health` | Проверить готовность модели |
| `GET /v1/models` | Получить список моделей |
| `POST /v1/chat/completions` | Передать историю диалога |
| `POST /v1/completions` | Продолжить текст |

Для потоковых ответов SSE добавьте `"stream": true`. Бета обрабатывает один
текстовый запрос за раз и выбирает наиболее вероятный токен. Контекст ограничен
4096 токенами на запрос и ответ вместе. На вход доступно до 3968 токенов
с учётом разметки. Поддержки изображений и вызова инструментов пока нет.

<a id="requirements"></a>
## Системные требования

| Компонент | Для 0.3.0 beta 1 |
| --- | --- |
| Видеокарта | Одна NVIDIA GeForce RTX 3060 12 ГиБ, SM 8.6, свободно от 11 600 МиБ |
| Драйвер | NVIDIA 620.85.02 или новее с NVML и `nvidia-smi` |
| Система | Linux x86-64, glibc 2.38+, пользовательская сессия systemd и cgroup v2 с учётом памяти |
| Оперативная память | От 12 ГиБ доступно, включая 7680 МиБ свободных страниц |
| Программы | `/usr/bin/python3` 3.10+, OpenSSL CLI, sh и curl для скачивания |
| Диск | 3 ГиБ на установку плюс место для весов |

Проверено на Omarchy (Arch Linux). Чистые установки Ubuntu и Debian ещё
требуют проверки. Поддержка Windows, WSL2 и других видеокарт не заявлена.

<a id="offline"></a>
## Установка без сети

Сохраните три файла со страницы [релиза](https://github.com/HoshiroAi/HoshiroEngine/releases/tag/v0.3.0-beta.1)
в одном каталоге. Перенесите их на целевой компьютер и выполните команду в этом каталоге.

- [install.sh](https://github.com/HoshiroAi/HoshiroEngine/releases/download/v0.3.0-beta.1/install.sh)
- [HoshiroEngine-0.3.0-beta.1-linux-x86_64-sm86.tar](https://github.com/HoshiroAi/HoshiroEngine/releases/download/v0.3.0-beta.1/HoshiroEngine-0.3.0-beta.1-linux-x86_64-sm86.tar)
- [HoshiroEngine-0.3.0-beta.1-linux-x86_64-sm86.tar.sig](https://github.com/HoshiroAi/HoshiroEngine/releases/download/v0.3.0-beta.1/HoshiroEngine-0.3.0-beta.1-linux-x86_64-sm86.tar.sig)

```sh
sh install.sh --archive HoshiroEngine-0.3.0-beta.1-linux-x86_64-sm86.tar
```

Установщик проверяет архив по встроенным ключу и контрольной сумме.
Для самостоятельной проверки в репозитории есть [открытый ключ](hoshiro.pub)
и [SHA256SUMS](SHA256SUMS). Архив GitHub **Source code** содержит только открытую часть проекта.

## Управление

| Команда | Что делает |
| --- | --- |
| `~/.local/bin/hoshiro doctor` | Проверяет окружение, установку и импортированную модель |
| `~/.local/bin/hoshiro models` | Показывает зарегистрированную модель |
| `~/.local/bin/hoshiro update /путь/к/версии --channel beta` | Устанавливает обновление из распакованного комплекта |
| `~/.local/bin/hoshiro rollback` | Возвращает предыдущую установленную версию |
| `~/.local/bin/hoshiro remove hoshiro-qwen4-mid` | Снимает регистрацию модели, сохраняя файлы |
| `~/.local/bin/hoshiro uninstall` | Удаляет приложение, сохраняя веса и доверенный ключ |

Перед обновлением, откатом и удалением остановите сервер. Если запуск прерван
из-за нехватки памяти, закройте другие программы генерации и проверьте
`nvidia-smi` и `free -m`. Важны оба показателя RAM, `available` и `free`.

## Лицензии

Клиент, HTTP-интерфейс и сценарии распространяются по [Apache 2.0](LICENSE).
Бесплатное закрытое ядро поставляется на [отдельных условиях](LICENSE-BINARY.txt).
Уведомления о сторонних компонентах находятся в `~/.local/share/hoshiro/current/NOTICE-runtime`,
список файлов — в `sbom.json` рядом с ним. Веса лицензируются отдельно.
