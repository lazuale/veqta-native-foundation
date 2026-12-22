# VEQTA

VEQTA — рабочая система департамента: работы, отправленные запросы, архив оригиналов и история действий.
Сотрудник регистрирует работу, указывает фактический результат и при необходимости
прикладывает служебную записку, отчёт или другой оригинал. Руководитель видит
ответственных, сроки и запросы, требующие ответа. Спецодежда — учёт фактов
заявок на СИЗ по общему кадровому справочнику, без учёта фактической выдачи.

## Где искать код

| Изменение | Файл |
| --- | --- |
| Поля работы или запроса | [activity/models.py](activity/models.py), [activity/forms.py](activity/forms.py) |
| Действия с работой | [activity/work_views.py](activity/work_views.py) |
| Отправленные запросы и ответы | [activity/request_views.py](activity/request_views.py) |
| История работ и контрольные точки | [activity/history.py](activity/history.py) |
| Архив, оригиналы, выдача | [documents/models.py](documents/models.py), [documents/forms.py](documents/forms.py), [documents/originals.py](documents/originals.py), [documents/views.py](documents/views.py) |
| Связь оригинала и работы | [activity/document_views.py](activity/document_views.py), [activity/originals.py](activity/originals.py) |
| Выборки, поиск и фильтры | [activity/queries.py](activity/queries.py), [documents/queries.py](documents/queries.py), [workwear/queries.py](workwear/queries.py) |
| История оригиналов | [documents/history.py](documents/history.py) |
| Реестры, карточки и контроль | [activity/views.py](activity/views.py), [documents/views.py](documents/views.py), [workwear/views.py](workwear/views.py) |
| Общие ответы HTTP/HTMX и навигация | [shared/http.py](shared/http.py) |
| Право доступа к объекту | [activity/access.py](activity/access.py), [documents/access.py](documents/access.py), [workwear/access.py](workwear/access.py) |
| Управление пользователями, группами, справочниками | [accounts/admin.py](accounts/admin.py), [catalogs/admin.py](catalogs/admin.py) |
| Разметка и оформление | [templates/](templates/), [общий каркас реестров](templates/components/registry_page.html), templates приложений, [Sass-тема Bootstrap](frontend/veqta.scss) |
| Импорт справочников 1С | [catalogs/imports.py](catalogs/imports.py), [import_catalogs](catalogs/management/commands/import_catalogs.py) |
| Заявки СИЗ, массовый подбор и коррекция | [workwear/views.py](workwear/views.py), [workwear/services.py](workwear/services.py), [workwear/selection.py](workwear/selection.py), [workwear/forms.py](workwear/forms.py), [workwear/admin.py](workwear/admin.py) |
| Динамика интерфейса | [ui.js](static/veqta/ui.js) |

Пользователи, группы и разрешения — Django auth. Схему БД определяют модели
и миграции. Общие справочники принадлежат catalogs, архив — documents.
Корневые templates и static/veqta используются всеми разделами. Сохранение
формы выполняет Django, в том числе при POST из HTMX. Границы ответственности
и допустимые зависимости определены в [архитектуре](docs/architecture.md).

## Документация разработчика

- [Локальная разработка](docs/development.md) — подготовка отдельной БД, запуск, вход и тесты.
- [Устройство приложения](docs/architecture.md) — граф импортов и границы модулей.
- [Модель данных](docs/data-model.md) — ER-диаграмма, поля, связи, ограничения и смысл истории.
- [HTTP и права](docs/routes.md) — URL, обработчики, проверки и изменения.
- [Рабочие сценарии](docs/flows.md) — состояния, блокировки, файл и SQL.
- [Интерфейс](docs/ui-design.md) — дерево шаблонов, события HTMX, Bootstrap.
- [Протокол выпуска нового NF-контура](docs/release.md) — HTTPS, SQL ACL, резервирование, репетиция восстановления и допуск.
- [Проверка и сопровождение](docs/acceptance.md) — окружение CI, поиск регрессии, разбор отказов.
- [Спецодежда и кадровый справочник](docs/workwear.md) — импорт, подбор, регистрация и административная коррекция.

## Проверка

Версия Python — [.python-version](.python-version), пакеты —
[requirements.lock](requirements.lock), инструменты проверки —
[requirements-dev.lock](requirements-dev.lock). PostgreSQL 19.0.
Интерфейс: Django Templates, Bootstrap 5.3.9, HTMX 4.0.2, Tom Select 2.7.0,
Lucide 0.456.0; Chart.js 4.6.3 в разделе «Контроль». Готовые сборки находятся
в static/veqta/vendor.

Автоматические проверки описаны в [native-ci.yml](.github/workflows/native-ci.yml).
Настройки предназначены для изолированного окружения разработки и тестирования.
Не запускайте миграции или тесты на рабочих базах данных.
Требования к промышленной конфигурации приведены в [руководстве по сопровождению](docs/acceptance.md).
