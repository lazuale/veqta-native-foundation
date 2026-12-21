# HTTP и полномочия

Корневые маршруты: [config/urls.py](../config/urls.py). Работы и контроль —
[activity/urls.py](../activity/urls.py), архив —
[config/document_urls.py](../config/document_urls.py), спецодежда —
[workwear/urls.py](../workwear/urls.py). Пространства имён для reverse —
`activity:`, `documents:`, `workwear:`. Главная страница `home` не имеет префикса.
В таблице pk — ID объекта соответствующего раздела; ID вложенного запроса,
факта или связи проверяется вместе с родителем.

## Права

```mermaid
flowchart TD
    U["Django User"] --> P["has_perm"]
    G["Django Group"] --> P
    P --> V["view_work или change_work"]
    P --> C["change_work"]
    P --> M["manage_work"]
    O["Work.assignee = User"] --> A["Ответственный или manage_work"]
    M --> A
    C --> AND["И"]
    A --> AND
    AND --> MAN["can_manage"]
    P --> D["view_document или change_document"]
    P --> E["change_document"]
    P --> R["correct_archive"]
    REG["Document.registrar = User"] --> K["Регистратор или correct_archive"]
    R --> K
    E --> AND2["И"]
    K --> AND2
    AND2 --> COR["can_correct_document"]
```

Полномочия Work имеют префикс `activity.`, Document — `documents.`,
общих справочников — `catalogs.`, кадров и позиций СИЗ — `catalogs.`, заявок СИЗ — `workwear.`.
Предметные `access.py` не вводят собственной роли или таблицы ACL: обычный ModelBackend учитывает
прямые права, группы и superuser. Флаг is_staff сам по себе даёт только вход
в Admin, не предметные полномочия.

| Пользователь с указанными правами | Читать работы | Фиксировать действия | Управлять чужой работой | Управлять своей |
| --- | --- | --- | --- | --- |
| view_work | Да | Нет | Нет | Нет |
| change_work | Да | Да | Нет | Да |
| manage_work без change_work | Нет* | Нет | Нет | Нет |
| change_work + manage_work | Да | Да | Да | Да |

\* Если дополнительно есть view_work, чтение доступно. Таблица изолирует
указанные права; другие полномочия могут независимо давать доступ к созданию
новых записей. Аналогичные правила архива: view_document или change_document
открывают чтение; change_document и (регистратор или correct_archive) дают
коррекцию. read_control в одиночку не даёт доступ к сводке, нужны права чтения Work.

Чтение работ и архива — в пределах всего департамента, без фильтра по владельцу.
«Мои» — GET-фильтр, а не ACL. При создании работы без manage_work допускается
назначить только себя (если входит в eligible_assignees) или никого.
Для уже выполненной работы всегда фиксируется автор. Пользователи и группы
изменяются через Admin суперпользователем; справочники — через их штатные
model permissions.

## Маршруты

GET — чтение или форма, POST — отправка с CSRF. В последнем столбце указана
суть записи либо запроса; для POST также действуют проверки состояния и формы.

