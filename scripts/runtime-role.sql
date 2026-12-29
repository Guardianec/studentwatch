-- Execute only as migration owner in a dedicated Postup database.
-- Provision a new plain SQL role postup_runtime separately, without inherited memberships.
BEGIN;
SET LOCAL lock_timeout = '10s';
-- pg_dump must lock both relations. Only the dedicated application login sees rows.
-- The literal name keeps the policies restorable on a cluster without the application role.
-- Refuse conflicting custom policies instead of silently replacing them.
DO $$
DECLARE
    target regclass;
BEGIN
    FOREACH target IN ARRAY ARRAY['public.django_session'::regclass, 'public.postup_loginsession'::regclass]
    LOOP
        IF EXISTS (SELECT FROM pg_policy WHERE polrelid=target AND polname <> 'postup_sessions_v1') THEN
            RAISE EXCEPTION 'Review existing session policy before continuing';
        END IF;
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', target);
        EXECUTE format('DROP POLICY IF EXISTS postup_sessions_v1 ON %s', target);
        EXECUTE format('CREATE POLICY postup_sessions_v1 ON %s FOR ALL USING (current_user = %L) WITH CHECK (current_user = %L)',
                        target, 'postup_runtime', 'postup_runtime');
    END LOOP;
END $$;
GRANT USAGE ON SCHEMA public TO postup_runtime;
GRANT SELECT ON public.django_migrations, public.django_content_type, public.postup_vaultprobe TO postup_runtime;
GRANT SELECT, INSERT ON public.postup_accessevent, public.django_admin_log TO postup_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON
    public.django_session, public.auth_group, public.auth_group_permissions,
    public.postup_user, public.postup_user_groups, public.postup_user_user_permissions,
    public.postup_loginsession, public.postup_secondfactor, public.postup_ratebucket,
    public.postup_academicprofile, public.postup_achievement, public.postup_achievementevent,
    public.postup_achievementshare, public.postup_activerankingrule, public.postup_attachment,
    public.postup_attachmentcontent, public.postup_competition, public.postup_competitioncategory,
    public.postup_competitioncycle, public.postup_competitionstage, public.postup_membership,
    public.postup_opportunity, public.postup_rankingrule, public.postup_releaseapproval,
    public.postup_studygroup, public.postup_teamparticipation TO postup_runtime;
GRANT SELECT ON public.auth_permission TO postup_runtime;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO postup_runtime;
COMMIT;
