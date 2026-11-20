# 🚀 Reels Factory — Автоматизированная фабрика Instagram Reels

Модульная, отказоустойчивая система для автоматического сбора видео-кружков из Telegram-каналов, их профессионального монтажа через аппаратный конвейер FFmpeg (с хромакеем, Sidechain Ducking, масками, уникализацией) и автопостинга в несколько аккаунтов Instagram по плавающему расписанию с веб-студией в стиле Apple macOS / iOS.

---

## 📱 Возможности системы

1. **🎨 Визуальная Студия в стиле Apple (`http://127.0.0.1:8080`)**:
   - **Вкладка 1 «Студия дизайна»**: Интерактивный предпросмотр в титановом корпусе iPhone 15 Pro (9:16) с математической точностью 1:1 к итоговому MP4. Свободное 2D-перетаскивание кружка и баннера мышкой с **магнитным прилипанием к центру (`±12px`)**, появлением неоновой направляющей линии, кнопками «🎯 По центру», живыми слайдерами размытия, затухания, безопасных зон и встроенным плеером реального рендера.
   - **Вкладка 2 «Аккаунты и API»**: Визуальный конфигуратор токенов Telegram, Cloudflare R2, Google Gemini AI и мульти-аккаунтов Instagram с кнопкой мгновенной проверки R2.
   - **Вкладка 3 «Очередь и ферма»**: Счётчики очереди в реальном времени, переключатель «⚡ Режим автопилота», таблица последних роликов с превью и действиями («Одобрить», «Смотреть», «Удалить»), живая консоль логов с автопрокруткой.

2. **⚙️ Производительный рендеринг через FFmpeg**:
   - Строго по **1 видео одновременно** (подходит для ПК с 8 ГБ ОЗУ и Linux VPS с 4 ГБ ОЗУ).
   - Автоматический расчет высоты плашки баннера без обрезки текста.
   - Прозрачный оверлей с быстрым кодеком `qtrle` (30 fps).
   - Сглаживание маски кружка (Lanczos + Anti-aliasing).
   - Мягкая тень под кружком и тонкий полупрозрачный белый ободок.
   - Аудио Sidechain Ducking (музыка плавно затихает во время речи в кружке).
   - Умная обрезка начальной тишины (`silenceremove`).
   - Защита от алгоритмов Reels (микро-джиттер скорости, кроп, шум, фейд).

3. **🤖 Автономность и контроль**:
   - Сбор из Telegram-каналов через Telethon userbot в реальном времени + CLI `--backfill N`.
   - Поддержка локальной папки `data/input_local/` (с автокропом 9:16).
   - Telegram-бот управления на `aiogram 3.x` с кнопками модерации.
   - Автопостинг через Instagram Graph API `v24.0` (Instagram Login) без Facebook.
   - Автопродление Long-lived токенов каждые 45 дней.
   - SQLite база данных с WAL-режимом (`data/state.db`) — состояние сохраняется при перезагрузках.

---

## 🛠️ Быстрый старт на Windows

### 1. Запуск в 1 клик
Дважды кликните по файлу:
```batch
start_farm.bat
```
Либо в терминале PowerShell:
```powershell
.\.venv\Scripts\python.exe main.py
```

