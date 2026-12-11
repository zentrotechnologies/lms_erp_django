-- Provisions permission groups and navigation entries for G001. Run before the G001 backfill.
BEGIN;

LOCK TABLE public.adminauth_menudetails, public.usermanagement_designation, public.adminauth_permissions
    IN SHARE ROW EXCLUSIVE MODE;

DO $menus$
DECLARE
    org constant text := 'G001';
    sequence_id regclass;
    relation text;
    max_id bigint;
    org_group bigint;
    college_group bigint;
    guest_menu bigint;
    org_dashboard bigint;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.adminauth_menudetails WHERE id = 2 AND menu_name = 'LMS' AND "isActive") THEN
        RAISE EXCEPTION 'Expected an active LMS group with ID 2.';
    END IF;

    FOREACH relation IN ARRAY ARRAY['adminauth_menudetails','usermanagement_designation','adminauth_permissions'] LOOP
        sequence_id := pg_get_serial_sequence('public.' || relation, 'id')::regclass;
        IF sequence_id IS NULL THEN
            RAISE EXCEPTION 'No ID sequence for %', relation;
        END IF;
        EXECUTE format('SELECT max(id) FROM public.%I', relation) INTO max_id;
        IF max_id IS NOT NULL THEN
            PERFORM setval(sequence_id, GREATEST(max_id, pg_sequence_last_value(sequence_id)), TRUE);
        END IF;
    END LOOP;

    INSERT INTO public.adminauth_menudetails ("createdAt","isActive",menu_name,menu_path,parent_id,sort_order,menu_icon,user_type)
    SELECT CURRENT_TIMESTAMP, TRUE, item.name, item.path, item.parent_id, item.sort_order, item.icon, '1'
    FROM (VALUES
        ('Organization Dashboard','/organization/dashboard',0,1,'bi-buildings'),
        ('Guest Lecturers','/lms/visiting-lectures',2,41,'bi-person-workspace')
    ) AS item(name,path,parent_id,sort_order,icon)
    WHERE NOT EXISTS (SELECT 1 FROM public.adminauth_menudetails WHERE menu_path = item.path);

    UPDATE public.adminauth_menudetails SET "isActive" = TRUE
    WHERE menu_path IN ('/organization/dashboard','/lms/visiting-lectures');
    SELECT min(id) INTO org_dashboard FROM public.adminauth_menudetails WHERE menu_path = '/organization/dashboard';
    SELECT min(id) INTO guest_menu FROM public.adminauth_menudetails WHERE menu_path = '/lms/visiting-lectures';

    INSERT INTO public.usermanagement_designation ("createdAt","isActive",role_code,role_name,is_active,og_code)
    SELECT CURRENT_TIMESTAMP, TRUE, item.code, item.name, TRUE, org
    FROM (VALUES ('ORG_ADMIN_PORTAL','Organization Admin'),('COLLEGE_ADMIN_PORTAL','College Admin'),
                 ('FACULTY_PORTAL','Faculty Portal')) AS item(code,name)
    WHERE NOT EXISTS (SELECT 1 FROM public.usermanagement_designation WHERE og_code = org AND upper(role_code) = item.code);
    UPDATE public.usermanagement_designation SET "isActive" = TRUE, is_active = TRUE
    WHERE og_code = org AND upper(role_code) IN ('ORG_ADMIN_PORTAL','COLLEGE_ADMIN_PORTAL','FACULTY_PORTAL');

    SELECT min(id) INTO org_group FROM public.usermanagement_designation WHERE og_code = org AND upper(role_code) = 'ORG_ADMIN_PORTAL';
    SELECT min(id) INTO college_group FROM public.usermanagement_designation WHERE og_code = org AND upper(role_code) = 'COLLEGE_ADMIN_PORTAL';

    WITH admin_groups AS (SELECT org_group AS id, 2 AS role UNION ALL SELECT college_group, 3),
    old_grants AS (
        SELECT DISTINCT grp.id AS role_id, grants.menu_id
        FROM admin_groups AS grp
        JOIN public.adminauth_useradmin AS account ON account.role = grp.role AND account.og_code = org AND account."isActive"
        JOIN public.adminauth_permissions AS grants ON grants.role_id = COALESCE(account.designation,
            (SELECT min(id) FROM public.usermanagement_designation WHERE og_code = org AND upper(role_code) = 'ADMIN_PORTAL'))
            AND grants."isActive"
        JOIN public.adminauth_menudetails AS menu ON menu.id = grants.menu_id AND menu."isActive"
        WHERE grp.role = 2 OR lower(rtrim(COALESCE(menu.menu_path, ''), '/')) NOT IN ('/organization/dashboard','/user-management/permissions')
    ), desired AS (
        SELECT role_id, menu_id FROM old_grants
        UNION SELECT org_group, org_dashboard
        UNION SELECT org_group, guest_menu
        UNION SELECT college_group, guest_menu
        UNION SELECT org_group, id FROM public.adminauth_menudetails
            WHERE lower(rtrim(menu_path, '/')) = '/user-management/permissions' AND "isActive"
        UNION SELECT designation.id, guest_menu FROM public.usermanagement_designation AS designation
            WHERE designation.og_code = org AND designation."isActive" AND designation.is_active
              AND (upper(designation.role_code) = 'FACULTY_PORTAL' OR designation.id IN
                (SELECT account.designation FROM public.adminauth_useradmin AS account
                 WHERE account.og_code = org AND account.role = 5 AND account."isActive"))
    )
    INSERT INTO public.adminauth_permissions ("createdAt","isActive",role_id,menu_id,"all",add,edit,delete,approve)
    SELECT CURRENT_TIMESTAMP, TRUE, desired.role_id, desired.menu_id, FALSE,FALSE,FALSE,FALSE,FALSE
    FROM desired
    WHERE NOT EXISTS (SELECT 1 FROM public.adminauth_permissions AS existing
        WHERE existing.role_id = desired.role_id AND existing.menu_id = desired.menu_id AND existing."isActive");
END;
$menus$;

COMMIT;
