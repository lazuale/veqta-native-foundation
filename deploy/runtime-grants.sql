-- Execute as the schema owner, only after verifying the separate NF database.
-- Runtime must never own application tables or inherit the migration role.
BEGIN;
DO $$
BEGIN
    IF current_database() <> 'veqta_nf' THEN
        RAISE EXCEPTION 'Refusing to change privileges outside NF';
    END IF;
END
$$;
GRANT CONNECT ON DATABASE veqta_nf TO veqta_nf_runtime;
GRANT USAGE ON SCHEMA public TO veqta_nf_runtime;
REVOKE CREATE ON SCHEMA public FROM PUBLIC, veqta_nf_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO veqta_nf_runtime;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO veqta_nf_runtime;
-- Immutable facts and links are appended, not overwritten or removed.
REVOKE UPDATE, DELETE ON activity_workentry, activity_workentry_documents,
    documents_documententry, catalogs_personnelimport FROM veqta_nf_runtime;
-- Core registrations are corrected or closed, not physically deleted.
REVOKE DELETE ON activity_work, activity_request, documents_document
    FROM veqta_nf_runtime;
-- Django metadata is owned by migrations.
REVOKE INSERT, UPDATE, DELETE ON django_migrations, django_content_type,
    auth_permission FROM veqta_nf_runtime;
COMMIT;
