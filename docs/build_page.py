#!/usr/bin/env python3
"""Build docs/index.html (GitHub Pages) from the demo repo, the recorded Savant answer and evidence/size-buckets.json.

The page is self-contained (no CDN, no network): the quote verifier runs in the visitor's browser on the
embedded demo files, with the same four statuses as sweep.py.
"""
from __future__ import annotations

import json
from html import escape as html_escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "demo"
OUT = ROOT / "docs" / "index.html"


def demo_payload() -> dict:
    repo = DEMO / "sample_repo"
    files = {p.relative_to(repo).as_posix(): p.read_text("utf-8") for p in sorted(repo.rglob("*.py"))}
    raw = json.loads((DEMO / "recorded_response.json").read_text("utf-8"))["choices"][0]["message"]["content"]
    return {"files": files, "answer": json.loads(raw)}


def bars(buckets: dict) -> str:
    """SVG bar chart: trusted findings per input-size bucket, with quote precision on top."""
    width, height, pad, gap = 640, 250, 40, 24
    rows = list(buckets.items())
    peak = max(r["trusted"] for _, r in rows)
    bw = (width - 2 * pad - gap * (len(rows) - 1)) / len(rows)
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Trusted findings by input size">']
    for i, (name, r) in enumerate(rows):
        h = (height - 90) * r["trusted"] / peak
        x = pad + i * (bw + gap)
        y = height - 40 - h
        tone = "var(--accent)" if name in ("1M-2M", ">2M") else "var(--muted-bar)"
        parts += [
            f'<rect x="{x:.0f}" y="{y:.0f}" width="{bw:.0f}" height="{h:.0f}" rx="6" fill="{tone}"/>',
            f'<text x="{x + bw / 2:.0f}" y="{y - 26:.0f}" class="v">{r["trusted"]:,}</text>',
            f'<text x="{x + bw / 2:.0f}" y="{y - 8:.0f}" class="p">{r["trusted_pct"]}% exact</text>',
            f'<text x="{x + bw / 2:.0f}" y="{height - 18:.0f}" class="l">{name} tokens</text>',
            f'<text x="{x + bw / 2:.0f}" y="{height - 2:.0f}" class="s">{r["jobs"]} requests · {r["input_tokens"] / 1e6:.0f}M</text>',
        ]
    parts.append("</svg>")
    return "".join(parts)


def ablation_html() -> str:
    """Paid ablation, 15 Dec 2026: one request vs 128K chunks on open repos (evidence/ablation-128k.json)."""
    data = json.loads((ROOT / "evidence" / "ablation-128k.json").read_text("utf-8"))
    runs = [r for r in data["runs"] if "span" in r and "rag" in r]
    rows = "".join(
        f"<tr><td>{html_escape(r['repo'].split(' ')[0])}</td><td>{r['span']['whole_links']}</td>"
        f"<td>{r['span']['of_whole_links_found_by_rag']}</td>"
        f"<td>{r['chunks']['trusted_cross_file']} ({r['chunks']['requests']} requests, {round(r['chunks']['seconds'] / 60)} min)</td>"
        f"<td>{round(r['whole']['seconds'] / 60)} min, ${r['whole']['cost_usd']:.3f}</td></tr>" for r in runs)
    links = sum(r["span"]["whole_links"] for r in runs)
    by_rag = sum(r["span"]["of_whole_links_found_by_rag"] for r in runs)
    return ("<p class=\"lead\">Paid ablation on open repos (0.35-0.5M tokens), same question and verifier. A 128K retrieval "
            f"reader (BM25 picks the files, one request) recovered <b>{by_rag} of {links}</b> cross-file defects the whole-repo "
            f"read verified ({round(100 * by_rag / links)}%). Asking every 128K chunk catches up on most of them, at 3-4 requests "
            "and 4-5x the time. Larger corpora were not part of this ablation.</p>"
            "<div class=\"card\"><table><tr><th>Repo</th><th>Cross-file defects, whole repo</th>"
            "<th>Of them found by 128K retrieval</th><th>Every chunk asked (cross-file)</th><th>Whole repo</th></tr>"
            f"{rows}</table></div>"
            "<p class=\"file\">Reproduce: <code>python ablate.py run</code> · data: <a href=\"https://github.com/"
            "iphoter-kolosov/savant-sweep/blob/main/evidence/ablation-128k.json\">evidence/ablation-128k.json</a></p>")


