CREATE TABLE public.crm_change_log (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    site_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by character varying(128) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone,
    object_type character varying(64) NOT NULL,
    object_id uuid NOT NULL,
    action character varying(32) NOT NULL,
    before jsonb,
    after jsonb,
    field_meta jsonb DEFAULT '{}'::jsonb NOT NULL,
    actor character varying(128) NOT NULL,
    reason text,
    operation_id uuid
);
CREATE TABLE public.crm_opportunity (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    site_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by character varying(128) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone,
    name character varying(200) NOT NULL,
    owner_user_id uuid,
    stage character varying(32) DEFAULT 'discovery'::character varying NOT NULL,
    win_probability numeric(5,2),
    expected_first_year_amount_fen bigint,
    membership_tier character varying(64),
    space_type character varying(64),
    seats_needed integer,
    area_sqm numeric(12,2),
    expected_move_in_date date,
    expected_close_date date,
    lost_reason text,
    closed_at timestamp with time zone,
    force_reason text,
    merged_into_id uuid,
    CONSTRAINT ck_crm_opportunity_amount_non_negative CHECK (((expected_first_year_amount_fen IS NULL) OR (expected_first_year_amount_fen >= 0))),
    CONSTRAINT ck_crm_opportunity_merge_not_self CHECK (((merged_into_id IS NULL) OR (merged_into_id <> id))),
    CONSTRAINT ck_crm_opportunity_seats_non_negative CHECK (((seats_needed IS NULL) OR (seats_needed >= 0))),
    CONSTRAINT ck_crm_opportunity_stage CHECK (((stage)::text = ANY ((ARRAY['discovery'::character varying, 'proposal'::character varying, 'negotiation'::character varying, 'won'::character varying, 'lost'::character varying])::text[]))),
    CONSTRAINT ck_crm_opportunity_win_probability CHECK (((win_probability IS NULL) OR ((win_probability >= (0)::numeric) AND (win_probability <= (100)::numeric))))
);
ALTER TABLE ONLY public.crm_change_log
    ADD CONSTRAINT crm_change_log_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.crm_opportunity
    ADD CONSTRAINT crm_opportunity_pkey PRIMARY KEY (id);
CREATE INDEX ix_crm_change_log_object_time ON public.crm_change_log USING btree (org_id, object_type, object_id, created_at DESC, id DESC);
CREATE INDEX ix_crm_opportunity_org_created ON public.crm_opportunity USING btree (org_id, created_at);
CREATE INDEX ix_crm_opportunity_org_stage ON public.crm_opportunity USING btree (org_id, stage);
CREATE UNIQUE INDEX uq_crm_change_log_operation ON public.crm_change_log USING btree (org_id, operation_id, object_id) WHERE (operation_id IS NOT NULL);
ALTER TABLE ONLY public.crm_opportunity
    ADD CONSTRAINT crm_opportunity_merged_into_id_fkey FOREIGN KEY (merged_into_id) REFERENCES public.crm_opportunity(id);
