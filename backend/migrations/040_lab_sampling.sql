-- 每班两次落球的补测单：只预领封证完好、尚未领用的比赛罐，确认拆封后才转实验罐。
CREATE TABLE lab_sampling_requests (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_ref text NOT NULL UNIQUE,
    lot text NOT NULL REFERENCES ball_lots(code),
    shift_date date NOT NULL,
    design text NOT NULL CHECK (design IN ('can_variance','decay')),
    humidity_pct integer NOT NULL CHECK (humidity_pct BETWEEN 0 AND 100),
    target_open_minutes integer NOT NULL CHECK (target_open_minutes BETWEEN 0 AND 240),
    match_code text REFERENCES tournament_matches(code),
    uncertainty_note text NOT NULL CHECK (length(trim(uncertainty_note)) BETWEEN 8 AND 600),
    status text NOT NULL DEFAULT 'submitted'
        CHECK (status IN ('submitted','unsealed','recorded','cancelled')),
    created_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    -- 同一班次只允许一张活跃补测单，从而把每班落球次数限制在两次。
    CONSTRAINT one_active_request_per_shift EXCLUDE USING btree (shift_date WITH =)
        WHERE (status IN ('submitted','unsealed'))
);

CREATE TABLE lab_sampling_points (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id bigint NOT NULL REFERENCES lab_sampling_requests(id),
    point_number smallint NOT NULL CHECK (point_number IN (1, 2)),
    can_code text NOT NULL REFERENCES ball_cans(code),
    open_minutes integer NOT NULL CHECK (open_minutes BETWEEN 0 AND 240),
    humidity_pct integer NOT NULL CHECK (humidity_pct BETWEEN 0 AND 100),
    selection_note text NOT NULL CHECK (length(trim(selection_note)) BETWEEN 4 AND 300),
    observed_test_ref text REFERENCES bounce_observations(test_ref),
    UNIQUE (request_id, point_number),
    UNIQUE (request_id, can_code)
);

-- 在罐行上挂当前预领点：UNIQUE 列保证每只罐同时最多被一张活跃补测单预领，
-- 取消时清空，确认拆封转实验罐后也清空（此后该罐已是 lab_sample，不可能再被预领）。
ALTER TABLE ball_cans
    ADD COLUMN lab_reservation_id bigint REFERENCES lab_sampling_points(id),
    ADD CONSTRAINT one_lab_reservation_per_can UNIQUE (lab_reservation_id);

-- 封证用途：默认面向赛场领用；确认拆封转实验罐时改写为 lab_sampling，保留封证历史。
ALTER TABLE unopened_certificates
    ADD COLUMN intent text NOT NULL DEFAULT 'match_issue'
        CHECK (intent IN ('match_issue','lab_sampling'));

CREATE TABLE lab_can_conversions (
    can_code text PRIMARY KEY REFERENCES ball_cans(code),
    request_id bigint NOT NULL REFERENCES lab_sampling_requests(id),
    point_id bigint NOT NULL REFERENCES lab_sampling_points(id),
    factory_seal text NOT NULL,
    converted_by text NOT NULL REFERENCES users(username),
    converted_at timestamptz NOT NULL DEFAULT now()
);