def main() -> None:
    buckets = json.loads((ROOT / "evidence" / "size-buckets.json").read_text("utf-8"))
    big = [buckets[k] for k in ("1M-2M", ">2M")]
    total_tokens = sum(r["input_tokens"] for r in buckets.values())
    big_tokens = sum(r["input_tokens"] for r in big)
    html = TEMPLATE
    for key, value in {
        "__DEMO__": json.dumps(demo_payload()),
        "__BARS__": bars(buckets),
        "__BIG_REQ__": str(sum(r["jobs"] for r in big)),
        "__BIG_FIND__": f'{sum(r["trusted"] for r in big):,}',
        "__ABLATION__": ablation_html(),
        "__BIG_SHARE__": f"{round(100 * big_tokens / total_tokens)}",
    }.items():
        html = html.replace(key, value)
    OUT.write_text(html, encoding="utf-8")
    print(OUT)


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Savant Sweep: whole-repo audit that ships fixes</title>
<meta name="description" content="One Savant request per repository, every cited quote verified against source. 2,737 verified quotes, 124+ production fixes.">
<style>
:root{--bg:#0d1117;--panel:#161b22;--line:#30363d;--text:#e6edf3;--dim:#8b949e;--accent:#f0b429;--muted-bar:#3b4452;--ok:#3fb950;--warn:#d29922;--bad:#f85149}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.55 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif}
main{max-width:1040px;margin:0 auto;padding:40px 20px 60px}a{color:var(--accent)}
.eyebrow{color:var(--dim);font-size:13px;letter-spacing:.08em;text-transform:uppercase}
h1{font-size:clamp(30px,5vw,48px);line-height:1.1;margin:8px 0 14px}h2{font-size:24px;margin:48px 0 8px}
.lead{font-size:18px;color:#c9d1d9;max-width:760px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:28px 0}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px}
.kpi b{display:block;font-size:30px;color:var(--accent)}.kpi span{color:var(--dim);font-size:14px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin-top:14px}
svg{width:100%;height:auto}svg text{fill:var(--text);text-anchor:middle;font-size:14px}svg .v{font-size:18px;font-weight:700}
svg .p{fill:var(--accent);font-size:12px}svg .l{font-size:13px}svg .s{fill:var(--dim);font-size:11px}
.replay{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.4fr);gap:14px}.replay>div{min-width:0}@media(max-width:760px){.replay{grid-template-columns:minmax(0,1fr)}}
.finding{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin-bottom:8px;cursor:pointer;background:#0f141a}
.finding.on{border-color:var(--accent)}.finding small{color:var(--dim)}
.badge{display:inline-block;font-size:12px;font-weight:700;border-radius:6px;padding:1px 8px;margin-right:6px}
.verified,.moved{background:#12361f;color:var(--ok)}.fuzzy{background:#3a2c0b;color:var(--warn)}.not_found{background:#3d1517;color:var(--bad)}
pre{margin:0;overflow:auto;font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;background:#0b0f14;border-radius:10px;padding:10px 0}
pre div{padding:0 12px;white-space:pre}pre div.hit{background:#3a300f}pre i{color:#6e7681;font-style:normal;display:inline-block;width:2.4em}
.file{color:var(--dim);font-size:13px;margin:0 0 6px}
table{border-collapse:collapse;width:100%;font-size:15px}td,th{border-bottom:1px solid var(--line);padding:8px 6px;text-align:left}th{color:var(--dim);font-weight:600}
.steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px}.steps div{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px;font-size:14px}
.steps b{display:block;color:var(--accent)}footer{color:var(--dim);font-size:13px;margin-top:40px}
</style></head><body><main>
<div class="eyebrow">#BuiltWithSavant · ContextMax 2026</div>
<h1>Savant Sweep: a whole-repo audit that ships fixes</h1>
<p class="lead">One Savant request per repository, up to ~3.3M tokens. Every quote the model cites is checked against the source file character by character, and an agent then re-checks each finding against the running code. 32 private production repositories, 18 hours unattended, at least 124 bugs fixed.</p>
<div class="kpis">
<div class="kpi"><b>124+</b><span>bugs fixed in production code, after a live re-check</span></div>
<div class="kpi"><b>2,737 / 2,885</b><span>cited quotes verified verbatim (95%)</span></div>
<div class="kpi"><b>184.7M</b><span>tokens read in 333 whole-repo requests</span></div>
<div class="kpi"><b>$0.15</b><span>per production fix at list price ($18.5 run)</span></div>
</div>

<h2>Long context is the point, and the run shows it</h2>
<p class="lead">__BIG_SHARE__% of all tokens went into __BIG_REQ__ single requests larger than 1M tokens. Those requests alone produced __BIG_FIND__ verified findings, and quote accuracy above 2M tokens (95.7%) stays close to 96.3% below 128K (the 1M-2M bucket dips to 89.9%). A 128K chunked reader cannot even open half of these corpora in one piece.</p>
<div class="card">__BARS__</div>
<p class="file">Reproduce: <code>python sweep.py evidence --work ./sweep-work</code> · data: <a href="https://github.com/iphoter-kolosov/savant-sweep/blob/main/evidence/size-buckets.json">evidence/size-buckets.json</a></p>
__ABLATION__

<h2>Replay: the verifier runs in your browser</h2>
<p class="lead">A recorded Savant answer on the demo shop. The double-credit bug needs two files at once: <code>webhooks.py</code> calls <code>mark_paid</code> on every delivery, and <code>orders.py</code> adds the amount. Click a finding: the page checks the quote against the file right now.</p>
<div class="card replay"><div id="list"></div><div><p class="file" id="fname"></p><pre id="code"></pre></div></div>

<h2>Did the findings matter? Live check against running code</h2>
<div class="card"><table>
<tr><th>Project (anonymized)</th><th>Real</th><th>False</th><th>Precision</th></tr>
<tr><td>A · price engine</td><td>54</td><td>4</td><td>93%</td></tr>
<tr><td>B · retail backend</td><td>80</td><td>18</td><td>82%</td></tr>
<tr><td>C · marketing site</td><td>47</td><td>95</td><td>33%</td></tr>
<tr><td>D · integration connector</td><td>≈49</td><td>1</td><td>≈98%</td></tr>
<tr><th>Total</th><th>≈230</th><th>118</th><th>66%</th></tr>
</table><p class="file">On code that moves money the sweep is precise. On a mostly static site it over-reports: of C's 95, only 10 were model errors; the rest were stale docs, an old copy and deliberate design.</p></div>

<h2>How it works</h2>
<div class="steps">
<div><b>plan</b>One snapshot per git repo. Secrets, keys, databases and data folders never leave the machine.</div>
<div><b>run</b>Parallel lanes, resumable queue, 429 back-off. A corpus that fails at full size is split into ≤400K parts.</div>
<div><b>verify</b>verified · moved · fuzzy · not_found. Only the first two reach the digest.</div>
<div><b>ship</b>Digest for humans, SARIF for GitHub code scanning, live re-check by the project's agent.</div>
</div>
<footer>MIT · one file, Python standard library · <a href="https://github.com/iphoter-kolosov/savant-sweep">github.com/iphoter-kolosov/savant-sweep</a></footer>
</main>
<script>
const DEMO = __DEMO__;
const MAX = 200;
const norm = s => s.toLowerCase().replace(/\s+/g, " ").trim();
function verify(f) {
  const lines = (DEMO.files[f.path] || "").split("\n"), raw = f.quote, q = raw.trim();
  if (!(f.path in DEMO.files) || !q || raw.length > MAX || raw.includes("\n")) return {status: "not_found", line: f.line};
  if (f.line >= 1 && f.line <= lines.length && lines[f.line - 1].includes(q)) return {status: "verified", line: f.line};
  const real = lines.findIndex(l => l.includes(q));
  if (real >= 0) return {status: "moved", line: real + 1};
  return {status: norm(lines.join("\n")).includes(norm(q)) ? "fuzzy" : "not_found", line: f.line};
}
const NOTE = {verified: "quote is on the cited line", moved: "quote found on another line, line corrected",
  fuzzy: "matches only after normalising spaces/case: dropped", not_found: "quote does not exist: hallucination, dropped"};
function show(i) {
  const f = DEMO.answer.findings[i], r = verify(f);
  document.querySelectorAll(".finding").forEach((el, j) => el.classList.toggle("on", j === i));
  document.getElementById("fname").textContent = f.path + " · cited line " + f.line + " → " + r.status;
  const code = document.getElementById("code"); code.textContent = "";
  (DEMO.files[f.path] || "").split("\n").forEach((t, j) => {
    const d = document.createElement("div"); if (j + 1 === r.line && r.status !== "not_found") d.className = "hit";
    const n = document.createElement("i"); n.textContent = j + 1; d.append(n, t); code.append(d);
  });
  const hit = code.querySelector(".hit"); if (hit) hit.scrollIntoView({block: "nearest"});
}
DEMO.answer.findings.forEach((f, i) => {
  const r = verify(f), el = document.createElement("div"); el.className = "finding";
  const b = document.createElement("span"); b.className = "badge " + r.status; b.textContent = r.status;
  const c = document.createElement("div"); c.textContent = f.claim;
  const s = document.createElement("small"); s.textContent = NOTE[r.status];
  el.append(b, c, s); el.onclick = () => show(i); document.getElementById("list").append(el);
});
show(1);
</script></body></html>
"""

if __name__ == "__main__":
    main()
