import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sweep  # noqa: E402

SRC = {"a.py": ["def f():", "    return  1 + 2", "x = 'Hello World'"]}


def one(path, line, quote):
    return sweep.verify([{"claim": "c", "path": path, "line": line, "quote": quote}], SRC)[0]


def test_verified():
    assert one("a.py", 2, "return  1 + 2")["status"] == "verified"


def test_moved_corrects_line():
    r = one("a.py", 1, "return  1 + 2")
    assert r["status"] == "moved" and r["line"] == 2 and r["cited_line"] == 1


def test_fuzzy_whitespace_and_case():
    assert one("a.py", 3, "X = 'hello   world'")["status"] == "fuzzy"


def test_not_found_and_unknown_path_and_long_quote():
    assert one("a.py", 1, "return 99")["status"] == "not_found"
    assert one("nope.py", 1, "def f():")["status"] == "not_found"
    assert one("a.py", 1, "d" * 201)["status"] == "not_found"


def test_only_trusted_reach_report():
    fs = sweep.verify([{"claim": "ok", "path": "a.py", "line": 1, "quote": "def f():"},
                       {"claim": "bad", "path": "a.py", "line": 1, "quote": "nothing"}], SRC)
    md, summary = sweep.report("ans", fs)
    assert summary == "Quotes verified: 1 of 2 (50%)"
    assert md.index("ok") < md.index("Not verified") < md.index("bad")


def test_split_sizes_respects_cap():
    cap = 1000  # tokens -> 3500 chars
    sizes = [1000] * 10 + [5000]
    parts = sweep.split_sizes(sizes, cap)
    assert sorted(i for p in parts for i in p) == list(range(11))
    for p in parts:
        total = sum(sizes[i] for i in p)
        assert total <= cap * sweep.CHARS_PER_TOKEN or len(p) == 1


def test_secret_files_skipped(tmp_path):
    (tmp_path / "ok.py").write_text("x = 1\n")
    for name in (".env", "server.pem", "app.db", "secrets.txt"):
        (tmp_path / name).write_text("SECRET=1\n")
    _, sources, _ = sweep.build_pack("q", [tmp_path], 10_000, base=tmp_path)
    assert list(sources) == ["ok.py"]


def test_demo_statuses():
    _, findings, _, _, _ = sweep.demo_findings()
    assert [f["status"] for f in findings] == ["verified", "moved", "fuzzy", "not_found"]


def test_demo_cli_offline():
    out = subprocess.run([sys.executable, str(Path(sweep.__file__)), "demo"], capture_output=True, text=True, check=True).stdout
    assert "verified" in out and "not_found" in out and "2 of 4" in out
