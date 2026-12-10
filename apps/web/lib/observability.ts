import type { Document, RunDetail } from "./types";

export type Scalar = string | number | boolean | null;
export type Extended = { kind: "finite"; value: number } | { kind: "unknown" | "pos_inf" | "neg_inf" };
export type MetricValue = Scalar | Extended;
export type Point = [time: number, sequence: number, value: MetricValue];
export type Stream = "phases" | "progress" | "resources";

export interface Provenance {
  experiment_id: string;
  receipt_id: string;
  bundle_id: string;
  attribution: string;
  published_at: string;
}

export interface Reader { name: string; version: string; binding_version: string; build_id: string }
export interface FeatureItem {
  feature_id: string;
  instance_id: string;
  status: string;
  spec: string;
  registry_digest: string;
  reader: Reader;
  config_id: string;
  extracted_at: string;
  provenance: Provenance;
}

export interface Histogram { edges: number[]; counts: number[]; overflow: number }
export interface FeatureDetail extends FeatureItem {
  artifact: FeatureItem & {
    features: Record<string, Scalar>;
    distributions: Record<string, Histogram>;
    missing_reasons: Record<string, string>;
    approximation: Record<string, {method: string; approximate: boolean; sample_count: number; total_count: number}>;
    measurement: { wall_time_s: number | null; cpu_time_s: number | null; peak_memory_bytes: number | null };
    reason: string | null;
  };
  sources: Provenance[];
}

export interface FeatureRegistry {
  id: string;
  fields: Record<string, { type: string; unit: string; population: string }>;
  variable_type_order: string[];
  constraint_label_order: string[];
  primary_precedence: string[];
}

export interface Capability {
  solver: string; solver_version: string; binding: string; build_id: string;
  binding_version: string; threads: number; mode: string; adapter: string;
}

export interface ProfileItem {
  profile_id: string;
  public_id: string;
  run_id: string;
  instance_id: string;
  feature_id: string | null;
  feature_status: string;
  profile: string;
  coverage: string;
  coverage_reason: string | null;
  registry_digest: string;
  capability: Capability | null;
  quality: Document | null;
  provenance: Provenance;
  source_count: number;
}

export interface StreamInfo {
  kind: Stream;
  sources: string[];
  clock: string;
  records: number;
  observed_count: number;
  coalesced_count: number;
  dropped_count: number;
  skipped_count: number;
  truncated: boolean;
  coverage_end_elapsed_ns: number | null;
}

export interface Phase {
  phase: string; epoch: number; span_id: number | null; scope: string; source: string;
  start_elapsed_ns: number | null; end_elapsed_ns: number | null; duration_s: number | null;
  boundary_quality: string; metrics: Record<string, MetricValue>; missing_reasons: Record<string, string>;
}

export interface ProfileDetail extends ProfileItem {
  run: RunDetail;
  observation_plan: Document;
  observation: {
    clock: string;
    solve_start_elapsed_ns: number | null;
    streams: StreamInfo[];
    phase_summaries: Phase[];
    final_statistics: {source: string; scope: string; metrics: Record<string, MetricValue>}[];
    missing_reasons: Record<string, string>;
  };
}

export interface EvidenceSeries {
  metric: string; source: string; scope: string; precision: string; epoch: number; clock: string;
  objective_space: string | null; points: Point[]; observed_records: number;
  returned_points: number; downsampled: boolean; omitted_points: number;
}

export interface SeriesResult { series: EvidenceSeries[]; warnings: string[]; coverage_end_elapsed_ns: number | null }
export interface EvidenceEvent {
  seq: number; elapsed_ns: number; event: string; phase: string; epoch: number; source: string;
  scope: string; precision: string; metrics: Record<string, MetricValue>;
}
export interface EventPage { items: EvidenceEvent[]; next_seq: number | null }

export const SECOND = 1e9;
export const profilePath = (run: string, profile: string) => "/runs/" + run + "/profiles/" + profile;
export const featurePath = (instance: string, feature: string) =>
  "/instances/" + encodeURIComponent(instance) + "/features/" + encodeURIComponent(feature);

export function coverageName(value: string) {
  return ({ complete: "Complete", partial: "Partial", unavailable: "Unavailable", off: "Off",
    not_collected: "Off", withheld: "Withheld", legacy: "Legacy", failed: "Failed",
    unsupported: "Unsupported" } as Record<string, string>)[value] ?? value;
}

export function finite(value: MetricValue): number | null {
  if (typeof value === "number") return value;
  return value && typeof value === "object" && value.kind === "finite" ? value.value : null;
}

export function valueText(value: MetricValue) {
  if (value == null) return "—";
  if (typeof value === "object" && value.kind !== "finite") {
    return ({unknown: "Unknown", pos_inf: "∞", neg_inf: "−∞"})[value.kind];
  }
  const raw = finite(value);
  return raw == null ? String(value) : raw.toLocaleString("en", { maximumSignificantDigits: 8 });
}

export async function readEvidence<T>(path: string, signal: AbortSignal): Promise<T> {
  const answer = await fetch("/api/v1" + path, { cache: "no-store", signal });
  if (!answer.ok) {
    const problem = await answer.json().catch(() => null);
    throw new Error(problem?.error?.message || "Unable to load the selected observations.");
  }
  return answer.json() as Promise<T>;
}
