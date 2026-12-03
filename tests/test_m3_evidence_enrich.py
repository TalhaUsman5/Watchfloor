import pytest

from watchfloor.enrich import BM25, MitreIndex, RunbookIndex
from watchfloor.enrich.mitre import DEFAULT_PATH
from watchfloor.evidence import EvidenceStore, check_citations


def store_with(*row_counts):
    s = EvidenceStore()
    for n in row_counts:
        s.add("SELECT 1", ["a"], [(i,) for i in range(n)])
    return s


def test_query_ids_sequential_and_hash_stable():
    s = EvidenceStore()
    f1 = s.add("SELECT a FROM t", ["a"], [(1,), (2,)])
    f2 = s.add("SELECT a FROM t", ["a"], [(1,), (2,)])
    assert (f1.query_id, f2.query_id) == ("Q1", "Q2")
    assert f1.row_hash == f2.row_hash and f1.row_hash.startswith("sha256:")
    assert s.add("SELECT a FROM t", ["a"], [(3,)]).row_hash != f1.row_hash


def test_preview_is_capped():
    s = EvidenceStore()
    f = s.add("q", ["a"], [("x" * 1000,)] * 40, preview_rows=5, max_cell=10)
    assert len(f.preview) == 5 and len(f.preview[0][0]) == 10 and f.n_rows == 40


@pytest.mark.parametrize("answer,explicit,flagged,reason", [
    ("The IP is 1.2.3.4 [Q1]", None, False, "ok"),
    ("The IP is 1.2.3.4", ["Q2"], False, "ok"),
    ("The IP is 1.2.3.4", None, True, "uncited answer"),
    ("The IP is 1.2.3.4", [], True, "uncited answer"),
    ("Answer [Q9]", None, True, "no citation points at a non-empty finding"),
    ("Answer [Q3]", None, True, "no citation points at a non-empty finding"),   # Q3 returned 0 rows
    ("Answer [Q1][Q9]", None, False, "unknown citations ignored: ['Q9']"),
])
def test_citation_check(answer, explicit, flagged, reason):
    r = check_citations(answer, explicit, store_with(2, 1, 0))
    assert r.flagged is flagged and r.reason == reason


def test_bm25_ranks_relevant_doc_first():
    b = BM25(["powershell encoded command", "inbox forwarding rule", "lsass memory dump mimikatz"])
    assert b.top("mimikatz lsass")[0][0] == 2
    assert b.top("nothing matches zzz") == []


def test_runbooks_search():
    idx = RunbookIndex.load()
    assert len(idx.runbooks) >= 6
    assert idx.search("mimikatz lsass dump")[0].name == "credential-dumping"
    assert idx.search("inbox forwarding rule")[0].name == "cloud-and-mailbox-abuse"


@pytest.mark.skipif(not DEFAULT_PATH.exists(), reason="run setup_bench to fetch ATT&CK STIX")
def test_mitre_lookup_by_id_and_text():
    m = MitreIndex.load()
    assert len(m.by_id) > 500
    t = m.lookup("seen T1003.001 in alert")[0]
    assert t.id == "T1003.001" and "LSASS" in t.name and "credential-access" in t.tactics
    assert any(x.id.startswith("T1566") for x in m.lookup("spearphishing link email"))
