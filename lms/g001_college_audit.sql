-- Read-only. Review all four result sets before applying the G001 backfill.
SELECT id, college_code, college_name, status, "isActive"
FROM public.master_college WHERE og_code = 'G001'
ORDER BY id;

SELECT id, role, user_type, college_id, "isActive", deactivate
FROM public.adminauth_useradmin
WHERE og_code = 'G001'
ORDER BY role, id;

SELECT 'staff' AS source, college_id, COUNT(*) AS records
FROM public.adminauth_useradmin WHERE og_code = 'G001' AND role IN (3, 5) GROUP BY college_id
UNION ALL SELECT 'students', college_id, COUNT(*)
FROM public.candidate_candidate WHERE og_code = 'G001' GROUP BY college_id
UNION ALL SELECT 'enrollments', college_id, COUNT(*)
FROM public.enrollments_enrollments WHERE og_code = 'G001' GROUP BY college_id
UNION ALL SELECT 'college courses', college_id, COUNT(*)
FROM public.adminauth_collegecourses WHERE og_code = 'G001' GROUP BY college_id
UNION ALL SELECT 'departments', college_id, COUNT(*)
FROM public.master_department WHERE og_code = 'G001' GROUP BY college_id
ORDER BY source, college_id;

SELECT 'org admins' AS check_name, COUNT(*) AS count
FROM public.adminauth_useradmin WHERE og_code = 'G001' AND role = 2 AND "isActive" IS TRUE AND NOT deactivate
UNION ALL SELECT 'college admins', COUNT(*)
FROM public.adminauth_useradmin WHERE og_code = 'G001' AND role = 3 AND "isActive" IS TRUE AND NOT deactivate
UNION ALL SELECT 'active college records', COUNT(*)
FROM public.master_college WHERE og_code = 'G001' AND "isActive" IS TRUE AND status IS TRUE;
