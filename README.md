# VEQTA Native Foundation — NF-06

SOURCE-ONLY. New project in a separate local directory, based on approved NF-01–04 and NF-05. No deployment, no admitted test environment, no product execution or generated activity migrations. Do not use this source tree as a release.

## Components

- Existing Accounts user model and registration policy (copied unchanged).
- One ordinary Django activity app, eleven explicit business models.
- Five native ModelAdmin catalogs, standard group/permission administration with restriction on group changes.
- Django forms/templates/views, PostgreSQL ORM, locally vendored Bootstrap 5.3.9 and HTMX 4.0.2.
- Three sections: works, documents, management control.

## Future separately authorized verification

A new disposable PostgreSQL and private storage are required. The configuration deliberately requires a separate explicit NF environment, dedicated database/identity, loopback port other than 5432/55439, and a distinct secret. This is a configuration guard only, not proof of isolation. No actual credentials are provided. The new activity initial migrations have not been generated: use native migrations only after admission and separate authorization. The unchanged Accounts migration is retained. No old activity migration history or deployment configuration is included.

Test sources are present but unexecuted. After explicit admission, use pinned dependencies and native Django checks, initial migration generation and application, Django test runner and separate browser verification. Do not connect to existing DEV/PROD/N09/pg-analytics.

Private FileField storage is local-only for this candidate. Storage read-back compares the uploaded bytes before DB registration. That is not a cross-system commit/durability proof, and a failed DB registration may leave an orphan. Do not retry blindly, erase unknown files or expose public MEDIA. Real SMB/IT admission, joint backup/restore and sensitive-file procedure remain open. Inline viewing of PDF is not enabled (D08 remains open); download is via authenticated view.

No historical data migration or cutover. Existing candidate and open findings remain unchanged.
