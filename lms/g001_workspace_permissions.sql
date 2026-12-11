-- Run in pgAdmin after the existing G001 college bootstrap.
BEGIN;
LOCK TABLE public.adminauth_menudetails, public.usermanagement_designation, public.adminauth_permissions
    IN SHARE ROW EXCLUSIVE MODE;

DO $workspace$
DECLARE
    org constant text := 'G001';
    source_table text;
    sequence_id regclass;
    highest_id bigint;
    organization_group bigint;
    college_group bigint;
    hod_group bigint;
    student_group bigint;
BEGIN
    SELECT min(id) INTO organization_group FROM public.usermanagement_designation
    WHERE og_code = org AND upper(role_code) = 'ORG_ADMIN_PORTAL' AND "isActive" AND is_active;
    SELECT min(id) INTO college_group FROM public.usermanagement_designation
    WHERE og_code = org AND upper(role_code) = 'COLLEGE_ADMIN_PORTAL' AND "isActive" AND is_active;
    IF organization_group IS NULL OR college_group IS NULL THEN
        RAISE EXCEPTION 'Run multi_college_menu.sql for G001 first';
    END IF;

    FOREACH source_table IN ARRAY ARRAY['adminauth_menudetails', 'usermanagement_designation', 'adminauth_permissions'] LOOP
        sequence_id := pg_get_serial_sequence('public.' || source_table, 'id')::regclass;
        IF sequence_id IS NULL THEN
            RAISE EXCEPTION 'No ID sequence for %', source_table;
        END IF;
        EXECUTE format('SELECT max(id) FROM public.%I', source_table) INTO highest_id;
        IF highest_id IS NOT NULL THEN
            PERFORM setval(sequence_id, GREATEST(highest_id, pg_sequence_last_value(sequence_id)), TRUE);
        END IF;
    END LOOP;

    INSERT INTO public.adminauth_menudetails
        ("createdAt", "isActive", menu_name, menu_path, parent_id, sort_order, menu_icon, user_type)
    SELECT CURRENT_TIMESTAMP, TRUE, item.name, item.path, 0, item.sort, item.icon, '1'
    FROM (VALUES
        ('College Master', '/organization/colleges', 9, 'bi-buildings'),
        ('Salary Slips', '/organization/salary-slips', 10, 'bi-receipt'),
        ('Leave Management', '/admin/leave-management', 11, 'bi-calendar-check'),
        ('Academic and Staff Reports', '/lms/reports', 12, 'bi-file-earmark-bar-graph'),
        ('College Lecture Register', '/admin/lecture-register', 13, 'bi-journal-bookmark'),
        ('Available Courses', '/lms/available-courses', 14, 'bi-mortarboard'),
        ('Student Feedback', '/my-links/student-feedback', 15, 'bi-chat-square-text')
    ) AS item(name, path, sort, icon)
    WHERE NOT EXISTS (
        SELECT 1 FROM public.adminauth_menudetails WHERE lower(rtrim(menu_path, '/')) = item.path
    );
    UPDATE public.adminauth_menudetails SET "isActive" = TRUE
    WHERE lower(rtrim(menu_path, '/')) IN ('/organization/colleges', '/organization/salary-slips',
        '/admin/leave-management', '/lms/reports', '/admin/lecture-register', '/lms/available-courses', '/my-links/student-feedback');

    UPDATE public.adminauth_menudetails SET menu_name = 'Academic and Staff Reports'
    WHERE lower(rtrim(menu_path, '/')) = '/lms/reports';
    UPDATE public.adminauth_menudetails SET menu_name = 'Staff Attendance'
    WHERE lower(rtrim(menu_path, '/')) = '/user-management/staff-attendance';

    INSERT INTO public.usermanagement_designation ("createdAt", "isActive", role_code, role_name, is_active, og_code)
    SELECT CURRENT_TIMESTAMP, TRUE, 'HOD_PORTAL', 'HOD department access', TRUE, org
    WHERE NOT EXISTS (
        SELECT 1 FROM public.usermanagement_designation WHERE og_code = org AND upper(role_code) = 'HOD_PORTAL'
    );
    UPDATE public.usermanagement_designation SET "isActive" = TRUE, is_active = TRUE
    WHERE og_code = org AND upper(role_code) = 'HOD_PORTAL';
    SELECT min(id) INTO hod_group FROM public.usermanagement_designation
    WHERE og_code = org AND upper(role_code) = 'HOD_PORTAL';

    INSERT INTO public.usermanagement_designation ("createdAt", "isActive", role_code, role_name, is_active, og_code)
    SELECT CURRENT_TIMESTAMP, TRUE, 'STUDENT_PORTAL', 'Student Portal', TRUE, org
    WHERE NOT EXISTS (
        SELECT 1 FROM public.usermanagement_designation WHERE og_code = org AND upper(role_code) = 'STUDENT_PORTAL'
    );
    SELECT min(id) INTO student_group FROM public.usermanagement_designation
    WHERE og_code = org AND upper(role_code) = 'STUDENT_PORTAL' AND "isActive" AND is_active;

    WITH catalog AS (
        SELECT lower(rtrim(menu_path, '/')) AS path, min(id) AS id
        FROM public.adminauth_menudetails WHERE "isActive" AND menu_path IS NOT NULL GROUP BY 1
    ), required(role_id, menu_id) AS (
        SELECT organization_group, id FROM catalog WHERE path IN (
            '/organization/dashboard', '/organization/colleges', '/organization/salary-slips', '/admin/student-admission',
            '/admin/lecture-register', '/admin/lesson-plans', '/admin/leave-management',
            '/lms/staff-lecture-report', '/lms/reports', '/e-resources', '/my-links/leave-application',
            '/my-links/staff-attendance', '/user-management/staff-attendance', '/lms/available-courses', '/my-links/student-feedback'
        ) OR path LIKE '/masters/%' OR path LIKE '/user-management/%'
        UNION
        SELECT college_group, id FROM catalog WHERE path IN (
            '/admin/lecture-register', '/admin/lesson-plans', '/admin/leave-management', '/lms/staff-lecture-report',
            '/lms/reports', '/e-resources', '/my-links/leave-application', '/my-links/staff-attendance',
            '/user-management/staff-attendance', '/user-management/employee-list', '/user-management/employeelist',
            '/lms/available-courses', '/my-links/student-feedback'
        ) OR path LIKE '/masters/%'
        UNION
        SELECT student_group, id FROM catalog WHERE student_group IS NOT NULL AND path = '/my-links/student-feedback'
        UNION
        SELECT hod_group, id FROM catalog WHERE path IN (
            '/admin/lecture-register', '/admin/leave-management', '/admin/lesson-plans',
            '/lms/staff-lecture-report', '/lms/reports', '/lms/staff-allocations', '/lms/allocations',
            '/lms/lecture-time-table', '/admin/practical-batches'
        )
    )
    INSERT INTO public.adminauth_permissions ("createdAt", "isActive", role_id, menu_id, "all", add, edit, delete, approve)
    SELECT CURRENT_TIMESTAMP, TRUE, role_id, menu_id, FALSE, FALSE, FALSE, FALSE, FALSE FROM required
    WHERE NOT EXISTS (
        SELECT 1 FROM public.adminauth_permissions AS saved
        WHERE saved.role_id = required.role_id AND saved.menu_id = required.menu_id AND saved."isActive"
    );

    UPDATE public.adminauth_permissions AS grants SET "isActive" = FALSE, "updatedAt" = CURRENT_TIMESTAMP
    FROM public.adminauth_menudetails AS menu
    WHERE menu.id = grants.menu_id AND grants.role_id = college_group AND grants."isActive"
      AND (
          lower(rtrim(menu.menu_path, '/')) LIKE '/organization/%'
          OR lower(rtrim(menu.menu_path, '/')) IN ('/admin/student-admission', '/lms/course-management')
          OR (lower(rtrim(menu.menu_path, '/')) LIKE '/user-management/%'
              AND lower(rtrim(menu.menu_path, '/')) NOT IN ('/user-management/staff-attendance', '/user-management/employee-list', '/user-management/employeelist'))
      );
END;
$workspace$;

COMMIT;
