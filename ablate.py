#!/usr/bin/env python3
"""Does the long window matter? Same repo, same question, same verifier: one whole-repo request vs 128K chunks.

  python ablate.py run --repo <dir> --question "..." --out <dir> [--chunk-tokens 128000] [--dry]
  python ablate.py table <ablation.json>...

Chunk mode is what a 128K reader (most RAG/chunked agents) can do: every chunk is asked the same question,
findings are verified against that chunk's own text, then merged and de-duplicated. A finding that needs two
files in different chunks is out of its reach by construction; the numbers show how often that matters.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time as clock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sweep

RETRIES = 3
RETRY_PAUSE_S = 120  # the API rate limit is per minute of tokens; give it two clean minutes
PRICE_PER_M_INPUT = 0.10  # USD per 1M input tokens, SubQ Savant API list price after the free window (14.12.2026)


def file_tokens(name: str, lines: list[str]) -> int:
    """Estimated tokens one file adds to a pack — same formatting as sweep.build_pack."""
    chars = len(f"===== FILE: {name} =====\n") + sum(len(f"{n}| {line}\n") for n, line in enumerate(lines, 1))
    return math.ceil(chars / sweep.CHARS_PER_TOKEN)


def repo_files(repo: Path) -> list[tuple[str, list[str]]]:
    out: list[tuple[str, list[str]]] = []
    for path in sweep.candidates(repo):
        lines = sweep.read_lines(path)
        if lines is not None:
            out.append((os.path.relpath(path, repo), lines))
    return out


def pack_chunks(files: list[tuple[str, list[str]]], question: str, cap: int) -> list[list[tuple[str, list[str]]]]:
    """Greedy packing in repo order; every file lands in exactly one chunk. An oversized file is cut to fit."""
    overhead = math.ceil((len(sweep.SYSTEM) + len(f"Question: {question}\n\n")) / sweep.CHARS_PER_TOKEN)
    budget = cap - overhead
    if budget < 1:
        raise ValueError("chunk budget is smaller than the question and system prompt")
    chunks: list[list[tuple[str, list[str]]]] = [[]]
    used = 0
    for name, lines in files:
        size = file_tokens(name, lines)
        if size > budget:  # cut from the end until it fits on its own
            keep = len(lines)
            while keep > 1 and file_tokens(name, lines[:keep]) > budget:
                keep = keep * 9 // 10
            lines, size = lines[:keep], file_tokens(name, lines[:keep])
        if chunks[-1] and used + size > budget:
            chunks.append([])
            used = 0
        chunks[-1].append((name, lines))
        used += size
    return [c for c in chunks if c]


def prompt_for(question: str, files: list[tuple[str, list[str]]]) -> tuple[str, dict[str, list[str]], int]:
    parts = [f"Question: {question}\n\n"]
    for name, lines in files:
        parts.append(f"===== FILE: {name} =====\n")
        parts.extend(f"{n}| {line}\n" for n, line in enumerate(lines, 1))
    text = "".join(parts)
    return text, dict(files), math.ceil((len(sweep.SYSTEM) + len(text)) / sweep.CHARS_PER_TOKEN)


def dedupe(findings: list[dict]) -> list[dict]:
    seen: set[tuple[str, str]] = set()
    out = []
    for f in findings:
        k = (str(f.get("path", "")), sweep.normalize(str(f.get("quote", ""))))
        if k not in seen:
            seen.add(k)
            out.append(f)
    return out


def unseen_cross_file(finding: dict, seen: set[str]) -> bool:
    """the claim names another file that was not in the same request — a link the model could not have read."""
    own = Path(str(finding.get("path", ""))).name
    named = {Path(p).name for p in sweep.SOURCE_PATH_RX.findall(str(finding.get("claim", "")))} - {own, ""}
    return bool(named) and not (named & seen)


def metrics(findings: list[dict], requests: int, tokens: int, seconds: float) -> dict:
    trusted = [f for f in findings if f.get("status") in sweep.TRUSTED]
    unseen = sum(bool(f.get("_unseen")) for f in trusted)
    for f in findings:
        f.pop("_unseen", None)
    return {"requests": requests, "input_tokens": tokens, "seconds": round(seconds, 1), "findings": len(findings),
            "trusted": len(trusted), "trusted_pct": round(100 * len(trusted) / len(findings), 1) if findings else None,
            "trusted_cross_file": sum(sweep.names_other_file(f) for f in trusted),
            "cross_file_unseen": unseen,
            "cost_usd": round(tokens / 1e6 * PRICE_PER_M_INPUT, 4)}


def run_mode(packs: list[list[tuple[str, list[str]]]], question: str, key: str, out: Path, ask=sweep.ask,
             workers: int = 1) -> dict:
    """Ask every pack (in parallel up to `workers`; well under the API's 250 requests/minute), verify each against its
    own text, merge and de-duplicate."""
    out.mkdir(parents=True, exist_ok=True)
    started = clock.monotonic()

    def one(i: int) -> tuple[list[dict], int]:
        prompt, sources, est = prompt_for(question, packs[i])
        saved = out / f"answer-{i:02d}.raw.md"
        if saved.exists():  # resume: a paid answer is re-verified, not bought again
            raw, usage = saved.read_text(encoding="utf-8"), {}
        else:
            for attempt in range(1, RETRIES + 1):
                try:
                    raw, usage = ask(prompt, key)
                    break
                except sweep.APIError as e:  # dropped stream or a 429 streak: transient; after RETRIES the run fails loudly
                    print(f"request {i} failed ({e}); attempt {attempt}/{RETRIES}", file=sys.stderr)
                    if attempt == RETRIES:
                        raise
                    clock.sleep(RETRY_PAUSE_S)
            saved.write_text(raw, encoding="utf-8")
        names = {Path(n).name for n in sources}
        found = sweep.verify(sweep.extract_answer(raw)["findings"], sources)
        for f in found:
            f["_unseen"] = unseen_cross_file(f, names)
        return found, (usage or {}).get("prompt_tokens") or est

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = list(pool.map(one, range(len(packs))))
    found = dedupe([f for fs, _ in results for f in fs])
    (out / "findings.json").write_text(json.dumps(found, indent=1), encoding="utf-8")
    return metrics(found, len(packs), sum(t for _, t in results), clock.monotonic() - started)


def read_env_key(path: Path) -> str:
    """SUBQ_API_KEY from a KEY=VALUE file; the value is never printed."""
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name.strip().removeprefix("export ").strip() == "SUBQ_API_KEY":
            return value.strip().strip("'\"")
    return ""


def cmd_run(a) -> int:
    repo = Path(a.repo).resolve()
    files = repo_files(repo)
    if not files:
        print(f"no usable text files in {repo}", file=sys.stderr)
        return 2
    whole = [files]
    chunks = pack_chunks(files, a.question, a.chunk_tokens)
    whole_est = prompt_for(a.question, files)[2]
    if whole_est > sweep.CORPUS_CAP_TOKENS:
        print(f"{repo.name}: {whole_est} tokens is over one request ({sweep.CORPUS_CAP_TOKENS})", file=sys.stderr)
        return 2
    print(f"{repo.name}: {len(files)} files, whole ≈{whole_est} tokens in 1 request; "
          f"chunks: {len(chunks)} × ≤{a.chunk_tokens}")
    if a.dry:
        return 0
    key = os.environ.get("SUBQ_API_KEY", "").strip()
    if not key and a.env_file:
        key = read_env_key(Path(a.env_file))
    if not key:
        print("SUBQ_API_KEY is not set (environment or --env-file).", file=sys.stderr)
        return 2
    out = Path(a.out)
    res = {"repo": a.label or repo.name, "question": a.question, "chunk_tokens": a.chunk_tokens, "files": len(files),
           }
    with ThreadPoolExecutor(max_workers=2) as pool:  # both modes at once: the comparison is per-mode, not shared
        jobs = {"whole": pool.submit(run_mode, whole, a.question, key, out / "whole"),
                "chunks": pool.submit(run_mode, chunks, a.question, key, out / "chunks", workers=a.workers)}
        res.update({mode: job.result() for mode, job in jobs.items()})
    w, c = res["whole"], res["chunks"]
    res["delta"] = {k: round(w[k] - c[k], 4) for k in ("trusted", "trusted_cross_file", "cost_usd")}
    (out / "ablation.json").write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(table([res]))
    return 0


WORD_RX = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def bm25_pick(files: list[tuple[str, list[str]]], question: str, cap: int, k1: float = 1.2, b: float = 0.75) -> list[tuple[str, list[str]]]:
    """What a 128K retrieval reader sends: files ranked by BM25 against the question, taken until the budget is full."""
    docs = [(name, lines, [w.lower() for w in WORD_RX.findall(name + " " + " ".join(lines))]) for name, lines in files]
    avg = sum(len(d[2]) for d in docs) / max(len(docs), 1)
    terms = {w.lower() for w in WORD_RX.findall(question)}
    df = {t: sum(t in set(d[2]) for d in docs) for t in terms}
    n = len(docs)

    def score(words: list[str]) -> float:
        total = 0.0
        for t in terms:
            tf = words.count(t)
            if tf:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                total += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(words) / avg))
        return total
    ranked = sorted(docs, key=lambda d: score(d[2]), reverse=True)
    overhead = math.ceil((len(sweep.SYSTEM) + len(f"Question: {question}\n\n")) / sweep.CHARS_PER_TOKEN)
    picked, used = [], overhead
    for name, lines, _ in ranked:
        size = file_tokens(name, lines)
        if used + size <= cap:
            picked.append((name, lines))
            used += size
    return picked


def cmd_rag(a) -> int:
    path = Path(a.out) / "ablation.json"
    res = json.loads(path.read_text("utf-8"))
    files = repo_files(Path(a.repo).resolve())
    picked = bm25_pick(files, res["question"], res["chunk_tokens"])
    key = os.environ.get("SUBQ_API_KEY", "").strip() or (read_env_key(Path(a.env_file)) if a.env_file else "")
    if not key:
        print("SUBQ_API_KEY is not set (environment or --env-file).", file=sys.stderr)
        return 2
    res["rag"] = run_mode([picked], res["question"], key, Path(a.out) / "rag")
    res["rag"]["files_read"] = f"{len(picked)} of {len(files)}"
    path.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(res["rag"]))
    return 0


def span_links(repo: Path, question: str, chunk_tokens: int, out: Path) -> dict:
    """Cross-file links the whole-repo read verified whose two files land in different 128K chunks: a chunked reader
    never holds both halves in one request. Also: how many of those the chunked run reported anyway."""
    files = repo_files(repo)
    where = {n: i for i, c in enumerate(pack_chunks(files, question, chunk_tokens)) for n, _ in c}
    by_name: dict[str, set[int]] = {}
    for n, i in where.items():
        by_name.setdefault(Path(n).name, set()).add(i)

    def trusted(mode: str) -> list[dict]:
        return [f for f in json.loads((out / mode / "findings.json").read_text("utf-8")) if f.get("status") in sweep.TRUSTED]

    def spot(f: dict) -> tuple[str, int]:
        return str(f.get("path", "")), int(f.get("line") or 0) // 10
    spanning = []
    for f in trusted("whole"):
        others = {Path(p).name for p in sweep.SOURCE_PATH_RX.findall(str(f.get("claim", "")))} - {Path(str(f.get("path"))).name}
        other_chunks = set().union(*(by_name.get(o, set()) for o in others)) if others else set()
        if other_chunks and where.get(str(f.get("path"))) not in other_chunks:
            spanning.append(f)
    chunk_spots = {spot(f) for f in trusted("chunks")}
    links = [f for f in trusted("whole") if sweep.names_other_file(f)]
    extra = {}
    if (out / "rag" / "findings.json").exists():
        rag_spots = {spot(f) for f in trusted("rag")}
        extra = {"whole_links": len(links), "of_whole_links_found_by_rag": sum(spot(f) in rag_spots for f in links)}
    return {"whole_links_across_chunks": len(spanning),
            "of_them_found_by_chunks": sum(spot(f) in chunk_spots for f in spanning), **extra,
            "examples": [{"path": f.get("path"), "line": f.get("line"), "claim": str(f.get("claim", ""))[:240]} for f in spanning[:3]]}


def cmd_span(a) -> int:
    path = Path(a.out) / "ablation.json"
    res = json.loads(path.read_text("utf-8"))
    res["span"] = span_links(Path(a.repo).resolve(), res["question"], res["chunk_tokens"], Path(a.out))
    path.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in res["span"].items() if k != "examples"}))
    return 0


def table(rows: list[dict]) -> str:
    head = "| repo | mode | requests | input tokens | trusted findings | cross-file | trusted % | $ | s |\n|---|---|---:|---:|---:|---:|---:|---:|---:|"
    lines = [head]
    for r in rows:
        modes = (("whole", "whole repo, one request"), ("rag", f"BM25 retrieval to {r['chunk_tokens'] // 1000}K, one request"),
                 ("chunks", f"every {r['chunk_tokens'] // 1000}K chunk asked"))
        for mode, label in modes:
            if mode not in r:
                continue
            m = r[mode]
            pct = "–" if m["trusted_pct"] is None else f"{m['trusted_pct']}"
            lines.append(f"| {r['repo']} | {label} | {m['requests']} | {m['input_tokens']:,} | {m['trusted']} | "
                         f"{m['trusted_cross_file']} | {pct} | {m['cost_usd']:.3f} | {m['seconds']} |")
    return "\n".join(lines)


def cmd_table(a) -> int:
    print(table([json.loads(Path(p).read_text("utf-8")) for p in a.files]))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="op", required=True)
    r = sub.add_parser("run")
    r.add_argument("--repo", required=True)
    r.add_argument("--question", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--label")
    r.add_argument("--chunk-tokens", type=int, default=128_000)
    r.add_argument("--dry", action="store_true")
    r.add_argument("--workers", type=int, default=1, help="chunk requests in flight at once")
    r.add_argument("--env-file", help="KEY=VALUE file holding SUBQ_API_KEY (used when the environment has none)")
    r.set_defaults(fn=cmd_run)
    sp = sub.add_parser("span", help="whole-repo links whose files fall into different chunks")
    sp.add_argument("--repo", required=True)
    sp.add_argument("--out", required=True)
    sp.set_defaults(fn=cmd_span)
    rg = sub.add_parser("rag", help="add a BM25-retrieval 128K reader (one request) to a finished run")
    rg.add_argument("--repo", required=True)
    rg.add_argument("--out", required=True)
    rg.add_argument("--env-file")
    rg.set_defaults(fn=cmd_rag)
    t = sub.add_parser("table")
    t.add_argument("files", nargs="+")
    t.set_defaults(fn=cmd_table)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
