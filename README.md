# VEQTA Native Foundation

A separate Django application based on NF-01–05, with native Django models, forms,
permissions, administration, migrations and tests. The repository is not a
deployment of the former VEQTA project.

## Components

- Existing Accounts user model and registration policy.
- One activity app, eleven explicit business models.
- Five native ModelAdmin catalogs and standard group/permission administration.
- Django templates, PostgreSQL ORM, locally vendored Bootstrap 5.3.9 and HTMX 4.0.2.
- Three working sections: works, documents, management control.

## Verification

The GitHub Actions workflow starts a disposable PostgreSQL 19.0 instance and uses
the locked Python and package versions. It applies the committed initial migrations,
checks for migration drift, runs native Django tests, and verifies selected desktop
workflows in a browser with a separate runtime database role and local test storage.
The runtime identity is also checked with native Django HTTP clients; the full
Django test suite uses the separate CI migration identity. Ruff and aggregate
branch-aware coverage (98% floor) are enforced in CI.
See the run's evidence artifact for the actual result and measurements.

The candidate configuration deliberately requires explicit isolated NF settings,
a separate database/identity, localhost port other than 5432/55439 and a distinct
secret. This is a guard, not proof of isolation. CI credentials are synthetic and
not usable for deployment. Do not connect to existing DEV/PROD/N09/pg-analytics.

Private FileField storage is local-only. The isolated candidate accepts original
files up to 100 MiB per file; production request limits require separate admission.
Storage read-back compares uploaded bytes before DB registration. Contextual
file preparation is outside the work lock; current state is rechecked under lock; this does not prove cross-system durability, and a
failed DB registration may leave an orphan. Do not retry blindly, erase unknown
files or expose public MEDIA. Real SMB/IT admission, joint operational backup/restore
and sensitive-file procedure remain open. PDF and supported image previews and
downloads use authenticated views. Production delivery and proxy policy remain open.

No historical data migration, deployment or cutover is authorized by this repository.
The prior accepted candidate and open findings remain unchanged.
