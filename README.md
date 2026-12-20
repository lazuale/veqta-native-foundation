# VEQTA

Работы отдела, отправленные запросы, архив оригиналов и история действий.
Сотрудник регистрирует работу, указывает фактический результат и при необходимости
прикладывает служебную записку, отчёт или другой оригинал. Руководитель видит
ответственных, сроки и запросы, требующие ответа. Спецодежда — учёт фактов
заявок на СИЗ по общему кадровому справочнику, без учёта фактической выдачи.

## Где искать код

| Изменение | Файл |
| --- | --- |
| Поля работы или запроса | [activity/models.py](activity/models.py), [activity/forms.py](activity/forms.py) |
| Действия с работой или запросом | [activity/work_views.py](activity/work_views.py) |
| Архив, оригиналы, выдача | [documents/models.py](documents/models.py), [documents/forms.py](documents/forms.py), [documents/originals.py](documents/originals.py), [documents/views.py](documents/views.py) |
| Связь оригинала и работы | [activity/document_views.py](activity/document_views.py), [activity/originals.py](activity/originals.py) |
| Поиск, реестры, контроль | [activity/views.py](activity/views.py), [documents/views.py](documents/views.py), [workwear/views.py](workwear/views.py) |
| Право доступа к объекту | [activity/access.py](activity/access.py), [documents/access.py](documents/access.py), [workwear/access.py](workwear/access.py) |
| Управление пользователями, группами, справочниками | [accounts/admin.py](accounts/admin.py), [catalogs/admin.py](catalogs/admin.py) |
| Разметка и оформление | [templates/](templates/), templates приложений, [desktop.css](static/veqta/desktop.css) |
| Кадровый импорт 1С | [personnel/imports.py](personnel/imports.py), [import_personnel](personnel/management/commands/import_personnel.py) |
| Заявки СИЗ, массовый подбор и коррекция | [workwear/views.py](workwear/views.py), [workwear/services.py](workwear/services.py), [workwear/admin.py](workwear/admin.py) |
| Динамика интерфейса | [ui.js](static/veqta/ui.js) |

Пользователи, группы и разрешения — Django auth. Схему БД определяют модели
и миграции. Общие справочники принадлежат catalogs, архив — documents.
Корневые templates и static/veqta используются всеми разделами. Сохранение формы выполняет Django, в том числе при POST из HTMX.

## Документация разработчика

- [Устройство приложения](docs/architecture.md) — граф импортов и границы модулей.
- [Модель данных](docs/data-model.md) — ER-диаграмма, поля, связи, ограничения и смысл истории.
- [HTTP и права](docs/routes.md) — URL, обработчики, проверки и изменения.
- [Рабочие сценарии](docs/flows.md) — состояния, блокировки, файл и SQL.
- [Интерфейс](docs/ui-design.md) — дерево шаблонов, события HTMX, Bootstrap.
- [Проверка и сопровождение](docs/acceptance.md) — окружение CI, поиск регрессии, разбор отказов.

- [Спецодежда и кадровый справочник](docs/workwear.md) — импорт, подбор, регистрация и административная коррекция.

## Проверка

Версия Python — [.python-version](.python-version), пакеты —
[requirements.lock](requirements.lock), инструменты проверки —
[requirements-dev.lock](requirements-dev.lock). PostgreSQL 19.0.
Frontend: локальные Bootstrap 5.3.9, HTMX 4.0.2, Tom Select 2.7.0 для справочников, SVG Lucide; Chart.js 4.6.3 только в разделе «Контроль».

Автоматические проверки описаны в [native-ci.yml](.github/workflows/native-ci.yml).
Настройки принимают только отдельно допущенное окружение NF; порядок запуска
и ограничения приведены в [инструкции сопровождения](docs/acceptance.md).

Не запускайте миграции или тесты на действующих DEV, PROD, N09 и pg-analytics.
Этот репозиторий не содержит согласованной конфигурации промышленного развёртывания.
