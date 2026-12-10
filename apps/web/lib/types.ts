export type SearchParams = Record<string, string | string[] | undefined>;
export type Gap = { kind: "finite"; value: number } | { kind: "unknown" | "pos_inf" | "neg_inf" };

export interface RunSummary {
  public_id: string;
  experiment_id: string;
  instance: { id: string; name: string };
  solver: { name: string; version: string | null };
  threads: number;
  cpu: string | null;
  ram_bytes: number | null;
  rows: number | null;
  cols: number | null;
  nnz: number | null;
  wall_time_s: number | null;
  peak_memory_bytes: number | null;
  published_at: string;
  status: string;
  gap: Gap;
  reported_target_met: boolean | null;
  task_id: number;
  attempt_no: number;
  profile_id?: string | null;
  feature_id?: string | null;
  feature_status?: string;
  coverage?: string;
  obs_profile?: string | null;
}

export interface RunPage {
  items: RunSummary[];
  next_cursor: string | null;
  previous_cursor: string | null;
  view: string;
  assessment_version: string;
}

export type Facets = Record<string, { value: string | number; count: number; label?: string }[]>;

export interface CustomSuite {
  name: string;
  manifest_digest: string;
}

export interface Assessment {
  version: string;
  target: { relative: string | null; absolute: string | null };
  gap: Gap;
  absolute_gap: Gap;
  reported_target_met: boolean | null;
  evidence: string | null;
  flags: string[];
  research_exclusions: string[];
}

export type Document = Record<string, unknown>;
export interface Configuration {
  config_id: string;
  solver: { name: string; version: string; build_id: string | null };
  request: Record<string, unknown>;
  native_overrides: Record<string, unknown>;
}

export interface RunDetail extends RunSummary {
  run: {
    run_id: string;
    actual: Document;
    execution: Document;
    measurement: { wall_time_s: number | null; cpu_time_s: number | null; peak_memory_bytes: number | null };
    result: Document | null;
    model_observation: Document | null;
    started_at: string;
    finished_at: string | null;
    finalized_at: string;
    missing_reasons?: Document;
  };
  instance_payload: Document;
  configuration: Configuration;
  task: { task_id: number; instance_id: string; config_id: string; repetition: number };
  environment: Document;
  assessment: Assessment;
  history: RunSummary[];
}

export interface PageResult<T> { items: T[]; has_more: boolean }

export interface Experiment {
  id: string;
  experiment: {
    experiment_id: string;
    label: string | null;
    created_at: string;
    producer: { name: string; version: string };
    custom_suite?: CustomSuite;
  };
  planned: number;
  attempted: number;
  pending: number;
  attempts: number;
  returned: number;
  target_met: number;
  retries: number;
  first_published: string;
  last_published: string;
}

export interface ExperimentDetail extends Experiment {
  snapshots: { bundle_id: string; published_at: string; attribution: string; runs: number; sha256: string; protocol_version?: string }[];
  configurations: Configuration[];
  environments: Document[];
  outcomes: Record<string, number>;
  feature_coverage: Record<string, number>;
  profile_coverage: Record<string, number>;
  planned_instances: number;
}

export interface Task {
  task: RunDetail["task"];
  name: string;
  configuration: Configuration;
  attempts: Pick<RunSummary, "public_id" | "status" | "attempt_no">[];
}

export interface Instance {
  id: string;
  name: string;
  uncompressed_bytes: number | null;
  runs: number;
  suites: string[];
  evidence?: string;
  feature_statuses?: string[];
}

export interface InstanceDetail extends Instance {
  catalog: { suite: string; label: string; version: number; manifest_digest: string; name: string; source: string }[];
  model_observations: { solver: string; observation: Document; runs: number }[];
}

export interface Dataset {
  version: string;
  generated_at: string;
  protocol_version: string;
  protocol_versions?: string[];
  assessment_version: string;
  license: string;
  counts: Record<string, number>;
  files: Record<string, string>;
  archive_sha256: string;
  withdrawn_at: string | null;
  format?: string;
}

export interface Account {
  account_id: string;
  github_login: string;
  github_id: number;
  can_contribute: boolean;
  admin: boolean;
  csrf_token: string;
  attribution: string | null;
}

export interface Receipt {
  receipt_id: string;
  bundle_id: string;
  label: string | null;
  custom_suite?: CustomSuite | null;
  received_at: string;
  published_at: string | null;
  publication_state: string;
  accepted: { tasks: number; runs: number; environments: number };
  experiment_url: string | null;
  attribution: string;
  protocol_version?: string;
  package_summary?: {
    disclosure: { features: boolean; telemetry: boolean };
    features: Record<string, number>;
    coverage: Record<string, number>;
    outcomes: Record<string, number>;
    index_bytes: number;
    blob_bytes?: number;
    expanded_bytes: number;
    blobs: number;
    sources: string[];
    scopes: string[];
    observation_plan: Document;
  } | null;
}
