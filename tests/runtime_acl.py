"""Read-only verification of effective privileges under the CI runtime identity."""

from django.db import connection

append_only = (
    "activity_workentry",
    "activity_workentry_documents",
    "documents_documententry",
    "catalogs_catalogimport",
)
no_delete = (
    "activity_work",
    "activity_request",
    "documents_document",
    "catalogs_employee",
    "catalogs_organization",
    "catalogs_position",
    "catalogs_department",
    "catalogs_equipment",
)
read_only = ("django_migrations", "django_content_type", "auth_permission")
with connection.cursor() as cursor:
    cursor.execute("SELECT current_database(), current_user")
    assert cursor.fetchone() == ("veqta_dev", "veqta_dev_runtime")
    for tables, privileges in (
        (append_only, {"SELECT", "INSERT"}),
        (no_delete, {"SELECT", "INSERT", "UPDATE"}),
        (read_only, {"SELECT"}),
    ):
        for table in tables:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                cursor.execute(
                    "SELECT has_table_privilege(current_user, %s, %s)",
                    [table, privilege],
                )
                assert cursor.fetchone()[0] == (privilege in privileges), (
                    table,
                    privilege,
                )
                print(
                    f"{table}: {privilege} {'yes' if privilege in privileges else 'no'}"
                )
    cursor.execute("SELECT pg_has_role(current_user, 'veqta_dev_migrator', 'MEMBER')")
    assert not cursor.fetchone()[0]
print("PASS: runtime ACL for 15 protected relations and role membership")
