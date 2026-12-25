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
# These are current relations, not immutable journal entries; correction may remove links.
card_relations = (
    "activity_worksubject",
    "activity_workemployee",
    "activity_workemployeesubject",
    "activity_workequipment",
    "activity_workequipmentsubject",
    "documents_documentsubject",
    "documents_documentemployee",
    "documents_documentemployeesubject",
    "documents_documentequipment",
    "documents_documentequipmentsubject",
)

with connection.cursor() as cursor:
    cursor.execute("SELECT current_database(), current_user")
    assert cursor.fetchone() == ("veqta_dev", "veqta_dev_runtime")
    for tables, privileges in (
        (append_only, {"SELECT", "INSERT"}),
        (no_delete, {"SELECT", "INSERT", "UPDATE"}),
        (read_only, {"SELECT"}),
        (card_relations, {"SELECT", "INSERT", "UPDATE", "DELETE"}),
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
    cursor.execute("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
    assert not cursor.fetchone()[0]
    for table in card_relations:
        cursor.execute("SELECT pg_get_serial_sequence(%s, 'id')", [table])
        sequence = cursor.fetchone()[0]
        assert sequence
        cursor.execute(
            "SELECT has_sequence_privilege(current_user, %s, 'USAGE')", [sequence]
        )
        assert cursor.fetchone()[0], sequence
        cursor.execute(
            "SELECT pg_get_userbyid(relowner) = current_user FROM pg_class WHERE oid = %s::regclass",
            [table],
        )
        assert not cursor.fetchone()[0], table
print(
    "PASS: runtime ACL for 15 protected and 10 current P2 relations, sequences, ownership and role membership"
)
