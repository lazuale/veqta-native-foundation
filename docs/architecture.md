# Устройство приложения

## Поток HTTP

```mermaid
flowchart LR
    B["Браузер"] -->|"GET / POST"| M["Django middleware<br/>сессия, auth, CSRF"]
    M --> U["config/urls.py"]
    U --> A["Django Admin / LoginView"]
    U --> V["activity/urls.py"]
    U --> PW["workwear/urls.py"]
    PW --> PV["workwear/views.py"]
    PV --> PS["workwear/services.py"]
    PS --> ORM
    PV --> T
    A --> ORM
    IMP["import_personnel / personnel/imports.py"] --> ORM
    V --> R["views.py"]
    V --> W["work_views.py"]
    V --> D["document_views.py"]
    R --> ORM["Django ORM"]
    W --> ORM
    D --> ORM
    D --> S["Django Storage"]
    W --> S
    ORM --> PG[("PostgreSQL")]
    S --> F[("Закрытые оригиналы")]
    R --> T["Django Templates"]
    W --> T
    D --> T
    T -->|"HTML или фрагмент"| B
    D -->|"FileResponse"| B
```

Django проверяет вход, метод запроса, права и CSRF. Формы проверяют входные
данные. PostgreSQL контролирует ограничения и транзакции. Разметка не
предоставляет права доступа: скрытая кнопка — лишь представление уже допустимого
действия.

## Импорты прикладных модулей

Стрелка направлена **от импортирующего модуля к импортируемому**.
Ниже — внутренние импорты activity/accounts; импорты Django и стандартной
библиотеки, а также пустой пакет activity опущены.

```mermaid
flowchart TD
    U["activity/urls"] --> R["views"]
    U --> W["work_views"]
    U --> D["document_views"]
    R --> F["forms"]
    R --> H["view_helpers"]
    R --> A["access"]
    R --> M["models"]
    W --> F
    W --> H
    W --> A
    W --> M
    W --> O["originals"]
    D --> F
    D --> H
    D --> A
    D --> M
    D --> O
    D --> P["preview"]
    F --> A
    F --> M
    H --> A
    H --> M
    H --> N["naming"]
    M --> N
    M --> P
    O --> M
    ADM["activity/admin"] --> M
    AC["accounts/admin"] --> AU["accounts/models"]
```

Код прост в направлении зависимостей: чтение и запись используют модели,
а модели не импортируют представления.

| Модуль | Что в нём находится |
| --- | --- |
| [access.py](../activity/access.py) | Право чтения, управления конкретной работой, коррекции конкретного документа; допустимые исполнители. |
| [forms.py](../activity/forms.py) | ModelForm / Form, допустимые поля по сценарию, валидация дат, выбора оригиналов, вложенных форм. |
| [view_helpers.py](../activity/view_helpers.py) | Подготовка queryset, запись WorkEntry, сравнение реквизитов, anchor, выбор шаблона, возврат к реестру. |
| [naming.py](../activity/naming.py) | Чистые функции формирования названий. Общие для моделей и предпросмотра; не обращаются к БД. |
| [originals.py](../activity/originals.py) | Подготовка байтов до SQL, регистрация, контекстные вложения и диагностика отказа. |
| [preview.py](../activity/preview.py) | Тип по расширению и проверка сигнатуры. Не выдаёт файлы самостоятельно. |
| [views.py](../activity/views.py) | GET: списки, карточки, поиск, управленческие счётчики. |
| [work_views.py](../activity/work_views.py) | Запись работ, запросов и фактов. Смена состояния явно видна в обработчике. |
| [document_views.py](../activity/document_views.py) | Архив и привязка. Только этот модуль возвращает FileResponse. |

## Границы приложений

```mermaid
flowchart LR
    W["workwear"] -->|"Employee, current_employees"| P["personnel"]
    W -->|"общие справочники и Admin"| A["activity"]
    P -->|"Organization из общего каталога"| A
    W -.->|"AUTH_USER_MODEL"| U["accounts"]
    A -.->|"AUTH_USER_MODEL"| U
    W -->|"общий base, icon, pagination"| T["activity/templates"]
```

Сплошные стрелки между приложениями обозначают зависимости кода, пунктир —
ссылки ORM. Общий шаблон и справочник организаций не копируются. Activity
не импортирует предметный Python-код спецодежды; навигация связывает разделы
через имена URL и штатные права Django.

| Модуль | Ответственность |
| --- | --- |
| personnel/models.py | Идентичность сотрудника и последняя принятая выгрузка. |
| personnel/imports.py | Проверка и атомарный приём полного пакета 1С. |
| workwear/models.py | Каталог СИЗ, заявка и строка заявки. |
| workwear/forms.py | Входные формы подбора, регистрации, удаления и фильтров. |
| workwear/services.py | Подбор, расчёт повторов и пакетная запись под блокировкой заявки. |
| workwear/views.py | HTTP, права, реестр, карточка и история сотрудника. |
| workwear/admin.py | Штатный Admin; исправление даты и отдельных зарегистрированных строк. |

## Числа и их смысл

| Связь | Количество |
| --- | ---: |
| Предметные модели activity / personnel / workwear | 11 / 2 / 3 |
| Явные ForeignKey | 26 |
| Объявленные ManyToManyField | 6 |
| Предметные URL (activity и workwear) | 41 |
| Шаблоны | 37 |

Статический граф импортов не содержит циклов. Это не измерение количества
вызовов во время запроса. Количество связей учитывает явные поля моделей,
а не автоматически созданные связи Django auth.

## Где менять поведение

Например, для нового допустимого поля карточки сначала проверьте WorkForm.Meta
и поля, удаляемые в `__init__`. Если поле хранится, потребуется модель и штатная
миграция. `work_edit` сравнивает значения реально доступных полей формы и
записывает только разницу; подпись поля истории задаётся в `change_lines`.

Добавлять право на поле путём скрытия HTML недостаточно. Допустимость значения
должна проверяться формой, а допустимость действия — представлением.
Для изменения правил назначения начинайте с access.py и work_assign, а не с
добавления новой сущности роли.
