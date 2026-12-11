BEGIN;

ALTER TABLE public.attendance_leaveapplication
    ADD COLUMN IF NOT EXISTS leave_allocations jsonb NOT NULL DEFAULT '[]'::jsonb;

COMMIT;
