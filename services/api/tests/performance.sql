\set ON_ERROR_STOP on
\if :{?attempts}
\else
    \set attempts 10
\endif
DO $$
BEGIN
    IF current_database() NOT LIKE 'miprism_perf%' THEN
        RAISE EXCEPTION 'Use an isolated miprism_perf database';
    END IF;
END $$;

INSERT INTO accounts (id, github_id, login, invited, admin)
VALUES ('11111111-1111-4111-8111-111111111111', 9000000001, 'performance-fixture', true, false);

CREATE TEMP TABLE perf_experiments AS
SELECT n, gen_random_uuid() AS id, gen_random_uuid() AS env FROM generate_series(1, 500) n;
CREATE UNIQUE INDEX ON perf_experiments (n);
INSERT INTO experiments (id, owner_id, client_id, plan_digest, jcs, payload)
SELECT id, '11111111-1111-4111-8111-111111111111', gen_random_uuid(), 'fixture', '{}'::bytea,
       jsonb_build_object('label', 'Performance fixture ' || n, 'task_count', 200)
FROM perf_experiments;
INSERT INTO environments
SELECT id, env, '{}'::bytea, jsonb_build_object('cpu_model', 'Fixture CPU ' || (n % 32))
FROM perf_experiments;

CREATE TEMP TABLE perf_models AS
SELECT row_number() OVER (ORDER BY name, id) AS n, id, name FROM catalog_instances
WHERE EXISTS (SELECT 1 FROM catalog_entries e WHERE e.instance_id = id AND e.suite = 'miplib2017-v2');
CREATE UNIQUE INDEX ON perf_models (n);
INSERT INTO configurations (id, jcs, payload)
SELECT 'fixture-' || n, '{}'::bytea, jsonb_build_object(
    'solver', jsonb_build_object('name', CASE WHEN n % 3 = 0 THEN 'scip' ELSE 'highs' END),
    'request', jsonb_build_object('threads', 1 + (n % 8), 'seed', n % 4)
) FROM generate_series(0, 23) n;

CREATE TEMP TABLE perf_tasks AS
SELECT e.id AS experiment_id, e.env, e.n AS experiment_no, t.n AS task_id, i.id AS model, i.name,
       (e.n + t.n) % 24 AS config
FROM perf_experiments e CROSS JOIN generate_series(1, 200) t(n)
JOIN perf_models i ON i.n = ((t.n + 7 * e.n) % 240) + 1;
INSERT INTO experiment_instances
SELECT experiment_id, model, '{}'::bytea, jsonb_build_object('name', name) FROM perf_tasks;
INSERT INTO tasks
SELECT experiment_id, task_id, model, 'fixture-' || config, 1, '{}'::bytea,
       jsonb_build_object('task_id', task_id, 'instance_id', model, 'config_id', 'fixture-' || config)
FROM perf_tasks;

CREATE TEMP TABLE perf_runs AS
SELECT t.*, a.n AS attempt_no, gen_random_uuid() AS run_id, gen_random_uuid() AS obs,
       ((t.experiment_no * 43 + t.task_id * 11 + a.n * 13) % 10000)::float8 / 50 AS wall
FROM perf_tasks t CROSS JOIN generate_series(1, :attempts) a(n);
INSERT INTO observations
SELECT obs, obs::text, statement_timestamp() - (task_id * interval '2 minutes')
FROM perf_runs;
INSERT INTO assessments
SELECT obs, 'gap-v1', '0.0001', '{"version":"gap-v1","gap":{"kind":"finite","value":0.00001}}'::jsonb
FROM perf_runs;
INSERT INTO runs
SELECT experiment_id, run_id, task_id, attempt_no, env, obs, '{}'::bytea,
       '{"execution":{"outcome":"returned"}}'::jsonb
FROM perf_runs;
INSERT INTO public_rows (
    experiment_id, run_id, observation_id, task_id, attempt_no, source_count, activated_at, published_at,
    instance_id, instance_name, solver, solver_version, cpu, ram_bytes, threads, rows, cols, nnz, wall,
    peak_bytes, status, seed, config_id, time_limit, wall_limit, memory_limit, target_gap, container,
    target_met, gap_kind, gap_value
)
SELECT experiment_id, run_id, perf.obs, task_id, attempt_no, 1, statement_timestamp() - interval '5 seconds',
       o.first_published_at, model, name, CASE WHEN config % 3 = 0 THEN 'scip' ELSE 'highs' END,
       CASE WHEN config % 3 = 0 THEN '10.0.2' ELSE '1.16.1' END,
       'Fixture CPU ' || (experiment_no % 32), (64 + (experiment_no % 16) * 8) * 1073741824::bigint,
       1 + config % 8, 100 + task_id * 3, 90 + task_id * 4, 125 + task_id * 100, wall,
       (task_id + attempt_no) * 2097152::bigint,
       CASE WHEN (task_id + attempt_no) % 10 = 0 THEN 'time_limit' ELSE 'optimal' END,
       config % 4, 'fixture-' || config, 600, 630, 8589934592, 0.0001, false,
       (task_id + attempt_no) % 10 <> 0, 'finite', 0.00001
FROM perf_runs perf JOIN observations o ON o.id = perf.obs;
UPDATE public_summary SET published_runs = (SELECT count(*) FROM perf_runs), experiments = 500,
    instances = (SELECT count(*) FROM perf_models), cpus = 32;
ANALYZE;
SELECT count(*) AS projected_runs FROM public_rows;
