# Интерфейс

## Структура

Верхняя навигация: Работы, Документы, Спецодежда, Контроль (по правам) и меню сотрудника; постоянной
боковой панели нет. В карточке работы: состояние, ответственный, сроки,
действия, ожидаемые ответы, оригиналы и хронология.

### Шаблоны

```mermaid
flowchart TD
    B["base.html<br/>nav, messages, modal/offcanvas"]
    WL["work_list.html"] -->|"extends"| B
    DL["document_list.html"] -->|"extends"| B
    WD["work_detail.html"] -->|"extends"| B
    DD["document_detail.html"] -->|"extends"| B
    C["control.html"] -->|"extends"| B
    SW["workwear/registry.html"] -->|"extends"| B
    SW --> SWR["workwear/registry_results.html"]
    SD["workwear/detail.html"] -->|"extends"| B
    SH["workwear/history.html"] -->|"extends"| B
    SP["workwear/preview.html"] -->|"extends"| B
    SD --> SC["workwear/card.html"]
    FORM["form.html"] -->|"extends"| B
    AF["action_fragment.html"] --> FB["form_body.html"]
    FORM --> FB
    WL --> WR["work_results.html"]
    DL --> DR["document_results.html"]
    WD --> WC["work_card.html"]
    WC --> REQ["request_row.html"]
    WC --> AA["action_attrs.html"]
    REQ --> AA
    FB --> CT["action_context.html"]
    FB --> F["fields.html"]
    FB --> N["name_preview.html"]
    F --> PC["picker_choices.html"]
    F --> CO["context_original.html"]
    F --> PP["period_presets.html"]
    PC --> CH["activity/checkboxes.html"]
    WC --> PAG["pagination.html"]
    WR --> PAG
    DR --> PAG
    C --> PAG
    DD --> PAG
    SWR --> PAG
    SC --> PAG
    SH --> PAG
```

На схеме показаны основные связи шаблонов. Формы создания работы,
оригинала и черновика заявки используют components/form.html.
Иконки, ссылки на просмотр, статусы и сообщения включаются там, где нужны.
Шаблон login — registration/login.html через Django LoginView.

## Контейнеры HTMX

| Цель (HX-Target) | Вход | Что возвращается |
| --- | --- | --- |
| work-results | work_list | work_results.html |
| document-results | document_list | document_results.html |
| workwear-results | registry | workwear/registry_results.html |
| work-card | work_detail | work_card.html |
| workwear-card | workwear detail / remove | workwear/card.html |
| action-panel-content / action-modal-content | GET/POST формы действия | action_fragment.html или action_conflict.html; при подтверждении — маркер |
| name-preview | GET `_preview=1` | name_preview.html (из проверенных полей формы) |
| ID поля + _choices | GET `_picker=имя_поля` | picker_choices.html только для ожидаемого поля |

При HX-History-Restore-Request используется полная страница. Варианты ответа
разделены заголовком Vary. Все три реестра принимают обычный GET; HTMX
обновляет результаты и адрес браузера без полной перезагрузки страницы.
Ошибочные фильтры показывают ошибки формы и пустой результат. Сервер не
выбирает произвольный шаблон по значению из браузера.

## Что происходит после сохранения

```mermaid
flowchart TD
    A["Форма в offcanvas / modal"] --> B["POST multipart<br/>CSRF, hx-sync=this:drop"]
    B --> C{"Ответ Django"}
    C -->|"Ошибки формы 200"| D["Показать ошибки<br/>сохранения нет"]
    C -->|"409"| E["Показать конфликт"]
    C -->|"4xx / 5xx / обрыв"| F["Сохранить DOM<br/>показать ошибку"]
    C -->|"data-action-saved"| G["Закрыть панель"]
    C -->|"HX-Redirect"| H["Перейти по адресу"]
    G --> I["veqta-card-saved<br/>GET current card"]
    I --> J{"GET успешен?"}
    J -->|"Да"| K["Обновить карточку и фокус"]
    J -->|"Нет"| L["Уведомление<br/>обновить GET, не повторять POST"]
```

Код: [ui.js](../static/veqta/ui.js), обработчики
`htmx:before:request`, `htmx:after:swap`, `htmx:error`,
`htmx:response:error`, `hidden.bs.modal` / `hidden.bs.offcanvas`.
При неуспешном GET после подтверждённого POST показывается отдельная ошибка
обновления. Никакой автоматической повторной регистрации.

