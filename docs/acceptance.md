# Native Foundation verification scope

Approved NF-01–05 define the business model and Native-first implementation.
CI uses a disposable PostgreSQL instance and local synthetic file storage.
The workflow is the source of actual test, static-check, browser and restore
results; see its evidence artifact for the exact revision.

Django tests use the separate migration identity to create and flush test
databases. Browser and targeted HTTP persistence checks use the non-DDL runtime
identity on the disposable database. This is not a production ACL admission.

Ordinary repeated create after an unknown result retains the NF-03 limitation;
last-write for ordinary authorized metadata remains intentional. Inline original
registration shares native Django FileField persistence with independent archive
registration, but contextual publication and its work fact are atomic in SQL.
An unknown SQL result can leave an orphan, so never delete or retry blindly.
The isolated limit is 100 MiB per file; reverse-proxy and network storage
admission, HTTPS and operational monitoring remain outside this verification.

No change to the existing environments or deployment is authorized.
