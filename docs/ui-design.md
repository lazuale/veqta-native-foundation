# Интерфейс

## Структура

Верхняя навигация: Работы, Документы, Контроль и меню сотрудника; постоянной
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
    F --> CH["checkboxes.html"]
    F --> PP["period_presets.html"]
    PC --> CH
    WC --> PAG["pagination.html"]
    WR --> PAG
    DR --> PAG
    C --> PAG
    DD --> PAG
```

На схеме показаны основные связи шаблонов; вспомогательные icon, preview_link,
work_status и messages используются также другими шаблонами.
Шаблон login — registration/login.html через Django LoginView.

## Контейнеры HTMX

| Цель (HX-Target) | Вход | Что возвращается |
| --- | --- | --- |
| work-results | work_list | work_results.html |
| document-results | document_list | document_results.html |
| work-card | work_detail | work_card.html |
| action-panel-content / action-modal-content | GET/POST формы действия | action_fragment.html или action_conflict.html; при подтверждении — маркер |
| name-preview | GET `_preview=1` | name_preview.html (из проверенных полей формы) |
| ID поля + _choices | GET `_picker=имя_поля` | picker_choices.html только для ожидаемого поля |

При HX-History-Restore-Request используется полная страница. Варианты ответа
разделены заголовком Vary. Сервер не выбирает произвольный шаблон по значению
из браузера.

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
    G --> I["veqta-work-saved<br/>GET work-card"]
    I --> J{"GET успешен?"}
    J -->|"Да"| K["Обновить карточку и фокус"]
    J -->|"Нет"| L["Уведомление<br/>обновить GET, не повторять POST"]
```

Код: [ui.js](../activity/static/activity/ui.js), обработчики
`htmx:before:request`, `htmx:after:swap`, `htmx:error`,
`htmx:response:error`, `hidden.bs.modal` / `hidden.bs.offcanvas`.
При неуспешном GET после подтверждённого POST показывается отдельная ошибка
обновления. Никакой автоматической повторной регистрации.

## Поля и выбор

- Короткий одиночный выбор — select. Длинный справочник (от 9 опций)
  улучшает enhanceSelect: Bootstrap Dropdown, поиск; исходный select не исчезает
  из формы и остаётся источником значения.
- Множественный выбор — CheckboxSelectMultiple, Bootstrap Dropdown и строка
  выбранных значений.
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
привязку данных формы и ответы HTMX 4.0.2.
Иконки — локальный спрайт Lucide 0.456.0: [исходные SVG](https://github.com/lucide-icons/lucide/tree/0.456.0/icons).
Не редактируйте minified vendor-файлы вместо изменения темы.

Целевые размеры: 1024×768, 1366×768, 1440×900, 1920×1080.
Проверки 8 экранов на каждом разрешении, поиск, фокус, POST, обработка ошибок,
no-JS и просмотр оригинала находятся в [tests/browser_ci.cjs](../tests/browser_ci.cjs).
Скриншоты — в артефакте CI выбранной ревизии.
