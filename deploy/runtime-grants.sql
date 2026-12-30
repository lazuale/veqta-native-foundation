-- Выполнять от имени владельца схемы только после проверки отдельной БД NF.
-- Роль приложения не должна владеть таблицами или наследовать роль миграций.
BEGIN;
DO $$
BEGIN
    IF current_database() <> 'veqta_dev' THEN
        RAISE EXCEPTION 'Refusing to change privileges outside NF';
    END IF;
END
$$;
GRANT CONNECT ON DATABASE veqta_dev TO veqta_dev_runtime;
GRANT USAGE ON SCHEMA public TO veqta_dev_runtime;
REVOKE CREATE ON SCHEMA public FROM PUBLIC, veqta_dev_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO veqta_dev_runtime;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO veqta_dev_runtime;
-- Неизменяемые факты и связи только добавляются; их не изменяют и не удаляют.
REVOKE UPDATE, DELETE ON activity_workentry, activity_workentry_documents,
    documents_documententry, catalogs_catalogimport FROM veqta_dev_runtime;
-- Основные записи исправляют или закрывают, но не удаляют физически.
REVOKE DELETE ON activity_work, activity_request, documents_document, catalogs_employee,
    catalogs_organization, catalogs_position, catalogs_department, catalogs_equipment
    FROM veqta_dev_runtime;
-- Метаданные Django принадлежат роли миграций.
REVOKE INSERT, UPDATE, DELETE ON django_migrations, django_content_type,
    auth_permission FROM veqta_dev_runtime;
COMMIT;
