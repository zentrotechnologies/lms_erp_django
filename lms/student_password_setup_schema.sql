BEGIN;

DO $student_password_setup$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'candidate_candidate'
          AND column_name = 'must_change_password'
    ) THEN
        ALTER TABLE public.candidate_candidate
            ADD COLUMN must_change_password boolean NOT NULL DEFAULT FALSE;

        UPDATE public.candidate_candidate AS student
        SET must_change_password = TRUE
        WHERE student."isActive" IS TRUE
          AND student.source = 'ADMISSION'
          AND NOT EXISTS (
              SELECT 1 FROM public.candidate_candidatetoken AS token
              WHERE token.user_id IN (student.id::text, replace(student.id::text, '-', ''))
          );
    END IF;
END;
$student_password_setup$;

COMMIT;
