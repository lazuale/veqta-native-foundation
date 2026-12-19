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
See the run's evidence artifact for the actual result and measurements.

The candidate configuration deliberately requires explicit isolated NF settings,
a separate database/identity, localhost port other than 5432/55439 and a distinct
secret. This is a guard, not proof of isolation. CI credentials are synthetic and
not usable for deployment. Do not connect to existing DEV/PROD/N09/pg-analytics.

Private FileField storage is local-only. Storage read-back compares the uploaded
bytes before DB registration; this does not prove cross-system durability, and a
failed DB registration may leave an orphan. Do not retry blindly, erase unknown
files or expose public MEDIA. Real SMB/IT admission, joint operational backup/restore
and sensitive-file procedure remain open. Inline viewing of PDF (D08) remains open;
download is via authenticated view.

No historical data migration, deployment or cutover is authorized by this repository.
The prior accepted candidate and open findings remain unchanged.