| URL | Имя | Представление | Метод | Доступ и условие | Результат |
| --- | --- | --- | --- | --- | --- |
| `/` | `home` | [`views.home`](../config/views.py) | GET | Вход | Первый доступный раздел, форма добавления или пустой экран |
| `/works/` | `activity:work_list` | [`views.work_list`](../activity/views.py) | GET | Чтение работ | Реестр, фильтры, поиск, пагинация |
| `/works/new/` | `activity:work_create` | [`work_views.work_create`](../activity/work_views.py) | GET/POST | add_work | Открытая работа и факт регистрации; опциональное основание |
| `/works/done/` | `activity:work_done` | [`work_views.work_create`](../activity/work_views.py) | GET/POST | add_work | Уже выполненная работа и результат |
| `/works/<int:pk>/` | `activity:work_detail` | [`views.work_detail`](../activity/views.py) | GET | Чтение работ | Карточка, права действий, история; документы только с правом чтения |
| `/works/<int:pk>/edit/` | `activity:work_edit` | [`work_views.work_edit`](../activity/work_views.py) | GET/POST | Управление работой | Изменение реквизитов; для закрытой работы причина, без изменения состояния |
| `/works/<int:pk>/claim/` | `activity:work_claim` | [`work_views.work_claim`](../activity/work_views.py) | POST | change_work | Взять открытую неназначенную работу, актуальный anchor |
| `/works/<int:pk>/assign/` | `activity:work_assign` | [`work_views.work_assign`](../activity/work_views.py) | GET/POST | Управление работой | Назначить допустимого сотрудника; снять назначение может руководитель |
| `/works/<int:pk>/note/` | `activity:work_note` | [`work_views.work_note`](../activity/work_views.py) | GET/POST | change_work | Фактическое действие с обязательным текстом, опциональные материалы |
| `/works/<int:pk>/complete/` | `activity:work_complete` | [`work_views.work_complete`](../activity/work_views.py) | GET/POST | Управление работой | Результат, отсутствие ожидающих запросов, актуальный anchor |
| `/works/<int:pk>/cancel/` | `activity:work_cancel` | [`work_views.work_cancel`](../activity/work_views.py) | GET/POST | Управление работой | Отмена открытой работы и ожидающих запросов, причина и anchor |
| `/works/<int:pk>/reopen/` | `activity:work_reopen` | [`work_views.work_reopen`](../activity/work_views.py) | GET/POST | Управление работой | Возобновление закрытой работы, причина и anchor |
| `/works/<int:pk>/attention/` | `activity:work_attention` | [`work_views.work_attention`](../activity/work_views.py) | GET/POST | Управление работой | Изменить контроль открытой работы |
| `/works/<int:pk>/requests/new/` | `activity:request_create` | [`request_views.request_create`](../activity/request_views.py) | GET/POST | change_work | Факт отправки в открытой работе; плановый контроль — управляющий |
| `/works/<int:pk>/requests/<int:request_pk>/answer/` | `activity:request_answer` | [`request_views.request_answer`](../activity/request_views.py) | GET/POST | change_work | Частичный, достаточный либо поздний ответ; anchor |
| `/works/<int:pk>/requests/<int:request_pk>/contact/` | `activity:request_contact` | [`request_views.request_contact`](../activity/request_views.py) | GET/POST | change_work | Обращение (текст и/или оригинал), без изменения состояния запроса |
| `/works/<int:pk>/requests/<int:request_pk>/control/` | `activity:request_control` | [`request_views.request_control`](../activity/request_views.py) | GET/POST | Управление работой | Срок и контроль ожидающего запроса открытой работы |
| `/works/<int:pk>/requests/<int:request_pk>/cancel/` | `activity:request_cancel` | [`request_views.request_cancel`](../activity/request_views.py) | GET/POST | Управление работой | Отмена ожидающего запроса открытой работы, причина и anchor |
| `/works/<int:pk>/requests/<int:request_pk>/correct/` | `activity:request_correct` | [`request_views.request_correct`](../activity/request_views.py) | GET/POST | Управление работой | Возврат исполненного запроса к ожиданию с новым фактом и anchor |
| `/works/<int:pk>/history/<int:entry_pk>/correct/` | `activity:history_correct` | [`work_views.history_correct`](../activity/work_views.py) | GET/POST | Управление работой | Уточнить факт без изменения текущего состояния |
| `/works/<int:pk>/attach/<str:purpose>/existing/` | `activity:attachment_create` | [`document_views.attachment_create`](../activity/document_views.py) | GET/POST | change_work и чтение архива | Выбрать существующий оригинал, основание/материал |
| `/works/<int:work_pk>/attach/<str:purpose>/new/` | `activity:attachment_upload` | [`document_views.attachment_upload`](../activity/document_views.py) | GET/POST | change_work, чтение архива и add_document | Зарегистрировать оригинал, затем привязать |
| `/works/<int:pk>/attachment/<int:link_pk>/correct/` | `activity:attachment_correct` | [`document_views.attachment_correct`](../activity/document_views.py) | GET/POST | Управление работой и чтение архива | Исправить текущую связь с сохранением факта |
| `/documents/` | `documents:document_list` | [`views.document_list`](../documents/views.py) | GET | Чтение архива | Реестр оригиналов |
| `/documents/new/` | `documents:document_create` | [`views.document_create`](../documents/views.py) | GET/POST | add_document | Самостоятельная регистрация оригинала |
| `/documents/<int:pk>/` | `documents:document_detail` | [`views.document_detail`](../activity/views.py) | GET | Чтение архива | Реквизиты, редакции, история; работы видны при праве чтения работ |
| `/documents/<int:pk>/preview/` | `documents:document_preview` | [`views.document_download`](../documents/views.py) | GET | Чтение архива | Закрытый inline PDF или поддерживаемое изображение с проверкой сигнатуры |
| `/documents/<int:pk>/download/` | `documents:document_download` | [`views.document_download`](../documents/views.py) | GET | Чтение архива | Закрытая выдача байтов оригинала |
| `/documents/<int:pk>/edit/` | `documents:document_edit` | [`views.document_edit`](../documents/views.py) | GET/POST | Коррекция реквизитов архива | Изменение реквизитов без замены оригинала |
| `/documents/<int:previous_pk>/revision/` | `documents:document_revision` | [`views.document_create`](../documents/views.py) | GET/POST | add_document и чтение архива | Новая запись с ссылкой на предыдущую редакцию |
| `/control/` | `activity:control` | [`views.control`](../activity/views.py) | GET | Чтение работ и read_control | Счётчики и детализация без дублирования работ по запросам |

