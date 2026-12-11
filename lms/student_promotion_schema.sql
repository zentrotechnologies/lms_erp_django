BEGIN;

ALTER TABLE public.enrollments_enrollments
    ADD COLUMN IF NOT EXISTS semester_id bigint;

COMMIT;
