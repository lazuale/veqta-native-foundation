# Модель данных

Источник схемы — модели и миграции [activity](../activity/models.py), [catalogs](../catalogs/models.py),
[documents](../documents/models.py),
[workwear](../workwear/models.py).
Названия таблиц следуют стандартному соглашению Django.

## Предметные связи

```mermaid
erDiagram
    User ||--o{ Work : creator
    User o|--o{ Work : assignee
    Direction ||--o{ Work : direction
    OperationKind ||--o{ Work : operation_kind
    Organization }o--o{ Work : organizations
    Department }o--o{ Work : departments
    Work ||--o{ Request : work
    User ||--o{ Request : created_by
    Work ||--o{ WorkEntry : work
    User ||--o{ WorkEntry : actor
    Request o|--o{ WorkEntry : request
    WorkEntry o|--o{ WorkEntry : corrects
    Work ||--o{ WorkDocument : work
    Document ||--o{ WorkDocument : document
    WorkEntry }o--o{ Document : documents
    User ||--o{ Document : registrar
    Direction ||--o{ Document : direction
    DocumentKind ||--o{ Document : document_kind
    Organization }o--o{ Document : organizations
    Department }o--o{ Document : departments
    Document o|--o{ Document : supersedes
    Document ||--o{ DocumentEntry : document
    User ||--o{ DocumentEntry : actor
    Department o|--o{ Department : parent
    Department o|--o{ Employee : department
    Department o|--o{ Equipment : department
    Organization o|--o{ Equipment : organization
    Organization ||--o{ Employee : organization
    CatalogImport ||--o{ Employee : last_seen_import
    Organization ||--o{ WorkwearRequest : organization
    User ||--o{ WorkwearRequest : created_by
    User o|--o{ WorkwearRequest : registered_by
    WorkwearRequest ||--o{ WorkwearLine : lines
    Employee ||--o{ WorkwearLine : employee
    WorkwearItem ||--o{ WorkwearLine : item
```

`User` — `accounts.User`, наследник AbstractUser без дополнительных полей.
Для каждой стрелки FK обязательность видна по обозначению рядом с родителем:
`||` — ровно один, `o|` — ноль или один. `Work.documents` использует
явную промежуточную модель WorkDocument; отдельной авто-таблицы для неё нет.

## Таблицы

| Модель | Физическая таблица | Назначение |
| --- | --- | --- |
| Direction | catalogs_direction | Направление работ и архива |
| OperationKind | catalogs_operationkind | Вид операции |
| DocumentKind | catalogs_documentkind | Вид документа |
| Organization | catalogs_organization | Организация |
| Work | activity_work | Текущее состояние и реквизиты работы |
| Request | activity_request | Запрос внешнему адресату и состояние ответа |
| Document | documents_document | Регистрация закрытого файла и его реквизиты |
| WorkDocument | activity_workdocument | Текущая связь оригинала и работы с назначением |
| WorkEntry | activity_workentry | Факт действия, ссылки на оригиналы, уточнения |
| DocumentEntry | documents_documententry | Регистрация или исправление реквизитов оригинала |
| CatalogImport | catalogs_catalogimport | Принятый комплект 1С |
| Position | catalogs_position | Должность |
| Department | catalogs_department | Подразделение и иерархия |
| Equipment | catalogs_equipment | Техника и оборудование |
| Employee | catalogs_employee | Идентичность и текущие кадровые сведения |
| WorkwearItem | catalogs_workwearitem | Каталог СИЗ и контрольный интервал |
| WorkwearRequest | workwear_workwearrequest | Черновик или зарегистрированный факт заявки |
| WorkwearLine | workwear_workwearline | Позиция СИЗ для сотрудника |

Пять автоматически созданных таблиц M2M:

| Таблица | Левый / правый объект |
| --- | --- |
| activity_work_organizations | Work / Organization |
| activity_work_departments | Work / Department |
| documents_document_organizations | Document / Organization |
| documents_document_departments | Document / Department |
| activity_workentry_documents | WorkEntry / Document |

23 таблицы предметной области и 10 системных, включая accounts_user,
auth, admin, sessions и migrations. Всего в чистом CI — 33 таблицы public.
Каждая авто-связь уникальна по паре FK, у WorkDocument уникальна тройка
(work_id, document_id, purpose).

## Поля, важные для сопровождения

| Модель | Поля |
| --- | --- |
| Work | creator, created_at; assignee (может отсутствовать); direction, operation_kind; organizations, departments; description; period_start/end; status, priority, due_date, next_check_at |
| Request | work, created_by, created_at; recipient, subject; sent_on/at; due_date (обязателен), status, next_check_at |
| Document | direction, document_kind, organizations, departments, period_start/end, context_note, number, document_date; registrar, registered_at, original_name, file, size_bytes, sha256; supersedes (предыдущая редакция, может отсутствовать) |
| WorkDocument | work, document, purpose (basis, material, result) |
| WorkEntry | work, actor, kind, recorded_at; occurred_on/at, text, changes; request и corrects (необязательны), documents |
| DocumentEntry | document, actor, recorded_at, kind, text, changes |

Direction, OperationKind, DocumentKind: code (unique), name, is_active.
Organization: name, is_active. Уникальность названия не задана.
Organization.external_id — необязательный уникальный идентификатор 1С.
Admin разрешает менять name / is_active; технический code создаётся автоматически
и не вводится вручную. Существующие коды не изменяются.
Уже выбранное неактивное значение доступно при редактировании существующего объекта
(`catalog_choices`), но не как новое значение справочника.

## Что обеспечивает БД, а что код

