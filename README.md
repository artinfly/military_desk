# military_desk — «Военно-учётный стол»

Веб-версия АС «Военно-учётный стол» на Django + PostgreSQL: учётные карточки
работников, воинский учёт, справочники, перенос данных из старой программы и отчёты.

В репозитории код, тесты и документация. Реальные персональные данные, рабочие
выгрузки, резервные копии и настройки `.env` не должны попадать в Git.

[Карточки, отчёты, роли и перенос данных](docs/usage.md)

## Структура проекта

Каждое приложение в `apps/` отвечает за свою область и содержит свои модели, страницы,
адреса, шаблоны, админку и тесты.

```
config/
  settings.py       единые настройки из .env и переменных окружения
  urls.py          корневые адреса: админка и адреса приложений
apps/
  core/            каркас сайта: меню (navigation.py), главная страница
  accounts/        пользователи (своя модель User с отчеством и подразделением), вход, роли
  references/      справочники (18): общий шаблон Reference, реестр registry.py,
                   каталог, списки с поиском, добавление и правка
  personnel/       учётная карточка (Person) и её разделы: документы, адреса,
                   родственники, образование, назначения, доп. атрибуты
  military/        воинский учёт (MilitaryRecord: документ, ВУС, звание, военкомат,
                   бронирование), история приписки и увольнения забронированных;
                   массовые операции (services.py, страница «Операции»)
  reports/         отчёты в Excel (только чтение): реестр отчётов, численность для главной,
                   отчёт по фильтру
  legacy/          перенос старой базы, кадровый обмен и обработка DBF
templates/         общие шаблоны: каркас страницы (base.html), вход, includes/ (формы, страницы)
static/            CSS (в стиле supply_service: тёмная панель, оранжевый акцент) и шрифт Golos Text
manage.py          команды проекта: runserver, migrate, createsuperuser, test и др.
pyproject.toml     правила форматирования black и isort
requirements.txt   библиотеки с точными версиями
.env.example       образец настроек для .env
```

Все страницы открываются только после входа. Новое приложение подключается в
`config/settings.py` (INSTALLED_APPS) и `config/urls.py`, свой раздел меню —
в `apps/core/navigation.py`.

## Что нужно заранее

- Python 3.14
- PostgreSQL (16 и новее); папка `PostgreSQL\<версия>\bin` в PATH — драйвер `psycopg`
  использует библиотеку PostgreSQL оттуда
- git

## Установка с нуля

Команды выполняются в терминале из папки проекта (Windows).

1. Скачать проект:

   ```bash
   git clone https://github.com/artinfly/military_desk.git
   cd military_desk
   ```

2. Создать виртуальное окружение и поставить библиотеки.
   У проекта свой Python в папке `.venv`, чтобы его библиотеки не мешали другим проектам.

   ```bash
   py -3.14 -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Создать файл настроек `.env`: скопировать `.env.example` в `.env` и заполнить.
   - `SECRET_KEY` — получить командой ниже и вставить результат:

     ```bash
     .venv\Scripts\python.exe -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
     ```

   - `DEBUG=True` — только для локальной разработки; на рабочем сервере `DEBUG=False`.
   - `DB_USER`, `DB_PASSWORD`, `DB_HOST` — пользователь, пароль и адрес PostgreSQL.
   - `DB_NAME` — имя базы (по умолчанию `military_desk_test`).

4. Создать пустую базу с именем из `DB_NAME` (например, в DBeaver:
   правой кнопкой по «Базы данных» → «Создать новую базу данных»).
   Django создаёт таблицы, но не саму базу.

5. Создать таблицы в базе:

   ```bash
   .venv\Scripts\python.exe manage.py migrate
   ```

6. Создать администратора (пароль вводится в терминале и не отображается):

   ```bash
   .venv\Scripts\python.exe manage.py createsuperuser
   ```

7. Запустить сервер разработки и открыть http://127.0.0.1:8000/
   (админка — http://127.0.0.1:8000/admin/). Остановить — Ctrl+C.

   ```bash
   .venv\Scripts\python.exe manage.py runserver
   ```

## После обновления кода

```bash
git pull
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe manage.py migrate
```

`pip install` ставит новые библиотеки, если они появились, `migrate` применяет
новые изменения базы.

## Настройки разработки и сервера

`manage.py`, `wsgi.py` и `asgi.py` используют `config.settings`.
Для локального запуска в `.env` установите `DEBUG=True`, для рабочего сервера
`DEBUG=False` и непустой `ALLOWED_HOSTS`. Production-статику раздаёт WhiteNoise.

Запуск на сервере:

```bash
export DJANGO_SETTINGS_MODULE=config.settings
python manage.py migrate
python manage.py collectstatic --noinput
gunicorn config.wsgi --bind 127.0.0.1:8000
```

За nginx в `.env` сервера задаются `USE_X_FORWARDED_HOST` и `CSRF_TRUSTED_ORIGINS`;
если несколько сервисов открываются по одному имени — свои `SESSION_COOKIE_NAME`
и `CSRF_COOKIE_NAME` (см. `.env.example`).

## Тесты и форматирование

```bash
.venv\Scripts\python.exe manage.py test
```

Django создаёт временную тестовую базу, поэтому пользователю PostgreSQL нужно право
`CREATEDB`. Код форматируется black и isort (в VS Code — при сохранении файла). После изменения настроек выполните `python manage.py check` и `python manage.py test`.
Тесты создают собственные записи в изолированной тестовой базе; отдельный генератор
демоданных не требуется. На рабочей базе не запускайте тестовые загрузки.
Для рабочей установки дополнительно выполните `python manage.py check --deploy`.
