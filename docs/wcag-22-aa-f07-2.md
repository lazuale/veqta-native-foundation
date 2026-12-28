# VEQTA F07.2 — WCAG 2.2 AA Remediation, package 1

Status: implementation in isolated branch; verification pending.  
Baseline: `aa8fc79be23cb8206039e6206424754babe39a4d`.  
F07.1 audit-completeness head: `4d1bd8ab9d15228b325a65f15d7783c068083961`.  
Branch: `f07-2/wcag-remediation`.

## Safety boundary

- Product business rules, models, migrations and permissions are unchanged.
- No DEV or PROD connection is made.
- CI uses disposable PostgreSQL and synthetic fixtures only.
- Main, DEV and PROD remain untouched.
- This package does not claim WCAG conformance or certification.

## Implemented corrections

### Tom Select in VEQTA forms

- Resolve the associated visible label and give it a stable ID when required.
- Expose the visible combobox with `aria-labelledby`.
- Associate the dropdown list with the same accessible label.
- Keep the native select out of the accessibility tree while the enhanced widget is active.
- Restore the native select's accessibility state when HTMX removes the widget and Tom Select is destroyed.
- Preserve the native select as the submitted form control.

### Django Admin

- Load scoped accessibility styles and script through the supported Django Admin template blocks.
- Add a stable label association to the visible Select2 selection control and rendered value.
- Give tooltip-only help controls an explicit image role.
- Increase minimum dimensions of common checkbox/radio controls and filter links.

### Shared VEQTA styles

- Correct the grouped Tom Select option heading text colour against the light dropdown background.

## Automated regression evidence

`tests/wcag_audit.cjs` now records visible enhanced controls in each audited state and asserts that every visible Tom Select and Django Select2 control has a non-empty accessible name derived from a real label or explicit accessible name.

The test does not infer a pass for all WCAG criteria from axe. All 55 criteria remain subject to individual assessment. Manual checks remain required for keyboard operation, focus order and visibility, zoom/reflow, text spacing, contrast of actual states, screen-reader output, and all applicable process transitions.

## Acceptance gates

1. CI completes on the exact branch HEAD.
2. The browser audit records named controls on every applicable form and Admin state.
3. No new axe violations are introduced; each existing finding is classified and tracked.
4. HTMX enhancement/destruction cycles preserve the native select and selected values.
5. The full browser, HTTP, restore-integrity and dependency-audit steps complete.
6. Evidence artifacts are tied to the exact commit and reviewed before any merge decision.

A green CI run is necessary but not sufficient for WCAG 2.2 AA acceptance. Expert manual testing and assistive-technology checks are still required.
