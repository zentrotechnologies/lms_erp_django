-- Add local department ownership for a course shared between colleges.
BEGIN;

ALTER TABLE public.adminauth_collegecourses
    ADD COLUMN IF NOT EXISTS department_id bigint;

CREATE INDEX IF NOT EXISTS collegecourses_department_id_idx
    ON public.adminauth_collegecourses (department_id);

COMMIT;
