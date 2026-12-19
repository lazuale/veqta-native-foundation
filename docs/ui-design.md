# VEQTA UI — Design R3 / UI-02

The approved visual direction is a quiet, light, modern desktop workspace. Only
three core sections: Works, Documents, Control. Administration remains Django
Admin and is accessible from the account menu with the existing permission.
No fixed side navigation. The design reference is the one-sheet work detail:
title/status, owner/deadline/priority, primary action, requests, originals,
and chronological history. All pages share one Bootstrap theme.

## Native boundaries

- Django owns form fields, validation, titles, permissions, pagination, URL
  construction, POST/CSRF, state and history. No new tables, routes, or permissions.
- Local, existing Bootstrap 5.3.9 owns navbar/nav-pills, cards, grid, buttons,
  form controls, tables, badges and dropdown styles. Native HTML details/summary
  is used for contextual menus without adding Bootstrap JS or custom handlers.
- Local, existing HTMX 4.0.2 owns GET registry fragments, pagination, and URL
  history. Scope and focus use built-in Django querystring links, preserving
  applied filters. Ordinary href links and forms still work without JS.
- Lucide 0.456.0: only used icons, original geometry from
  https://github.com/lucide-icons/lucide/tree/0.456.0/icons and original license
  from the same tag. One same-origin SVG sprite; no icon JS, CDN or new package.
- One desktop.css theme; no separate component library or client store.

## Acceptance

Check 1024×768, 1366×768, 1440×900, 1920×1080. No whole-page overflow.
Existing backend tests and CI remain mandatory. Screenshot review of all
principal screens, access-controlled action links, schema unchanged, no-JS
fallback and native session/download/restore regression. Scope and focus each
take one navigation action. Do not invent title logic, automatic dates,
document preview endpoints, bulk operations or persistence absent from the
accepted backend. Regular Django form pages remain the mutation surface;
the existing archive picker retains entered form values and selections.

Visual approval of the implemented UI by the owner remains separate from CI
success. No production or development deployment, and no merge into main.
