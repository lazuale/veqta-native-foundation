# Локальная разработка

Для разработки используется отдельный Linux-стенд: точная версия Python из
[`.python-version`](../.python-version), PostgreSQL 19.0, Docker и свободные
порты 55440 и 8766 на loopback. Контейнер ниже содержит только тестовые данные.
Не выполнять эти команды на сервере с рабочими БД либо рабочим файловым архивом.

Все команды — из каталога репозитория в одной оболочке Bash. Если команда
возвращает ошибку, остановитесь и устраните причину; не подменяйте адрес БД
или роль рабочими значениями.

## Python

```bash
python3.14 -c 'import platform; print(platform.python_version())'
cat .python-version
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.lock
python -m pip check
```

Версии Python должны совпадать. JS и CSS поставляются готовыми файлами, Node.js
не нужен для запуска веб-приложения. Playwright нужен только для браузерных
проверок; полностью воспроизводимый набор проверок запускается в CI.

## Изолированная база данных

Выберите свободный порт 55440. Docker не должен переиспользовать существующий
контейнер или том. Создайте одноразовые пароли в текущей оболочке:

```bash
export VEQTA_NF_ENV=isolated VEQTA_NF_MODE=migration
export DB_HOST=127.0.0.1 DB_PORT=55440 DB_NAME=veqta_nf
export DB_USER=veqta_nf_migrator
export DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(64))')"
export POSTGRES_PASSWORD="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export DB_PASSWORD="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export RUNTIME_PASSWORD="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export PG_CONTAINER="veqta-local-$(python -c 'import secrets; print(secrets.token_hex(6))')"
docker run --rm -d --name "$PG_CONTAINER" \
  -e POSTGRES_PASSWORD -e POSTGRES_DB=veqta_nf \
  -p 127.0.0.1:55440:5432 postgres:19.0
```

Проверьте запуск и состояние контейнера:

```bash
docker exec "$PG_CONTAINER" pg_isready -U postgres -d veqta_nf
docker exec "$PG_CONTAINER" psql -X -U postgres -d veqta_nf -c 'SHOW server_version;'
```

Если сервер ещё запускается, дождитесь готовности по `pg_isready`.
Затем создайте две роли только в этом контейнере:

```bash
docker exec -i "$PG_CONTAINER" psql -X -v ON_ERROR_STOP=1 \
  -v migrator_password="$DB_PASSWORD" -v runtime_password="$RUNTIME_PASSWORD" \
  -U postgres -d postgres <<'SQL'
CREATE ROLE veqta_nf_migrator LOGIN CREATEDB NOSUPERUSER NOCREATEROLE
  NOREPLICATION NOBYPASSRLS PASSWORD :'migrator_password';
CREATE ROLE veqta_nf_runtime LOGIN NOCREATEDB NOSUPERUSER NOCREATEROLE
  NOREPLICATION NOBYPASSRLS PASSWORD :'runtime_password';
ALTER DATABASE veqta_nf OWNER TO veqta_nf_migrator;
SQL
```

## Схема и вход

В режиме migration:

```bash
python manage.py check
python manage.py migrate
python manage.py makemigrations --check --dry-run
python manage.py createsuperuser
python manage.py collectstatic --noinput
```

Предоставьте runtime-роль только в одноразовой БД, как в CI:

```bash
docker exec -i "$PG_CONTAINER" psql -X -v ON_ERROR_STOP=1 \
  -U postgres -d veqta_nf <<'SQL'
GRANT CONNECT ON DATABASE veqta_nf TO veqta_nf_runtime;
GRANT USAGE ON SCHEMA public TO veqta_nf_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO veqta_nf_runtime;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO veqta_nf_runtime;
REVOKE ALL ON django_migrations FROM veqta_nf_runtime;
GRANT SELECT ON django_migrations TO veqta_nf_runtime;
SQL
```

Для локальной работы под ролью приложения запускайте веб-сервер в дочернем
процессе с другим окружением, не изменяя миграционное окружение оболочки:

```bash
VEQTA_NF_MODE=runtime DB_USER=veqta_nf_runtime DB_PASSWORD="$RUNTIME_PASSWORD" \
  python manage.py runserver 127.0.0.1:8766 --insecure
```

`--insecure` здесь только включает раздачу локальной статики при DEBUG=False.
Не использовать runserver для промышленной эксплуатации. Откройте
http://127.0.0.1:8766/login/ и войдите под созданной учётной записью.
В Admin заполните направления, виды операций и документов, организации,
участки и СИЗ. Для работы с кадровым справочником используйте синтетическую
выгрузку по [описанию импорта](workwear.md). Не копируйте личные файлы
сотрудников или рабочие документы в тестовый стенд.

## Проверки

Остановите локальный веб-сервер (Ctrl+C). Родительская оболочка остаётся в
режиме migration; Django создаёт и удаляет отдельную БД test_veqta_nf.

```bash
python -m unittest tests.test_import_boundaries
python manage.py test tests --noinput
python manage.py makemigrations --check --dry-run
ruff check activity accounts config catalogs documents shared workwear tests manage.py
ruff format --check activity accounts config catalogs documents shared workwear tests manage.py --exclude '*/migrations/*'
```

Браузерные, конкурентные, нагрузочные проверки, проверка зависимостей и
восстановление синтетической базы входят в
[GitHub Actions](../.github/workflows/native-ci.yml). Перечень проверок и
назначение файлов описаны в [сопровождении](acceptance.md).

## Завершение

Остановите только созданный выше контейнер, когда тестовые данные больше не
нужны:

```bash
docker stop "$PG_CONTAINER"
unset POSTGRES_PASSWORD DB_PASSWORD RUNTIME_PASSWORD DJANGO_SECRET_KEY PG_CONTAINER
deactivate
```

При остановке контейнер удаляется. Локальные оригиналы в `private/originals`
и статика в `staticfiles` остаются в рабочей копии; их не добавляют в Git.
Удалять их можно только после проверки, что это исключительно одноразовые
локальные данные.
