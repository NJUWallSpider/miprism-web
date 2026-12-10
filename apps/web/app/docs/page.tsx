import Link from "next/link";
import { Heading } from "@/components/common";

export const metadata = { title: "Docs" };

export default function Docs() {
  return <><Heading title="Get started">Run a benchmark locally, publish a frozen snapshot, and explore the results.</Heading>
    <div className="prose">
      <section><h2>Run and pack</h2>
        <p>Install the <a href="/downloads/miprism-0.2.0-py3-none-any.whl">Community Benchmarks Runner wheel</a> on Linux x86-64 with delegated cgroups v2. BenchExec measures wall time and resources.</p>
        <pre className="json"><code>{[
          "uv tool install 'miprism[highs,scip,publish] @ https://118.195.234.214/downloads/miprism-0.2.0-py3-none-any.whl'", "miprism doctor",
          "miprism run --suite smoke --solver highs --threads 1 --no-tui",
          "miprism pack --latest", "miprism validate /path/to/bundle.miprism-package",
        ].join("\n")}</code></pre>
        <p>When you choose a custom model path, give the group a public suite name. After approval, you can select it in the Benchmarks Suite filter. The bundle includes the name, model fingerprints and measurements. Original model files and local paths stay on your machine.</p>
        <pre className="json"><code>{"miprism run --instances ./models --suite-name 'Lab models' --solver highs --no-tui"}</code></pre>
      </section>
      <section id="publication"><h2>Publication terms · community-policy-v1</h2>
        <p>Contributions are invitation-only. By confirming a Bundle, you assert permission to share its measurement metadata and authorize publication under <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Choose an attribution name in your account or publish as Anonymous.</p>
        <p>Check the frozen plan, suite name, hardware details, native options and results before confirming. The public profile accepts HiGHS or SCIP runs on registered suites and named custom suites. Each Bundle enters review. You can withdraw a published snapshot from this service, and earlier recipients may retain copies under the license.</p>
        <p>MBP 1.2 can include L1 model characteristics and L2 solver events and resource samples. By submitting a public package, you authorize publication of the data selected in its frozen disclosure. Custom suites withhold these layers by default. Custom-suite contributors can opt in with <code>--public-features</code> and <code>--public-telemetry</code> at their first public pack.</p>
        <p>Use the CLI for resumable uploads, or create a portable file with <code>miprism pack --latest --archive</code> and import it in <Link href="/contribute">Contribute</Link>. Obtain a scoped publish token from <Link href="/account">Account</Link>.</p>
        <pre className="json"><code>{[
          "miprism login", "miprism publish --latest", "miprism publication status --latest",
        ].join("\n")}</code></pre>
        <p>Scripts use <code>MIPRISM_PUBLISH_TOKEN</code> and pass <code>--accept-policy community-policy-v1</code>. Uploads allow 10,000 tasks and 20,000 attempts. For MBP 1.2, the site limits indexes to 16 MiB and compressed blocks to 5 MiB, with at most 20,000 block references. The server advertises current total package limits. Browser imports allow portable ZIP files up to 64 MiB.</p>
      </section>
      <section><h2>Interpreting results</h2>
        <ul>
          <li>Primary shows the first attempt. Latest shows the latest publicly approved attempt. All includes public retries.</li>
          <li>Wall time and peak memory use BenchExec measurements. Threads show the requested count. Host RAM and memory limits appear separately.</li>
          <li>Canonical Gap uses the absolute difference between valid bounds divided by the absolute primal bound. Equal zero bounds yield zero. A zero primal bound with a nonzero dual yields infinity.</li>
          <li>The community relative target is 0.01%. Unknown or crossed bounds are displayed as unknown. Evidence is solver reported.</li>
        </ul>
      </section>
      <section><h2>Research data</h2>
        <p>Instance Profiles identify the reader, sampled populations and registry definitions. Run Profiles keep the actual clock, source, scope, precision and epoch visible. Coverage ends at the last supported observation. Download raw JSONL for exact records.</p>
        <p>Download a release from <Link href="/datasets">Datasets</Link> and join <code>benchmark_runs</code> to <code>run_profiles</code> on <code>public_id</code>. Select <code>is_default_public_profile</code> for one profile per run.</p>
        <pre className="json"><code>{`SELECT r.solver, r.wall_time_s, f."size.density"
FROM read_parquet('benchmark_runs.parquet') r
JOIN read_parquet('run_profiles.parquet') p USING (public_id)
JOIN read_parquet('model_features.parquet') f USING (feature_id)
WHERE r.attempt_no = 1 AND p.is_default_public_profile;`}</code></pre>
      </section>
      <section><h2>Data and protocol</h2>
        <p>A Bundle ID hashes the canonical manifest. A public download preserves each of the seven MBP files. A ZIP checksum also identifies the delivered archive bytes.</p>
        <p>Dataset files include a manifest, data dictionary, and source mapping. CSV and JSONL filtered exports include up to 10,000 rows. JSONL starts with selection metadata.</p>
        <div className="toolbar"><a href="/api/v1/docs">API reference</a><span aria-hidden="true">·</span>
          <a href="/api/v1/openapi.json">OpenAPI JSON</a><span aria-hidden="true">·</span>
          <a href="https://github.com/NJUWallSpider/miprism/blob/345e58187d73627c10af7bf577c1e8f1f019bdec/src/miprism/protocol/schemas/1.0/mbp.schema.json">MBP 1.0 schema</a></div>
      </section>
    </div>
  </>;
}
