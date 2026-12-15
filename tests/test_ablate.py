import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ablate


def files(n: int, lines: int = 40) -> list[tuple[str, list[str]]]:
    return [(f"src/f{i}.py", [f"value_{i}_{j} = {j}" for j in range(lines)]) for i in range(n)]


def test_chunks_respect_cap_and_keep_every_file_once():
    fs = files(30)
    chunks = ablate.pack_chunks(fs, "q", cap=2_000)
    assert len(chunks) > 1
    names = [name for c in chunks for name, _ in c]
    assert names == [name for name, _ in fs]
    for c in chunks:
        assert ablate.prompt_for("q", c)[2] <= 2_000


def test_oversized_file_is_cut_to_fit():
    big = [("big.py", [f"x{j} = {j}" for j in range(5_000)])]
    (chunk,) = ablate.pack_chunks(big, "q", cap=1_500)
    assert ablate.prompt_for("q", chunk)[2] <= 1_500


def test_dedupe_by_path_and_quote():
    a = {"path": "a.py", "quote": "x  = 1"}
    assert ablate.dedupe([a, {"path": "a.py", "quote": "x = 1"}, {"path": "b.py", "quote": "x = 1"}]) == [a, {"path": "b.py", "quote": "x = 1"}]


def fake_ask(prompt: str, key: str):
    # quotes the first file of each pack, so every pack yields one verified finding
    name = prompt.split("===== FILE: ")[1].split(" =====")[0]
    finding = {"path": name, "line": 1, "quote": prompt.split("1| ")[1].split("\n")[0],
               "claim": f"{name} and other.py disagree", "severity": "high"}
    return "```json\n" + json.dumps({"answer": "ok", "findings": [finding]}) + "\n```", {"prompt_tokens": 1000}


def test_run_mode_metrics(tmp_path):
    packs = ablate.pack_chunks(files(30), "q", cap=2_000)
    m = ablate.run_mode(packs, "q", "k", tmp_path, ask=fake_ask)
    assert m["requests"] == len(packs) and m["input_tokens"] == 1000 * len(packs)
    assert m["trusted"] == m["findings"] == len(packs)
    assert m["trusted_cross_file"] == len(packs)
    assert m["cross_file_unseen"] == len(packs)  # "other.py" is never in any pack
    assert (tmp_path / "findings.json").exists()


def test_table():
    m = {"requests": 1, "input_tokens": 1234, "seconds": 2.0, "findings": 3, "trusted": 2, "trusted_pct": 66.7,
         "trusted_cross_file": 1, "cost_usd": 0.0001}
    out = ablate.table([{"repo": "r", "chunk_tokens": 128_000, "whole": m, "chunks": m}])
    assert "| r | whole repo, one request | 1 | 1,234 |" in out and "every 128K chunk asked" in out and "BM25" not in out


def test_unseen_cross_file():
    f = {"path": "a/x.py", "claim": "x.py and y.py disagree"}
    assert ablate.unseen_cross_file(f, {"x.py"}) is True
    assert ablate.unseen_cross_file(f, {"x.py", "y.py"}) is False
    assert ablate.unseen_cross_file({"path": "x.py", "claim": "no file named"}, {"x.py"}) is False


def test_span_links(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("a.py", "b.py"):
        (repo / name).write_text("\n".join(f"v{j} = {j}" for j in range(400)), encoding="utf-8")
    out = tmp_path / "out"
    link = {"path": "a.py", "line": 5, "claim": "a.py passes cents but b.py expects units", "status": "verified"}
    for mode, found in (("whole", [link]), ("chunks", [])):
        (out / mode).mkdir(parents=True)
        (out / mode / "findings.json").write_text(json.dumps(found), encoding="utf-8")
    res = ablate.span_links(repo, "q", 2_500, out)  # each file needs its own chunk at this cap
    assert res["whole_links_across_chunks"] == 1 and res["of_them_found_by_chunks"] == 0


def test_bm25_pick_prefers_relevant_files_and_respects_cap():
    fs = [(f"noise{i}.py", ["x = 1"] * 200) for i in range(20)] + [("refund.py", ["def refund_amount(): pass"] * 5)]
    picked = ablate.bm25_pick(fs, "where is refund_amount wrong", cap=1_200)
    assert picked[0][0] == "refund.py"
    assert ablate.prompt_for("where is refund_amount wrong", picked)[2] <= 1_200