## Поля и выбор

- Короткий одиночный выбор и фиксированные перечисления — стандартный select Bootstrap.
  Поисковый одиночный выбор (от 9 опций) и множественные справочники — Tom Select
  2.7.0 поверх исходных Select / SelectMultiple Django. Поиск выполняется локально.
  Плагины dropdown_input (поиск внутри меню), checkbox_options, remove_button и
  clear_button (множественный выбор) убирают необходимость в собственном меню,
  фильтрации и синхронизации. Новые значения через поле создавать нельзя.
  Разрешённые ID определяет queryset Django; неактивные ранее выбранные значения
  сохраняются согласно форме. Без JS видны стандартные select.
- Инициализация на первой странице и после HTMX swap идемпотентна. Старые
  экземпляры уничтожает общий обработчик перед заменой фрагмента и при закрытии панели,
  включая удалённый подбор сотрудников.
  Очищать улучшенное поле следует через его API; исходный select участвует
  в обычной отправке формы и в событиях автоименования.
- В спецодежде Tom Select использует штатный load для удалённого поиска
  сотрудников: от двух символов, до 40 результатов, только текущая выгрузка
  и организация заявки. Django повторно проверяет полномочия и все ID при записи.
  Tom Select не обслуживает реестры и архивные запросы.
- Архив — серверный queryset, только 25 вариантов страницы плюс ранее выбранные
  разрешённые оригиналы. Поиск field_q и страница field_page; выбранные ID
  остаются в форме. Проверка Django идёт по полному допустимому queryset,
  не по 25 видимым ID. Без JS кнопка _document_picker отправляет форму,
  но form_submitted распознаёт её как навигацию и не записывает факт.
- Вложенная форма оригинала использует префикс new_basis, new_documents или
  new_result_documents. Скрытие Collapse не уничтожает черновик; «очистить»
  сбрасывает поля явно. Обычная повторная отправка файла после ошибки требует
  повторного выбора файла браузером.
- Кнопки периода используют календарную дату сервера; предпросмотр имени —
  GET, фактическое название вычисляет naming.py.

## Где менять внешний вид

`desktop.css` — тема, размеры, плотность и адаптация. Dropdown, Modal,
Offcanvas, Collapse, сетка, таблицы и формы — Bootstrap 5.3.9. Локальный
Bootstrap JS отвечает за открытие/закрытие и фокус компонентов, UI JS — за
привязку данных формы и ответы HTMX 4.0.2. Поиск и выбор справочников — локальная тема Tom Select Bootstrap 5.
Иконки — локальный спрайт Lucide 0.456.0: [исходные SVG](https://github.com/lucide-icons/lucide/tree/0.456.0/icons).
Не редактируйте minified vendor-файлы вместо изменения темы.

Целевые размеры: 1024×768, 1366×768, 1440×900, 1920×1080.
Проверки 8 экранов на каждом разрешении, поиск, фокус, POST, обработка ошибок,
no-JS и просмотр оригинала находятся в [tests/browser_ci.cjs](../tests/browser_ci.cjs).
Скриншоты — в артефакте CI выбранной ревизии.

### Управленческие графики

В разделе «Контроль» используются два графика Chart.js. Данные выдаёт представление
`control` в той же области фильтрации, что и сводные счётчики. Просроченная работа
входит в число открытых; работы без срока не просрочены. Динамика за 14 календарных
дней строится по `Work.created_at` и `WorkEntry.recorded_at` для событий завершения
(не по пользовательской дате события). Повторное завершение учитывается как
новый факт. Фильтры относятся к текущим реквизитам работы, не к их прошлым значениям.
Это не оценка производительности сотрудников.

Три групповые агрегации ORM, серверный `json_script`, локальный Chart.js и
таблицы с исходными числами. Без JavaScript таблицы раскрыты. Библиотека не
загружается на других страницах; форма фильтра сохраняет обычный GET.

Спецодежда использует общий base.html, форму создания, иконки и пагинацию. Реестр и карточка
работают с серверными страницами, массовый подбор не создаёт матрицу.
Административная коррекция использует собственные штатные шаблоны Django Admin:
реестр строк (100 на страницу), поиск, одиночная форма и подтверждение удаления.
