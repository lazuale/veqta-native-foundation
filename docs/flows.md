# Рабочие сценарии

## Жизненный цикл работы

```mermaid
stateDiagram-v2
    state "Открыта" as open
    state "Завершена" as completed
    state "Отменена" as cancelled
    [*] --> open: work_create
    [*] --> completed: work_done
    open --> completed: work_complete
    open --> cancelled: work_cancel
    completed --> open: work_reopen
    cancelled --> open: work_reopen
    note right of open
        Ответственный может отсутствовать.
        Ожидание ответа — наличие pending Request.
    end note
```

| Действие | Предусловие | Запись |
| --- | --- | --- |
| Создать | add_work | Work(open), CREATED; при выбранном основании также ATTACHED |
| Уже выполнено | add_work, результат текстом или оригиналами | Work(completed), assignee = автор, COMPLETED; при основании также ATTACHED |
| Взять | change_work; open; assignee отсутствует; anchor совпал | assignee = пользователь, ASSIGNED |
| Передать | управление; open; anchor совпал | изменение assignee, ASSIGNED при фактической разнице |
| Завершить | управление; open; anchor совпал; нет pending; результат | completed, контроль очищен, COMPLETED |
| Отменить | управление; open; anchor совпал; причина | cancelled, контроль очищен; все pending → cancelled, факты отмены |
| Возобновить | управление; closed; anchor совпал; причина | open, REOPENED; прежние запросы не возобновляются |

`work_note` и `work_edit` не переводят состояния. Изменение реквизитов
закрытой работы ограничено полями формы и требует причины.

## Запросы

```mermaid
stateDiagram-v2
    state "Ожидает" as pending
    state "Исполнен" as fulfilled
    state "Отменён" as cancelled
    [*] --> pending: request_create
    pending --> pending: частичный ответ
    pending --> fulfilled: достаточный ответ
    pending --> cancelled: request_cancel или work_cancel
    fulfilled --> pending: request_correct
    fulfilled --> fulfilled: поздний ответ
    cancelled --> cancelled: поздний ответ
```

- Request описывает **уже отправленный** запрос; приложение не доставляет почту.
- Частичный ответ не закрывает запрос, но сохраняет факт PARTIAL.
- Достаточный ответ устанавливает fulfilled и очищает next_check_at.
- Поздний ответ по закрытому запросу — LATE с текстом/оригиналами, без смены
  статуса и без новой текущей связи.
- Исправление достаточности допускается для fulfilled только в открытой работе.
  REQUEST_REOPENED ссылается на прежний FULFILLED.
- Обращение (CONTACT) не меняет статус; если запрос закрыт, оригинал остаётся в истории.
- Новый срок ответа или перенос существующего контроля требуют причины.

## Гонка двух сотрудников

Все переходы Work и Request сериализованы блокировкой одной родительской строки
Work, а не двумя независимыми блокировками по разным таблицам.

```mermaid
sequenceDiagram
    participant A as Сотрудник A
    participant B as Сотрудник B
    participant DB as PostgreSQL
    A->>DB: SELECT Work FOR UPDATE
    B->>DB: SELECT той же Work FOR UPDATE
    Note over B,DB: B ожидает
    A->>DB: Проверить anchor и отсутствие pending
    A->>DB: completed + WorkEntry(COMPLETED)
    A->>DB: COMMIT
    DB-->>B: Актуальная Work
    B->>B: Проверить open и anchor
    B-->>B: 409, если переход несовместим
```

`lifecycle_anchor` — ID последнего CREATED / ASSIGNED / COMPLETED /
CANCELLED / REOPENED (0 при пустой истории).
`request_anchor` — ID последнего REQUESTED / FULFILLED /
REQUEST_CANCELLED / REQUEST_REOPENED.
Это не версия каждого поля, не токен идемпотентности и не контроль всех
действий. Например, изменение текста не обновляет lifecycle_anchor.
Обычная корректировка реквизитов использует актуальное прочитанное состояние
под блокировкой; нет запрета последней авторизованной записи.

## Контекстная загрузка в действии

```mermaid
sequenceDiagram
    participant U as Пользователь
    participant V as work_views / request_views
    participant S as Django Storage
    participant DB as PostgreSQL
    U->>V: multipart POST, anchor, текст, файл
    V->>V: Права и основная/вложенная форма
    V->>S: SHA-256, запись, чтение для проверки
    Note over V,S: Подготовка вне блокировки Work
    V->>DB: atomic + SELECT Work FOR UPDATE
    V->>V: Повторная проверка условий перехода
    alt Условия изменились до публикации
        V->>DB: Завершить atomic без публикации
        V->>S: Удалить заведомо подготовленные файлы
        V-->>U: 409 или ошибка формы
    else Допустимо
        V->>DB: Document + DocumentEntry + M2M
        V->>DB: WorkDocument + WorkEntry + новое состояние
        DB-->>V: COMMIT
        V-->>U: Подтверждение или 302
    end
```

