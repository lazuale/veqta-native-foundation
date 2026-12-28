# VEQTA F07.1 — WCAG 2.2 AA Audit Completeness

Status: implementation in isolated branch; audit-only.  
Baseline: `aa8fc79be23cb8206039e6206424754babe39a4d`.  
Branch: `f07-1/audit-completeness`.

## Safety boundary

- No product templates, views, models, migrations, runtime configuration, or product dependencies are changed in F07.1.
- No connections to DEV or PROD are made.
- CI uses its disposable PostgreSQL service and synthetic fixtures only.
- Main, DEV and PROD remain untouched.
- F07.2, F07.3, F08 and F09 are explicitly out of scope.

## Evidence model

The audit distinguishes four criterion states: PASS, FAIL, NOT TESTED and N/A. A criterion is NOT TESTED until a named assessor attaches reproducible evidence and records the exact scope. N/A requires criterion-specific normative reasoning and scope. No automated scan can promote a criterion to PASS by itself.

The CI inventory is source-derived from Django's URL resolver. Each route records its route pattern, qualified URL name, callback module/name, namespace, admin classification and whether it is dynamic. HTTP methods are deliberately marked NOT_STATICALLY_DETERMINED: decorators and runtime behaviour must be verified by process tests rather than guessed from URL patterns.

The process registry records end-to-end journey candidates for authentication, work, documents, control/charts, workwear and Django Admin. It is a test plan, not evidence that each journey passed. Role snapshots read the actual synthetic Django users and effective permissions after fixture creation.

## 55 criteria

`tests/wcag-criteria.json` contains all 55 WCAG 2.2 Level A and AA success criteria with official identifiers, titles, level, verification approach and initial NOT_TESTED state. No criterion is pre-marked N/A or PASS.

## Inventory command

Run after CI synthetic fixtures are created:

```bash
python tests/wcag_inventory.py --output "$EVIDENCE/wcag-inventory"
```

The output contains:
- `manifest.json` — counts, revision, limitations and inventory summary;
- `routes.json` — complete source-derived Django route inventory;
- `roles.json` — actual fixture presence, flags and effective permissions;
- `processes.json` — end-to-end process sampling plan;
- `criteria.json` — the complete 55-criterion baseline.

## Browser audit corrections

The baseline attempted a browser GET against `/workwear/<id>/add/`, which is POST-only and returned HTTP 405. This is a test-design error, not an accessibility finding. F07.1 removes that invalid navigation and audits the GET selection/preview state instead. The add operation remains part of the end-to-end POST journey in the existing workwear browser suite.

The employee-history route returned HTTP 200 in the server log, but Playwright reported an interrupted navigation. Browser navigation is changed to wait for the document commit and DOM availability, rather than the full load event, to avoid treating an interrupted load lifecycle as an automatic route gap. The response status and final URL are still asserted.

## Interpretation and limits

- Route count is not state coverage.
- A route is not considered fully tested merely because it returned HTTP 200.
- Process coverage requires completion of each required transition and observation of resulting UI state.
- A role fixture found in the database does not prove that all authorisation combinations are covered.
- axe violations, incomplete results, passes and inapplicable rules remain separate evidence categories.
- Zoom 200%/400%, text-only resize, keyboard, screen readers, forced-colors, content-specific alternatives and expert manual checks remain NOT TESTED until manually evidenced.
- The 320 CSS px diagnostic is not a substitute for real browser zoom.
- Any route or process that cannot be exercised remains a visible coverage gap; it is not silently excluded.

## F07.1 acceptance gates

1. The source-derived route inventory is generated in CI and tied to the exact commit.
2. Four authenticated synthetic role fixtures are found with effective permissions; the anonymous profile is explicitly represented without a database user.
3. All 55 criteria are present exactly once and remain NOT_TESTED until evidence is assessed.
4. The process registry covers the six in-scope areas.
5. The workwear browser audit no longer treats a POST-only endpoint as a GET page.
6. The history page can be inspected without navigation-lifecycle false negatives; a real HTTP/application error remains a gap.
7. CI uploads the inventory and the full audit evidence even on failure.
8. No product behaviour or runtime environment is changed.

F07.1 may be accepted as AUDIT COVERAGE ESTABLISHED only if each gate is supported by CI evidence and the remaining manual limitations are explicit. It cannot declare WCAG conformance.
