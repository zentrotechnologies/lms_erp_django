-- Apply only after reviewing g001_college_audit.sql. This assumes G001 currently operates one college.
BEGIN;

DO $backfill$
DECLARE
    org constant text := 'G001';
    college text;
    org_admin uuid;
    college_admin uuid;
    aliases text[];
    t text;
    exception_count bigint;
BEGIN
    IF EXISTS (SELECT 1 FROM public.master_organizationcollegesettings WHERE og_code = org AND enabled) THEN
        RAISE EXCEPTION 'G001 is already enabled. Do not rerun the one-college backfill.';
    END IF;

    SELECT id INTO STRICT org_admin FROM public.adminauth_useradmin
    WHERE og_code = org AND role = 2 AND "isActive" IS TRUE AND NOT deactivate;
    SELECT id INTO STRICT college_admin FROM public.adminauth_useradmin
    WHERE og_code = org AND role = 3 AND "isActive" IS TRUE AND NOT deactivate;

    IF (SELECT COUNT(*) FROM public.master_college WHERE og_code = org AND "isActive" IS TRUE) > 1 THEN
        RAISE EXCEPTION 'Multiple G001 college records exist. Resolve ownership before backfilling.';
    END IF;
    SELECT id::text INTO college FROM public.master_college WHERE og_code = org AND "isActive" IS TRUE AND status IS TRUE;
    IF college IS NULL THEN
        IF EXISTS (SELECT 1 FROM public.master_college WHERE og_code = org) THEN
            RAISE EXCEPTION 'G001 has existing college records, but no active college.';
        END IF;
        INSERT INTO public.master_college ("createdAt", "isActive", college_code, college_name, status, og_code)
        SELECT CURRENT_TIMESTAMP, TRUE, 'G001-MAIN', COALESCE(NULLIF(name, ''), 'Gyan Pragya College'), TRUE, org
        FROM public.adminauth_useradmin WHERE id = college_admin
        RETURNING id::text INTO college;
    END IF;
    aliases := ARRAY[college, org_admin::text, replace(org_admin::text, '-', ''),
                     college_admin::text, replace(college_admin::text, '-', '')];

    FOREACH t IN ARRAY ARRAY['adminauth_useradmin','candidate_candidate','enrollments_enrollments','adminauth_collegecourses']
    LOOP
        EXECUTE format('SELECT count(*) FROM public.%I WHERE og_code = $1 AND NULLIF(btrim(college_id), '''') IS NOT NULL AND NOT (college_id = ANY($2))', t)
          INTO exception_count USING org, aliases;
        IF exception_count > 0 THEN
            RAISE EXCEPTION 'Unrecognized college references in % (% rows). Review before backfill.', t, exception_count;
        END IF;
    END LOOP;

    UPDATE public.adminauth_useradmin SET college_id = college
    WHERE og_code = org AND role IN (3, 5);
    UPDATE public.candidate_candidate SET college_id = college WHERE og_code = org;
    UPDATE public.enrollments_enrollments SET college_id = college WHERE og_code = org;
    UPDATE public.adminauth_collegecourses SET college_id = college WHERE og_code = org;

    FOREACH t IN ARRAY ARRAY[
        'master_department',
        'master_classgroup',
        'course_coursesubjects',
        'course_courseclass',
        'course_studentsubjectallocation',
        'course_studymaterial',
        'course_facultycourseallocation',
        'course_lessonplan',
        'course_lessonplanunit',
        'course_lessonplanexecution',
        'course_electronicresource',
        'candidate_candidatedocuments',
        'candidate_admissionapplication',
        'candidate_candidateeducation',
        'candidate_candidatephotosignature',
        'schedule_timetabletemplate',
        'schedule_practicalbatch',
        'schedule_timetableslot',
        'schedule_lectureentry',
        'schedule_reschedulelog',
        'attendance_candidateattendance',
        'attendance_lectureattendancedetail',
        'attendance_facultyattendance',
        'attendance_holiday',
        'attendance_leaveapplication',
        'attendance_leave_adjacent_lecture',
        'attendance_facultysalaryrate',
        'attendance_leavedesignationchange'
    ] LOOP
        -- Older workflows used the creating administrator's UUID as the college key.
        EXECUTE format($check$
            SELECT count(*) FROM public.%I
            WHERE og_code = $1
              AND NULLIF(btrim(college_id), '') IS NOT NULL
              AND NOT (btrim(college_id) = ANY($2))
        $check$, t) INTO exception_count USING org, aliases;
        IF exception_count > 0 THEN
            RAISE EXCEPTION 'Unrecognized preassigned ownership in % (% rows). Review before backfill.', t, exception_count;
        END IF;
        EXECUTE format($assign$
            UPDATE public.%I SET college_id = $2
            WHERE og_code = $1
              AND college_id IS DISTINCT FROM $2
              AND (NULLIF(btrim(college_id), '') IS NULL OR btrim(college_id) = ANY($3))
        $assign$, t) USING org, college, aliases;
    END LOOP;

    UPDATE public.course_studymaterialitem AS item SET college_id = college
    FROM public.course_studymaterial AS material
    WHERE item.study_material_id = material.id AND material.og_code = org AND item.college_id IS NULL;

    -- Existing courses remain available at the current college.
    INSERT INTO public.adminauth_collegecourses ("createdAt", "isActive", college_id, course_id, og_code)
    SELECT CURRENT_TIMESTAMP, TRUE, college, c.id, org
    FROM public.course_course AS c
    WHERE c.og_code = org AND c."isActive" IS TRUE AND NOT EXISTS (
        SELECT 1 FROM public.adminauth_collegecourses AS link
        WHERE link.og_code = org AND link.college_id = college AND link.course_id = c.id
    );

    INSERT INTO public.master_organizationcollegesettings(og_code, enabled) VALUES (org, TRUE)
    ON CONFLICT (og_code) DO UPDATE SET enabled = EXCLUDED.enabled;
END;
$backfill$;

COMMIT;