Цепочка функций: `configure_inline_uploads` → `form_submitted` →
`prepared_context_originals` → `register_context_originals`.
Для новой работы контекст ещё не сохранён, его берут из очищенных полей WorkForm.
Для существующей — из актуальной строки и её связей после блокировки.

Файловая система не участвует в транзакции PostgreSQL. До попытки публикации
контекстный менеджер удаляет известные подготовленные файлы. С момента
первой попытки публикации список очистки сбрасывается: при неопределённом исходе
нельзя удалять возможный зарегистрированный оригинал. Ошибка подготовки самого
файла также может оставить байты, ещё не добавленные в список очистки.
Это требует эксплуатационной сверки; автоматического повторения нет.

## Отдельная регистрация с привязкой

```mermaid
flowchart TD
    A["attachment_upload"] --> B["store_original<br/>записать и сверить байты"]
    B --> C["Транзакция 1<br/>Document + DocumentEntry"]
    C --> D["COMMIT оригинала"]
    D --> E["Транзакция 2<br/>проверка Work и привязка"]
    E --> F{"Связь подтверждена?"}
    F -->|"Да"| G["Карточка работы"]
    F -->|"Нет"| H["Карточка документа<br/>предупреждение"]
```

Самостоятельная регистрация document_create завершается после COMMIT оригинала.

Привязка attachment_upload отличается от загрузки внутри work_note / work_complete / request_answer:
здесь архивная регистрация уже самостоятельный результат. Неудача связи не
отменяет её и не требует повторно загружать файл.

## Поиск и контроль

```mermaid
flowchart LR
    W["Work queryset"] --> B["Общие фильтры<br/>направление, организация, ответственный"]
    B --> O["open"]
    B --> C["completed"]
    O --> P["Работы: сроки, внимание, назначение"]
    O --> R["Request(status=pending, work in open)"]
    R --> Q["Запросы: сроки и внимание"]
    P --> L["Ссылка на work_list<br/>scope=all + те же фильтры"]
    Q --> D["Строки запросов<br/>в control"]
```

`activity/queries.py:work_search` строит независимые подзапросы ID (IN): совпадение работы, текста истории,
при наличии прав архива — метаданных оригиналов по текущим связям и истории.
Ожидание ответа в work_filters вычисляется отдельно через Exists.
Это не полнотекстовый поиск по байтам файла.

Работы и запросы считаются раздельно. Одна работа с тремя ожидающими
запросами даёт одну открытую работу, один признак waiting и три ожидающих
запроса. Счётчики пересекаются: просроченная неназначенная работа может
входить в обе категории.

## Несколько практических проверок

| Хотим изменить | Что нельзя потерять | Регрессия |
| --- | --- | --- |
| Передача между сменами | Ответственный меняется один раз, старый anchor не годится | [test_workflows.py](../tests/test_workflows.py), test_stale_reassignment_after_return_to_same_owner |
| Завершение с запросами | Не должно остаться pending при закрытии | [test_concurrency.py](../tests/test_concurrency.py), test_complete_and_request_creation_cannot_leave_pending_on_closed |
| Оригинал в позднем ответе | Историческая ссылка без новой текущей | [test_context_originals.py](../tests/test_context_originals.py), test_contact_partial_fulfilled_and_late |
| Защита при ошибке БД | Нет ложного подтверждения, неопределённый файл не удаляется | [test_context_originals.py](../tests/test_context_originals.py), test_database_failure_after_file_write_rolls_back_registration |
| Управленческие фильтры | Ссылка счётчика сохраняет пересечение фильтров | [test_department_contracts.py](../tests/test_department_contracts.py), test_control_count_links_preserve_filter_intersection |


## Кадры и заявки на СИЗ

```mermaid
flowchart TD
    CSV["4 CSV из 1С"] --> V["Проверка ключей и целостности"]
    V -->|"отчёт без записи"| DR["Сверка с источником"]
    DR -->|"--apply"| TX["Повторная проверка + транзакция"]
    TX --> E["5 справочников + CatalogImport"]
    E --> SEL["Подбор актуальных сотрудников организации"]
    D["Черновик"] --> SEL
    SEL --> P["Предпросмотр"]
    P -->|"POST, блокировка заявки"| L["Строки: уникальные сотрудник × СИЗ"]
    L -->|"POST, непустой состав"| R["Зарегистрированный факт"]
    R --> H["История запросов и контроль повторов"]
    R --> A["Django Admin: дата или одна строка"]
    A -->|"блокировка заявки, проверка состава"| R
```

Обычная карточка зарегистрированной заявки не редактируется; исключение —
штатное административное исправление с разрешениями и LogEntry. Изменения даты
и отдельных строк берут одну и ту же блокировку WorkwearRequest перед проверкой
и записью. Повторное чтение состава после блокировки защищает последнюю строку
от конкурентного удаления. В архиве учитывается факт заявки, не выдача СИЗ.