Для просмотра существующего оригинала и привязки дополнительно проверяется
доступ к архиву; контекстная загрузка требует add_document. Скрытые/удалённые из формы
поля нельзя использовать для обхода права. Неизвестный префикс new_ отклоняется 403.
На work_create/work_done прикрепление существующего оригинала допускается при
change_work и чтении архива. Право add_work само по себе позволяет зарегистрировать работу.

### Спецодежда

Все URL ниже имеют пространство имён `workwear`; вход обязателен.

| URL | Имя | Метод | Доступ и результат |
| --- | --- | --- | --- |
| /workwear/ | registry | GET | Чтение заявок; поиск, пагинация; полная страница или HTMX-фрагмент |
| /workwear/new/ | create | GET/POST | Чтение + add_workwearrequest; черновик |
| /workwear/<int:pk>/ | detail | GET | Чтение; карточка |
| /workwear/<int:pk>/employees/ | employee_options | GET | Подбор; до 40 результатов |
| /workwear/<int:pk>/preview/ | preview | GET, POST | Форма подбора и предпросмотр без записи |
| /workwear/<int:pk>/add/ | add | POST | Подбор; добавление недостающих строк |
| /workwear/<int:pk>/remove/ | remove | POST | change_workwearrequest; изменение черновика |
| /workwear/<int:pk>/register/ | register | GET, POST | change_workwearrequest; проверка даты, регистрация непустой заявки |
| /workwear/<int:pk>/delete/ | delete | POST | Чтение + delete_workwearrequest; только черновик |
| /workwear/employees/<int:pk>/history/ | employee_history | GET | Чтение + catalogs.view_employee; зарегистрированные строки |

Чтение — view_workwearrequest или change_workwearrequest; подбор —
change_workwearrequest + catalogs.view_employee + catalogs.view_workwearitem.
Обработчики: [workwear/views.py](../workwear/views.py).
Некорректный фильтр реестра возвращает ошибки и пустой результат, как в работах
и архиве. Создание использует общую форму страницы.
Ошибки предметной формы возвращаются в карточку, успешная запись — редирект
(удаление строк через HTMX возвращает обновлённую карточку).

В Admin зарегистрированная заявка открывается по
`/admin/workwear/workwearrequest/<pk>/change/`. Ссылка «Открыть строки заявки»
ведёт в штатный changelist `/admin/workwear/workwearline/?request__id__exact=<pk>`.
Его стандартные add/change/delete обрабатывают одну строку; права и ограничения
описаны в [спецодежде](workwear.md). Пользовательские маршруты не добавлены.

Служебные маршруты в [config/urls.py](../config/urls.py):
`/login/` (LoginView), `/logout/` (LogoutView), `/admin/` (AdminSite).

## Ответы

| Код | Смысл | Что делать клиенту |
| --- | --- | --- |
| 200 | Страница, фрагмент, файл, форма с ошибками либо маркер подтверждения | Обработать именно возвращённое содержимое |
| 302 | Обычная успешная отправка с редиректом; или нет сессии | Перейти по Location |
| 403 | Запрещённое действие / нарушен CSRF | Не повторять запрос автоматически |
| 404 | Нет объекта, неверный родитель, назначение или недоступный фрагмент | Проверить URL |
| 405 | Неподдерживаемый метод | Проверить контракт маршрута |
| 409 | Состояние/anchor изменились | Открыть актуальную карточку |
| 415 | Inline-просмотр неподдерживаемого типа или неподтверждённой сигнатуры | Скачать оригинал, если есть право |
| 503 | Оригинал не удалось открыть или прочитать при проверке | Проверить Storage и журнал |

Успех контекстного действия — маркер data-action-saved или HX-Redirect, а не
любой HTTP 200: 200 может означать ошибки формы. См. [интерфейс](ui-design.md).
