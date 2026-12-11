-- PostgreSQL. Run this against the LMS database that matches the exported MenuDetails catalog.
-- This updates menu definitions only. Map the menu IDs to designations in Permissions afterward.
BEGIN;

LOCK TABLE public.adminauth_menudetails IN SHARE ROW EXCLUSIVE MODE;

DO $menu_catalog$
DECLARE
    menu_sequence regclass;
    highest_menu_id bigint;
    sequence_value bigint;
    sequence_called boolean;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.adminauth_menudetails
        WHERE id = 2 AND menu_name = 'LMS' AND parent_id = 555 AND "isActive" = TRUE
    ) OR NOT EXISTS (
        SELECT 1 FROM public.adminauth_menudetails
        WHERE id = 12 AND menu_name = 'My Links' AND parent_id = 555 AND "isActive" = TRUE
    ) THEN
        RAISE EXCEPTION 'Expected LMS (2) and My Links (12) groups. Check this database against the export.';
    END IF;

    -- Imports with explicit IDs can leave the generator behind the catalog.
    menu_sequence := pg_get_serial_sequence('public.adminauth_menudetails', 'id')::regclass;
    IF menu_sequence IS NULL THEN
        RAISE EXCEPTION 'No PostgreSQL sequence is attached to adminauth_menudetails.id.';
    END IF;

    SELECT MAX(id) INTO highest_menu_id FROM public.adminauth_menudetails;
    EXECUTE format('SELECT last_value, is_called FROM %s', menu_sequence)
        INTO sequence_value, sequence_called;

    IF highest_menu_id > sequence_value
        OR (highest_menu_id = sequence_value AND NOT sequence_called) THEN
        PERFORM setval(menu_sequence, highest_menu_id, TRUE);
    END IF;
END;
$menu_catalog$;

-- Move the admin plan link first so row 8 can take its former faculty URL.
UPDATE public.adminauth_menudetails AS menu
SET menu_path = '/admin/lesson-plans',
    "updatedAt" = CURRENT_TIMESTAMP
WHERE menu.id = 7
  AND menu.menu_name = 'Lesson Plan Management'
  AND menu.menu_path = '/LMS/lesson-plan'
  AND NOT EXISTS (
      SELECT 1 FROM public.adminauth_menudetails AS existing
      WHERE existing.menu_path = '/admin/lesson-plans'
  );

-- Keep existing menu IDs and their permission mappings where the exported rows still match.
WITH updates(id, previous_name, name, path, parent_id, sort_order, icon) AS (
    VALUES
        (3, 'Study Material', 'Study Materials', '/LMS/material-library', 2, 3, 'bi-folder2-open'),
        (6, 'My Timetable', 'My Timetable', '/LMS/my-timetable', 2, 6, 'bi-calendar-check'),
        (7, 'Lesson Plan Management', 'Lesson Plan Management', '/admin/lesson-plans', 2, 7, 'bi-file-earmark-text'),
        (8, 'My Lesson Plans', 'My Lesson Plan', '/LMS/lesson-plan', 2, 8, 'bi-journal-text'),
        (10, 'Lecture Register', 'College Lecture Register', '/admin/lecture-register', 2, 10, 'bi-journal-bookmark'),
        (11, 'My Lecture Register', 'My Lecture Register', '/LMS/lecture-register', 2, 11, 'bi-journal-check'),
        (13, 'My Profile', 'My Profile', '/My-Links/profile', 12, 13, 'bi-person-badge'),
        (14, 'Change Password', 'Change Password', '/My-Links/change-password', 12, 14, 'bi-key'),
        (24, 'Holiday', 'Holiday Calendar', '/My-Links/holiday-list', 12, 24, 'bi-calendar-event')
)
UPDATE public.adminauth_menudetails AS menu
SET menu_name = updates.name,
    menu_path = updates.path,
    parent_id = updates.parent_id,
    sort_order = updates.sort_order,
    menu_icon = updates.icon,
    "updatedAt" = CURRENT_TIMESTAMP