### 2. Открытие Студии управления
Перейдите в браузере по адресу:
👉 **[http://127.0.0.1:8080](http://127.0.0.1:8080)**

В Студии вы сможете:
- Визуально настроить положение кружка и баннера, выбрать видео-фон и музыку.
- Ввести ключи API и токены во вкладке «Аккаунты и API».
- Следить за рендерингом и очередью публикаций во вкладке «Очередь и ферма».

---

## 🚂 Деплой на Railway (Linux-контейнер Docker)

Проект полностью готов к деплою в один клик на **Railway** без необходимости настраивать Linux вручную.

### 1. Подготовка Telegram StringSession (один раз на ПК)
Поскольку контейнер на Railway работает без интерактивного терминала, авторизуйте аккаунт Telegram один раз локально:
```bash
python scripts/make_tg_session.py
```
Скрипт запросит ваш номер телефона и код из Telegram, после чего выведет длинную строку `TG_SESSION_STRING`. Сохраните её.

### 2. Загрузка репозитория на GitHub / Railway
1. Создайте приватный репозиторий на GitHub и отправьте код:
   ```bash
   git init
   git add .
   git commit -m "Initial commit for Railway"
   git remote add origin <URL_ВАШЕГО_РЕПОЗИТОРИЯ>
   git push -u origin main
   ```
2. Откройте [railway.com](https://railway.com) -> **New Project** -> **Deploy from GitHub repo**.
3. Railway автоматически обнаружит `Dockerfile`, установит `ffmpeg` и запустит ферму.

### 3. Переменные окружения (Railway Dashboard -> Variables)
Добавьте переменные в панели Railway:
- `PORT` = `8080` (Railway также может назначать его автоматически)
- `STUDIO_USER` = `admin` (ваш логин для входа в Студию)
- `STUDIO_PASSWORD` = `ваш_надежный_пароль` (защищает веб-интерфейс и API)
- `PUBLIC_BASE_URL` = `https://ваш-проект.up.railway.app` (домен Railway для прямой раздачи MP4 в Instagram без Cloudflare R2)
- `TELEGRAM_API_ID` и `TELEGRAM_API_HASH` = ваши API ключи с `my.telegram.org`
- `TG_SESSION_STRING` = строка сессии из шага 1
- `BOT_TOKEN` и `ADMIN_CHAT_ID` = токен бота управления и ваш ID
- `IG_ACC1_USER_ID` и `IG_ACC1_ACCESS_TOKEN` = данные первого Instagram-аккаунта

> [!NOTE]
> При старте контейнера, если `assets/banner_alpha.mov` отсутствует, система **автоматически соберёт его** из `assets/banner_green.mp4` без участия человека!

---

## 🐧 Перенос и запуск на Linux VPS (Ubuntu / Debian)

Программа спроектирована с учетом работы на удаленном сервере без монитора (используется `opencv-python-headless` и кроссплатформенные пути `pathlib.Path`).

### 1. Установка системных пакетов
Подключитесь к вашему VPS по SSH и установите FFmpeg и Python:
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y ffmpeg python3 python3-venv python3-pip git
```

Проверьте установку FFmpeg:
```bash
ffmpeg -version
```

### 2. Клонирование проекта и настройка окружения
```bash
# Перейдите в директорию для проектов
cd /opt
git clone <URL_ВАШЕГО_РЕПОЗИТОРИЯ> reels_factory
cd reels_factory

# Создайте и активируйте виртуальное окружение
python3 -m venv .venv
source .venv/bin/activate

# Установите зависимости
pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Подготовка фонов и альфа-баннера
Если баннер ещё не подготовлен, запустите скрипт генерации `assets/banner_alpha.mov`:
```bash
python scripts/prep_banner.py
```

### 4. Настройка автозапуска через Systemd (Daemon)
Создайте файл сервиса:
```bash
sudo nano /etc/systemd/system/reels_factory.service
```

Вставьте следующую конфигурацию (замените `root` или пользователя на вашего, если отличается):
```ini
[Unit]
Description=Reels Factory Automation Farm
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=/opt/reels_factory
ExecStart=/opt/reels_factory/.venv/bin/python main.py
Restart=always
RestartSec=10
StandardOutput=append:/opt/reels_factory/data/logs/farm.log
StandardError=append:/opt/reels_factory/data/logs/farm.log
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

Сохраните файл (`Ctrl+O`, `Enter`, `Ctrl+X`) и активируйте сервис:
```bash
# Перезагрузка демонов systemd
sudo systemctl daemon-reload

# Включение автозапуска при старте сервера
sudo systemctl enable reels_factory

# Запуск сервиса
sudo systemctl start reels_factory

# Проверка статуса
sudo systemctl status reels_factory
```

### 5. Просмотр логов на VPS
```bash
# Просмотр логов в реальном времени:
journalctl -u reels_factory -f

# Или напрямую из файла логов:
tail -f /opt/reels_factory/data/logs/farm.log
```

---

## 📁 Структура проекта

```
reels_factory/
├── assets/                     # Статические ресурсы
│   ├── backgrounds/            # Папки с видео-фонами для каждого аккаунта (acc1, acc2, ...)
│   ├── music/                  # Фоновые аудио-треки (MP3 / WAV)
│   ├── masks/                  # Сгенерированные Pillow маски, тени и ободки
│   ├── banner_green.mp4        # Исходный баннер на зелёном фоне
│   └── banner_alpha.mov        # Готовый прозрачный баннер (Apple Animation / QTRLE)
├── data/
│   ├── input_local/            # Папка для ручного сброса кружков
│   ├── raw/                    # Скачанные кружки из Telegram
│   ├── rendered/               # Готовые смонтированные Reels
│   ├── logs/farm.log           # Ротируемый лог работы фермы
│   └── state.db                # SQLite база данных состояний
├── modules/
│   ├── config.py               # Загрузка настроек, бинарников FFmpeg и логгера
│   ├── database.py             # Работа с SQLite (таблицы videos, accounts_state)
│   ├── renderer.py             # Сборка комплексного FFmpeg-фильтра и монтаж
│   ├── reviewer.py             # Техническая валидация + Gemini Flash AI
│   ├── storage_r2.py           # Cloudflare R2 (временная загрузка и автоудаление)
│   ├── publisher.py            # Instagram Graph API (Instagram Login v24.0)
│   ├── collector.py            # Telethon userbot и сканер папки input_local
│   ├── bot_control.py          # Telegram-бот управления на aiogram 3
│   └── studio_ui.py            # Apple Web Studio & Control Center (FastAPI)
├── scripts/
│   ├── prep_banner.py          # Конвертация баннера с автодетектом границ
│   └── test_render.py          # Тестовый рендер без публикации
├── main.py                     # Главный оркестратор фермы
├── start_farm.bat              # Запуск на Windows в один клик
├── config.yaml                 # Настройки аккаунтов, таймингов и оформления
└── .env                        # Ключи API и токены (хранятся локально)
```

---

## 💬 Команды Telegram-бота управления

- `/status` — сводка по очереди роликов, ошибкам и состоянию аккаунтов.
- `/autopilot on` / `/autopilot off` — включение/выключение автопилота.
- `/pause <acc>` — временная приостановка постинга на конкретный аккаунт.
- `/resume <acc>` — возобновление работы аккаунта.
- `/backfill <N>` — заготовка N кружков из отслеживаемых Telegram-каналов впрок.

---

## 🔒 Безопасность и отказоустойчивость
- Все секретные ключи хранятся в `.env` и никогда не попадают в систему контроля версий.
- Если в `.env` не заполнены ключи какого-то модуля (например, нет Gemini API или Telegram Bot), модуль мягко отключается, а остальные продолжают работать.
- Видео-файлы после публикации автоматически удаляются как из бакета R2, так и с диска, сохраняя свободное место на сервере.
