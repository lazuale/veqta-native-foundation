# Проверка и сопровождение

## Окружение

[config/settings.py](../config/settings.py) не содержит конфигурации PROD.
Запускается только явно выбранный отдельный NF-контур.

| Переменная | Допустимое значение |
| --- | --- |
| VEQTA_NF_ENV | isolated |
| VEQTA_NF_MODE | migration или runtime |
| DB_HOST | 127.0.0.1 |
| DB_NAME | veqta_nf |
| DB_USER | veqta_nf_migrator или veqta_nf_runtime соответственно режиму |
| DB_PORT | 1024–65535, кроме 5432 и 55439 |
| DB_PASSWORD | Пароль отдельной роли |
| DJANGO_SECRET_KEY | Уникальный случайный ключ, не менее 50 символов |

Тестовая БД называется test_veqta_nf. В CI миграционная роль имеет CREATEDB
и запускает Django TestCase / TransactionTestCase. Отдельная runtime-роль
не имеет CREATE/CREATEDB/CREATEROLE/SUPERUSER и используется браузером и HTTP
smoke. Локальная MEDIA_ROOT установлена в private/originals внутри проекта;
ключ FileField — originals/UUID относительно неё. Публичного MEDIA URL нет.

Параметры CI и его синтетические пароли не использовать в рабочих окружениях.
Рабочие DEV, PROD, N09 и pg-analytics не являются испытательным контуром.

## CI

```mermaid
flowchart TD
    A["Checkout конкретного SHA"] --> B["Python + пакеты по хэшам"]
    B --> C["PostgreSQL 19.0<br/>отдельные роли"]
    C --> D["Django check, migrate,<br/>makemigrations --check"]
    D --> E["Ruff lint + format<br/>check --deploy"]
    E --> F["Django TestCase / TransactionTestCase<br/>coverage --branch, порог 98%"]
    F --> G["Синтетические данные<br/>runtime-роль"]
    G --> H["Playwright<br/>8 экранов на 4 размерах"]
    H --> I["HTTP smoke"]
    I --> J["pg_dump / pg_restore + файлы"]
    J --> K["REVISION + SHA256SUMS + артефакт"]
```

Команды из [native-ci.yml](../.github/workflows/native-ci.yml) выполняются
только на допущенной одноразовой БД. Для диагностики конкретного участка
в уже подготовленном тестовом окружении:

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test tests.test_workflows --noinput
python manage.py test tests.test_context_originals --noinput
ruff check activity accounts config manage.py
ruff format --check activity accounts config tests manage.py --exclude '*/migrations/*'
```

CI использует coverage.py для accounts/activity/config без миграций.
Порог проверяет совокупное покрытие строк и ветвлений, не процент возможных
бизнес-состояний. Не добавлять исключения ради процента покрытия.

## Тесты по назначению

| Что проверяем | Файл |
| --- | --- |
| Реальные рабочие сценарии отдела, история и права | [test_workflows.py](../tests/test_workflows.py) |
| Матрица HTTP/полномочий и состояний, CHECK/FK/UNIQUE, Admin, конфигурация | [test_backend_gate.py](../tests/test_backend_gate.py) |
| Гонки состояний и назначений на PostgreSQL | [test_concurrency.py](../tests/test_concurrency.py), [test_backend_races.py](../tests/test_backend_races.py) |
| Загрузка, выдача, ошибки Storage/SQL, блокировки | [test_context_originals.py](../tests/test_context_originals.py) |
| Выбор архива, GET-фрагменты, валидация ID | [test_picker.py](../tests/test_picker.py) |
| Регрессии Admin, группировки, фильтров, прав и пагинации | [test_review.py](../tests/test_review.py) |
| Имя, предпросмотр, сортировка, возврат | [test_ui_residual.py](../tests/test_ui_residual.py) |
| Браузер и тестовые данные | [browser_ci.cjs](../tests/browser_ci.cjs), [browser_seed.py](../tests/browser_seed.py) |
| HTTP под runtime-ролью | [runtime_smoke.py](../tests/runtime_smoke.py) |

В артефакте CI сначала сверить REVISION и SHA256SUMS. tests.log содержит
названия и результаты тестов, coverage.json — непокрытые строки и дуги,
ruff.json — нарушения, format.diff должен быть пустым. Для миграций смотреть
migration-check.log; runtime-identity.txt и runtime-smoke.log — проверка роли
и сохранения; browser.log и PNG — сценарии UI; restore.log — сверка данных
восстановленной БД и оригиналов.

## Разбор отказов

| Симптом | Сначала проверить | Дальше |
| --- | --- | --- |
| Не видна работа, хотя она существует | Права чтения и GET scope=mine/status=open | Выбрать «Все»; проверить WorkFilter и access.py |
| 403 на POST | Сессию и CSRF, базовое право, затем право объекта | Форма/представление, не выдавать staff или superuser ради обхода |
| 409 | Актуальное состояние/anchor | Открыть карточку заново |
| 200, но не сохранено | Ошибки формы и отсутствие data-action-saved | Исправить реквизиты; загрузить файл повторно при необходимости |
| Подтверждённый POST, сбой обновления | Наличие уведомления об ошибке GET | Обновить карточку, не повторять POST |
| 503 на выдаче файла | Доступность закрытого пути и Storage, технический журнал | Не заменять файл вручную |
| Не подтверждена регистрация после записи байтов | Архив и привязку, журнал ошибки | Сверить путь, размер и SHA-256 перед решением об очистке или повторе |

Если меняется право, начните с матрицы test_route_authorization_and_http_methods.
При добавлении перехода состояния — с матрицы test_work_and_request_state_matrix
и конкурентных сценариев. Если корректировка не меняет ни одного поля, новый
факт изменения не нужен. Историю уточняют предусмотренной формой, а не
редактированием прежнего WorkEntry в SQL.

## До промышленного запуска

- Проверить реальный HTTPS-прокси: CI HTTP сообщает W004, W008, W012, W016.
- Согласовать ограничения тела HTTP-запроса, свободное место и резервные копии
  хранилища. Лимит 100 МиБ проверяется формой на один оригинал, а не прокси.
- Проверить рабочие SQL ACL, нагрузку, мониторинг, аудит зависимостей,
  восстановление и сверку неопределённых файлов на реально выбранном стенде.

Порядок промышленного развёртывания и SMB не утверждены. Успешный CI
не означает выполнение этих пунктов.