FROM updates
WHERE menu.id = updates.id
  AND (menu.menu_name = updates.previous_name OR menu.menu_name = updates.name)
  AND NOT EXISTS (
      SELECT 1 FROM public.adminauth_menudetails AS other
      WHERE other.menu_path = updates.path AND other.id <> menu.id
  )
  AND (menu.menu_name, menu.menu_path, menu.parent_id, menu.sort_order, menu.menu_icon)
      IS DISTINCT FROM (updates.name, updates.path, updates.parent_id, updates.sort_order, updates.icon);

-- Reuse existing routes. Insert only routes that are missing.
WITH desired(name, path, parent_id, sort_order, icon) AS (
    VALUES
        ('Dashboard', '/dashboard', 0, 1, 'bi-speedometer2'),
        ('Dashboard', '/admin/dashboard', 0, 1, 'bi-speedometer2'),
        ('Dashboard', '/student/dashboard', 0, 1, 'bi-speedometer2'),
        ('Study Materials', '/LMS/material-library', 2, 3, 'bi-folder2-open'),
        ('My Timetable', '/LMS/my-timetable', 2, 6, 'bi-calendar-check'),
        ('Attendance Report', '/student/attendance-report', 2, 28, 'bi-clipboard-check'),
        ('Lesson Plan Management', '/admin/lesson-plans', 2, 7, 'bi-file-earmark-text'),
        ('My Lesson Plan', '/LMS/lesson-plan', 2, 8, 'bi-journal-text'),
        ('College Lecture Register', '/admin/lecture-register', 2, 10, 'bi-journal-bookmark'),
        ('My Lecture Register', '/LMS/lecture-register', 2, 11, 'bi-journal-check'),
        ('My Profile', '/My-Links/profile', 12, 13, 'bi-person-badge'),
        ('Change Password', '/My-Links/change-password', 12, 14, 'bi-key'),
        ('Holiday Calendar', '/My-Links/holiday-list', 12, 24, 'bi-calendar-event'),
        ('Staff Course Allocation', '/LMS/staff-allocations', 2, 30, 'bi-person-workspace'),
        ('Course Management', '/LMS/course-management', 2, 31, 'bi-collection'),
        ('Holiday Master', '/admin/holidays', 15, 32, 'bi-calendar-plus'),
        ('Leave Application', '/My-Links/leave-application', 12, 33, 'bi-calendar2-check'),
        ('Leave Management', '/admin/leave-management', 12, 39, 'bi-calendar2-check'),
        ('Reports and Salary Slips', '/LMS/reports', 2, 40, 'bi-file-earmark-bar-graph'),
        ('E-Resources', '/e-resources', 12, 34, 'bi-book'),
        ('My Staff Attendance', '/My-Links/staff-attendance', 12, 35, 'bi-clock'),
        ('Practical Batches', '/admin/practical-batches', 2, 36, 'bi-people'),
        ('Staff-wise Lecture Report', '/LMS/staff-lecture-report', 2, 37, 'bi-clipboard-data'),
        ('Staff Attendance and Payroll', '/user-management/staff-attendance',
            (SELECT parent_id FROM public.adminauth_menudetails WHERE lower(rtrim(menu_path, '/')) = '/user-management/employeelist'
             AND "isActive" IS TRUE ORDER BY id LIMIT 1), 38, 'bi-calendar-check')
)
INSERT INTO public.adminauth_menudetails
    ("createdAt", "isActive", menu_name, menu_path, parent_id, sort_order, menu_icon, user_type)
SELECT CURRENT_TIMESTAMP, TRUE, name, path, parent_id, sort_order, icon, '1'
FROM desired
WHERE desired.parent_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM public.adminauth_menudetails AS menu WHERE menu.menu_path = desired.path);

-- Review the catalog before assigning permissions. Check inactive rows and any reused routes.
SELECT id, menu_name, menu_path, parent_id, sort_order, "isActive"
FROM public.adminauth_menudetails
WHERE "isActive" = TRUE OR id IN (3, 6, 7, 8, 10, 11, 13, 14, 24)
ORDER BY sort_order, id;

COMMIT;
