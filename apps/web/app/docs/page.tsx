import Link from "next/link";
import { Heading } from "@/components/common";

export const metadata = { title: "Docs" };

export default function Docs() {
  return <><Heading title="Get started">Run a benchmark locally, publish a frozen snapshot, and explore the results.</Heading>
    <div className="prose">
      <section><h2>Run and pack</h2>
        <p>Install the <a href="https://118.195.234.214/downloads/miprism-0.1.2-py3-none-any.whl">Community Benchmarks Runner wheel</a> on Linux x86-64 with delegated cgroups v2. BenchExec records CPU affinity, wall time, and memory.</p>
        <pre className="json"><code>{[
          "uv tool install 'miprism[highs,publish] @ https://118.195.234.214/downloads/miprism-0.1.2-py3-none-any.whl'", "miprism doctor",
          "miprism run --suite smoke --solver highs --threads 1 --no-tui",
          "miprism pack --latest", "miprism validate /path/to/bundle.miprism.zip",
        ].join("\n")}</code></pre>
        <p>When you choose a custom model path, give the group a public suite name. After approval, you can select it in the Benchmarks Suite filter. The bundle includes the name, model fingerprints and measurements. Original model files and local paths stay on your machine.</p>
        <pre className="json"><code>{"miprism run --instances ./models --suite-name 'Lab models' --solver highs --no-tui"}</code></pre>
      </section>
      <section id="publication"><h2>Publication terms · community-policy-v1</h2>
        <p>Contributions are invitation-only. By confirming a Bundle, you assert permission to share its measurement metadata and authorize publication under <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Choose an attribution name in your account or publish as Anonymous.</p>
        <p>Check the frozen plan, suite name, hardware details, native options and results before confirming. The public profile accepts HiGHS or SCIP runs on registered suites and named custom suites. Each Bundle enters review. You can withdraw a published snapshot from this service, and earlier recipients may retain copies under the license.</p>
        <p>Upload a public MBP ZIP in <Link href="/contribute">Contribute</Link>, or create a scoped publish token from <Link href="/account">Account</Link> and authenticate the CLI.</p>
        <pre className="json"><code>{[
          "miprism login", "miprism publish --latest", "miprism publication status --latest",
        ].join("\n")}</code></pre>
        <p>Scripts use <code>MIPRISM_PUBLISH_TOKEN</code> and explicitly pass <code>--accept-policy community-policy-v1</code>. Publication limits are 16 MiB compressed, 64 MiB expanded, 10,000 tasks and 20,000 attempts.</p>
      </section>
      <section><h2>Interpreting results</h2>
        <ul>
          <li>Primary shows the first attempt. Latest shows the latest publicly approved attempt. All includes public retries.</li>
          <li>Wall time and peak memory use BenchExec measurements. Threads show the requested count. Host RAM and memory limits appear separately.</li>
          <li>Canonical Gap uses the absolute difference between valid bounds divided by the absolute primal bound. Equal zero bounds yield zero. A zero primal bound with a nonzero dual yields infinity.</li>
          <li>The community relative target is 0.01%. Unknown or crossed bounds are displayed as unknown. Evidence is solver reported.</li>
        </ul>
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
