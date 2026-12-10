# MBP publication contract

The protocol implementation and catalog are pinned in contracts/runner.ref.
The protocol wheel includes all three JSON Schemas, both registries and two
private conformance archives.

MBP 1.0 remains the format for registered suites. MBP 1.1 carries a named
custom suite in the immutable experiment object. The suite manifest digest
hashes the normalized name and the sorted list of fingerprints and uncompressed
sizes. Custom suite IDs derive from this digest, so the same display name can
identify separate groups with different models. Suite and instance membership
become public when a snapshot is approved and remain public while at least one
approved snapshot authorizes them. Custom model files and paths remain local.

## HTTP interface

- GET /api/v1/policy returns the consent version, license and upload limits.
- GET /api/v1/auth/me verifies a scoped bearer token and returns the caller's
  opaque account ID, consent version and terms URL.
- POST /api/v1/bundles accepts application/zip, Authorization Bearer,
  Idempotency-Key set to the Bundle ID, and Miprism-Consent-Version. A fresh receipt
  returns 201. A validated retransmission by the same account returns 200.
- GET /api/v1/bundles/{bundle_id} returns the authenticated caller's receipt.
  A receipt contains the client experiment UUID, received timestamp, snapshot
  counts, state and the same-origin public URL after approval.
- GET /api/v1/bundles/{bundle_id}/download serves the reviewed public MBP
  archive while an active approval exists. The seven MBP files match the
  original bytes. ZIP container metadata is stripped and X-Archive-SHA256
  identifies the downloaded archive bytes.

A confirmed website preview and the CLI endpoint use the same transaction.
Plan digests cover the four immutable manifest entries. Object IDs and attempt
numbers are compared before accepting new immutable records. Per-receipt
membership controls visibility. Identical observations use a shared public Run
ID across accounts, whereas independent repeats carry their own Run IDs.

## Public reads and exports

Run list, filtered exports and displayed statuses are based on publicly
authorized attempts. Primary is attempt 1, latest is the last visible attempt
of each contributor's planned Task, and all includes visible retries. These
views are applied before filters and observations are deduplicated. Signed
cursors bind the query and the publication cutoff. Withdrawals affect subsequent
reads. Registered catalog identities are independent of solver observations.

CSV and JSONL are capped at 10,000 filtered rows. CSV contains UTC generation
time and filter metadata alongside each row, and JSONL has a metadata header.
Release ZIPs contain JSONL, equivalent Parquet tables, MBP schema, a data
dictionary, provenance, and a manifest of file digests. Withdrawal leaves a
version record and retires downloads of an affected release. Raw uploaded
archives, OAuth identities and credentials are held in protected storage.

## MBP 1.2 transport and research reads

Discover upload budgets at GET /api/v1/bundles/capabilities. POST the standard
index ZIP to /api/v1/bundles/sessions, PUT each requested Zstandard file to
/api/v1/bundles/sessions/{upload_id}/blobs/{sha256}, and POST an empty JSON
object to /api/v1/bundles/sessions/{upload_id}/commit. Send the publish token,
Bundle ID and consent version on each mutation. The commit is synchronous.
The authenticated GET receipt supports retry after an interrupted response.

An isolated account can resume its own sessions and reuse blocks from its own
receipts. Sessions have a 24-hour sliding deadline and a maximum life of seven
days. The service caps active sessions at three per account and index references
at 20,000. The account upload page also accepts a portable MBP 1.2 ZIP up to
64 MiB, previews the frozen disclosure and uses the same commit transaction.

Profile and feature reads are scoped to reviewed receipt members. Use
/api/v1/observability/runs and /api/v1/observability/facets for enhanced
search. Profile series and events use nanosecond windows and preserve distinct
sources, precision, clocks and epochs. Download raw JSONL or the original
portable MBP for exact records. Derived assessments use the registered
quality-v2 and gap-v1 rules.

New fixed releases include typed columns in benchmark_runs, primary_runs,
run_profiles, model_features, feature_distributions, phase_statistics, tasks
and provenance. Event Parquet is partitioned by stream and registry digest.
Join by public_id, profile_id and feature_id as documented in each release.
Raw sources and registries provide the original units and evidence boundaries.