| Условие | Место |
| --- | --- |
| Период пуст целиком либо обе даты заданы и start ≤ end | CHECK work_period_pair / document_period_pair |
| Одно из двух полей фактического времени обязательно пустое | CHECK request_occurrence_choice / work_entry_occurrence_choice |
| Допустимые status, priority, kind, purpose | Именованные CHECK соответствующих моделей |
| Закрытая работа или закрытый запрос без next_check_at | CHECK work_closed_no_attention / request_closed_no_attention |
| Оригинал не ссылается сам на себя как на предыдущую редакцию | CHECK document_not_own_predecessor |
| Уникальность пути файла | FileField(unique=True) |
| Одна связь с одним назначением | UNIQUE work_document_purpose_unique |
| Действующий ответственный, право изменения | Django Form + access.py |
| Фактическое время не из будущего | forms.future_occurrence |
| Запрос и факт принадлежат одной работе | Поиск через родительский queryset в представлениях |
| Завершение работы без ожидающих запросов | work_complete, блокировка Work |
| Содержимое файла соответствует размеру и SHA-256 при регистрации | originals.prepare_original |
| Непустая выгрузка, табельный номер и ФИО | CHECK personnel_import_nonempty / personnel_employee_required |
| Один табельный номер в организации | UNIQUE personnel_org_number_unique |
| Активная техника имеет организацию и подразделение | CHECK equipment_active_assignment |
| Положительный интервал СИЗ | CHECK workwear_interval_positive |
| Дата, время и автор регистрации заявки заполнены совместно либо все отсутствуют | CHECK workwear_registration_complete |
| Уникальная строка заявки | UNIQUE workwear_unique_line |
| Организация сотрудника совпадает с заявкой; регистрация не пуста | services.py и ModelForm/Admin; блокировка WorkwearRequest для изменения состава |

Объявленные предметные FK используют PROTECT, WorkwearLine.request — CASCADE
для удаления черновика средствами ORM. Таблицы имеют физические FK. БД не гарантирует полный бизнес-протокол:
например, она не проверяет совпадение WorkEntry.work с WorkEntry.request.work.
Прямые записи в SQL обходят эту предметную проверку.

У моделей нет дополнительных пользовательских `Meta.indexes`: используются
индексы PK, уникальности и штатные индексы FK. Новые индексы следует
обосновывать измерениями.

## Зачем нужны два вида связи с документом

```mermaid
flowchart LR
    W["Work № 42"] -->|"текущая связь"| WB["WorkDocument<br/>basis"]
    W -->|"текущая связь"| WM["WorkDocument<br/>material"]
    WB --> D["Document № 17"]
    WM --> D
    W --> E1["WorkEntry № 80<br/>attached"]
    W --> E2["WorkEntry № 81<br/>note"]
    E1 -->|"доказательство"| D
    E2 -->|"доказательство"| D
    D --> DE["DocumentEntry<br/>registered"]
    D --> F["originals/UUID"]
```

Здесь один оригинал показывается в карточке один раз, с двумя назначениями.
Исправление ошибочной связи удаляет WorkDocument, но сохраняет оригинал и прежний
факт. При записи действия по закрытой работе оригинал может появиться только в
WorkEntry.documents, без новой текущей связи. Обратная ссылка из документа
ищет работы по обоим путям.

`WorkEntry.corrects` — ссылка на факт, который уточняют; не замена строки.
`changes` содержит только изменившиеся поля: например,
`{"assignee": {"before": 12, "after": 19}}`. Для FK и M2M хранятся ID
(для M2M — отсортированный список). Моменты хранятся в UTC. Названия
справочников разрешаются при чтении, а не записываются снимком.
Это предметная история, не криптографический журнал и не PostgreSQL ACL.

## Имена и оригиналы

```mermaid
flowchart LR
    K["operation_kind / document_kind"] --> N["naming.py"]
    C["Организации, участки, период"] --> N
    I["Номер, дата, исходное имя файла"] --> N
    N --> V["display_name"]
    N --> P["Предпросмотр имени"]
    U["uuid4"] --> F["file = originals/UUID"]
    B["байты"] --> H["size_bytes и sha256"]
```

Пример работы: «Исправление Путевые листы — АЛМАЗ — Аббакумово — 12.2026».
Порядок частей задаёт naming.py; для нескольких организаций или подразделений
берётся первое по алфавиту имя и количество остальных. Целый месяц отображается
как MM.YYYY. Имя не хранится отдельным полем и меняется вслед за справочником.

У Document.original_name хранится исходное имя загруженного файла.
Ключ FileField не зависит от названия. SHA-256 не уникален: одинаковые байты
могут быть зарегистрированы повторно. Новая редакция — ещё одна строка
Document с supersedes; прежняя строка и её связи не перезаписываются.


## Пользовательские номера VEQTA (A09)

У работы, архивной регистрации документа и заявки СИЗ номер равен существующему
положительному PK (BigAutoField). Нумерация независима по типам объектов, сквозная
по организациям и годам; номера назначаются базой при создании. Пропуски номеров
после отката или удаления черновика допустимы; повторно их не назначаем.
Исправление реквизитов, смена ответственного и статуса не меняют номер. Новая
редакция оригинала — отдельная запись с собственным номером и связью supersedes.
Document.number — номер на самом документе, не номер VEQTA и не уникальный ключ.
Нет дополнительных колонок, миграций, счётчиков и новых предметных разрешений.

В реестрах и архивном подборе `№ 125` или `Работа № 125` / `Документ № 125` /
`Заявка № 125` в соответствующем разделе означает точный поиск PK. Голые цифры
добавляют совпадение PK к обычному текстовому поиску. В работах явный номер
документа находит связанные работы только при имеющемся праве чтения архива.
Остальные фильтры и ограничения области продолжают действовать. Номер на самом
документе отдельно доступен в фильтре документов. В Django Admin не открываются
новые модели работ и документов: их жизненный цикл регулирует рабочий интерфейс.
