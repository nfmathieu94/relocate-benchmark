"""scoring/concordance.py: real-line concordance (long vs short vs RelocaTE2)."""
import contextlib
import csv
import importlib.util
import io
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

_spec = importlib.util.spec_from_file_location(
    "concordance", REPO_ROOT / "scoring" / "concordance.py"
)
concordance = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(concordance)

AGGREGATE = REPO_ROOT / "pipeline" / "aggregate.sh"
R2_HEG4_1 = Path(
    "/bigdata/stajichlab/nmath020/pop2_and_pop3_analysis/find_TE/"
    "relocate2_raw_mping_results_trim_new/HEG4_1/repeat/results/"
    "ALL.all_nonref_insert.characTErized.txt"
)
R2_HEADER = "strain\tTE\tTSD\tchromosome.pos\tstrand\tavg_flankers\tspanners\tstatus\n"


def _c(pos, chrom="Chr1", fam="mPing", status="homozygous"):
    return {"chrom": chrom, "position": pos, "te_family": fam, "status": status}


def _read(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


class MatchTest(unittest.TestCase):
    def test_exactly_window_matches_window_plus_one_does_not(self):
        self.assertEqual(concordance.match_sets([_c(100)], [_c(110)], 10)[0], 1)
        self.assertEqual(concordance.match_sets([_c(100)], [_c(111)], 10)[0], 0)
        self.assertEqual(concordance.match_sets([_c(110)], [_c(100)], 10)[0], 1)

    def test_family_must_match_after_normalization(self):
        self.assertEqual(concordance.match_sets([_c(100)], [_c(100, fam="Ping")], 10)[0], 0)
        self.assertEqual(
            concordance.match_sets([_c(100)], [_c(100, fam="mPing#DNA/Harbinger")], 10)[0], 1)

    def test_chrom_must_match(self):
        self.assertEqual(concordance.match_sets([_c(100)], [_c(100, chrom="Chr2")], 10)[0], 0)

    def test_nearest_wins(self):
        a = [_c(100, status="homozygous")]
        b = [_c(108, status="heterozygous"), _c(103, status="homozygous")]
        shared, same, pairs = concordance.match_sets(a, b, 10)
        self.assertEqual((shared, same), (1, 1))
        self.assertEqual(pairs, [(0, 1)])

    def test_one_to_one_two_calls_near_one(self):
        a = [_c(100)]
        b = [_c(102), _c(104)]
        self.assertEqual(concordance.match_sets(a, b, 10)[0], 1)
        self.assertEqual(concordance.match_sets(b, a, 10)[0], 1)

    def test_greedy_closest_pair_first(self):
        # a0=100 is 5 from b0=105, a1=106 is 1 from b0: closest pair (a1,b0)
        # is taken first, a0 then pairs with b1=95.
        a = [_c(100), _c(106)]
        b = [_c(105), _c(95)]
        shared, _, pairs = concordance.match_sets(a, b, 10)
        self.assertEqual(shared, 2)
        self.assertEqual(sorted(pairs), [(0, 1), (1, 0)])

    def test_tie_breaks_deterministic(self):
        # b equidistant from two a calls: the lower position wins.
        _, _, pairs = concordance.match_sets([_c(110), _c(90)], [_c(100)], 10)
        self.assertEqual(pairs, [(1, 0)])

    def test_status_agreement_normalized(self):
        a = [_c(100, status="somatic_insertion"), _c(200, status="homozygous")]
        b = [_c(101, status="somatic"), _c(201, status="heterozygous")]
        shared, same, _ = concordance.match_sets(a, b, 10)
        self.assertEqual((shared, same), (2, 1))

    def test_excision_suffix_agrees_with_plain_status(self):
        a = [_c(100, status="homozygous/excision_no_footprint")]
        b = [_c(101, status="homozygous")]
        self.assertEqual(concordance.match_sets(a, b, 10)[:2], (1, 1))
        self.assertEqual(concordance.status_key("homozygous/excision_no_footprint"),
                         concordance.status_key("homozygous"))

    def test_empty_sets(self):
        self.assertEqual(concordance.match_sets([], [], 10), (0, 0, []))


class PairRowTest(unittest.TestCase):
    def test_counts_and_jaccard(self):
        row = concordance.pair_row("HEG4", "long_vs_short", "a", "b", 10,
                                   [_c(100), _c(500)], [_c(105), _c(900), _c(1500)])
        self.assertEqual(
            {k: row[k] for k in ("n_a", "n_b", "shared", "a_only", "b_only")},
            {"n_a": 2, "n_b": 3, "shared": 1, "a_only": 1, "b_only": 2})
        self.assertEqual(row["jaccard"], "0.250000")
        self.assertEqual(row["members"], "")

    def test_members_column(self):
        row = concordance.pair_row("HEG4", "long_vs_short_union", "a", "u", 10, [], [],
                                   members=["short:HEG4_1", "short:HEG4_2"])
        self.assertEqual(row["members"], "short:HEG4_1;short:HEG4_2")

    def test_both_empty_jaccard_empty(self):
        row = concordance.pair_row("NB", "long_vs_short", "a", "b", 10, [], [])
        self.assertEqual((row["n_a"], row["n_b"], row["shared"], row["jaccard"]), (0, 0, 0, ""))

    def test_one_empty_jaccard_zero(self):
        row = concordance.pair_row("NB", "long_vs_short", "a", "b", 10, [_c(1)], [])
        self.assertEqual(row["jaccard"], "0.000000")


class UnionTest(unittest.TestCase):
    def test_duplicates_across_libraries_collapse(self):
        lib1 = [_c(100, status="homozygous"), _c(5000)]
        lib2 = [_c(103, status="heterozygous"), _c(9000)]
        lib3 = [_c(101, status="homozygous")]
        union = concordance.union_calls([lib1, lib2, lib3], 10)
        # Representative position = first-seen call of the cluster.
        self.assertEqual([u["position"] for u in union], [100, 5000, 9000])
        self.assertEqual(union[0]["status"], "homozygous")

    def test_calls_of_one_library_never_merge(self):
        self.assertEqual(len(concordance.union_calls([[_c(100), _c(105)]], 10)), 2)
        union = concordance.union_calls([[_c(100), _c(105)], [_c(103)]], 10)
        self.assertEqual([u["position"] for u in union], [100, 105])

    def test_one_to_one_against_running_union(self):
        # lib2 has two calls near the single lib1 call: one joins, one is new.
        union = concordance.union_calls([[_c(100)], [_c(101), _c(104)]], 10)
        self.assertEqual([u["position"] for u in union], [100, 104])

    def test_status_vote_uses_status_key(self):
        union = concordance.union_calls(
            [[_c(100, status="homozygous/excision_no_footprint")],
             [_c(101, status="homozygous")], [_c(102, status="heterozygous")]], 10)
        self.assertEqual(union[0]["status"], "homozygous")

    def test_matched_against_first_seen_position(self):
        # 100, 108, 116: 116 is 16 from the cluster's first call -> its own cluster.
        union = concordance.union_calls([[_c(100)], [_c(108)], [_c(116)]], 10)
        self.assertEqual([u["position"] for u in union], [100, 116])

    def test_family_and_chrom_never_merge(self):
        union = concordance.union_calls(
            [[_c(100)], [_c(100, fam="Ping")], [_c(100, chrom="Chr2")]], 10)
        self.assertEqual(len(union), 3)

    def test_status_tie_alphabetical(self):
        union = concordance.union_calls(
            [[_c(100, status="homozygous")], [_c(102, status="heterozygous")]], 10)
        self.assertEqual(union[0]["status"], "heterozygous")

    def test_empty(self):
        self.assertEqual(concordance.union_calls([[], []], 10), [])


class R2ParseTest(unittest.TestCase):
    def test_parse_takes_start_of_range(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r2.txt"
            p.write_text(R2_HEADER
                         + "HEG4_1\tmPing\tTAA\tChr1:588832..588834\t+\t3.5\t9\theterozygous\n")
            calls = concordance.load_r2(p, "HEG4_1")
        self.assertEqual(len(calls), 1)
        self.assertEqual((calls[0]["chrom"], calls[0]["position"], calls[0]["status"]),
                         ("Chr1", 588832, "heterozygous"))

    @unittest.skipUnless(R2_HEG4_1.is_file(), "real RelocaTE2 HEG4_1 output not available")
    def test_real_r2_file(self):
        calls = concordance.load_r2(R2_HEG4_1, "HEG4_1")
        self.assertGreater(len(calls), 600)
        keys = {concordance.family_key(c["te_family"]) for c in calls}
        self.assertEqual(keys, {concordance.family_key("mPing")})


# --------------------------------------------------------------------------
# End to end on toy report trees
# --------------------------------------------------------------------------
CALL_FIELDS = ["chrom", "position", "te_family", "tsd", "strand", "status", "caller", "sample"]


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.report = self.tmp / "reports"
        self.r2 = self.tmp / "r2"
        self.long_caller = "relocate3-longread"

    def _panel(self, name, text):
        d = self.tmp / name
        d.mkdir()
        (d / "panel_manifest.tsv").write_text(text)

    def _calls(self, dataset, caller, rows, samples_with_files, combined=False):
        """Publish per-sample calls.normalized.tsv files (the source of truth).

        Only samples in ``samples_with_files`` are published; ``rows`` of other
        samples go nowhere. ``combined`` also writes the aggregated calls.tsv
        (which concordance must not depend on).
        """
        root = self.report / "datasets" / dataset
        root.mkdir(parents=True, exist_ok=True)

        def row(sample, chrom, pos, status):
            return {"chrom": chrom, "position": pos, "te_family": "mPing", "tsd": "TAA",
                    "strand": "+", "status": status, "caller": caller, "sample": sample}

        if combined:
            with open(root / "calls.tsv", "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=CALL_FIELDS, delimiter="\t",
                                   lineterminator="\n")
                w.writeheader()
                for r in rows:
                    w.writerow(row(*r))
        for s in samples_with_files:
            d = root / "per_sample" / caller / s
            d.mkdir(parents=True)
            with open(d / "calls.normalized.tsv", "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=CALL_FIELDS, delimiter="\t",
                                   lineterminator="\n")
                w.writeheader()
                for r in rows:
                    if r[0] == s:
                        w.writerow(row(*r))

    def _r2(self, lib, rows):
        d = self.r2 / lib / "repeat" / "results"
        d.mkdir(parents=True)
        body = "".join(f"{lib}\tmPing\tTAA\t{chrom}:{pos}..{pos + 2}\t+\t3\t0\t{st}\n"
                       for chrom, pos, st in rows)
        (d / "ALL.all_nonref_insert.characTErized.txt").write_text(R2_HEADER + body)

    def _config(self):
        cfg = self.tmp / "bench.toml"
        cfg.write_text(f"""
[datasets.real_ont]
panel_root = "{self.tmp / 'ont'}"
read_type  = "ont-hq"
callers    = ["relocate3-longread"]
truth      = false

[datasets.real_illumina]
panel_root = "{self.tmp / 'ill'}"
read_type  = "short"
callers    = ["relocate3-blat-bwaaln"]
truth      = false

[run]
report_root = "{self.report}"

[concordance]
long_dataset    = "real_ont"
short_dataset   = "real_illumina"
long_caller     = "{self.long_caller}"
short_caller    = "relocate3-blat-bwaaln"
relocate2_calls = "{self.r2}/{{library}}/repeat/results/ALL.all_nonref_insert.characTErized.txt"
windows         = [10, 100]
control_lines   = ["NB"]
""")
        return cfg

    def _build(self):
        self._panel("ont", "sample\tcoverage\treplicate\treads\n"
                           "HEG4\t0\t1\tr/HEG4.fq.gz\nNB\t0\t1\tr/NB.fq.gz\n"
                           "A123\t0\t1\tr/A123.fq.gz\n")
        self._panel("ill", "sample\tcoverage\treplicate\tr1\tr2\n"
                           "HEG4_1\t0\t1\ta\tb\nHEG4_2\t0\t2\ta\tb\nNB_1\t0\t1\ta\tb\n"
                           "A123_1\t0\t1\ta\tb\n")
        # HEG4 long: 100, 1000, 5000. HEG4_1: 104, 1050. HEG4_2: 102, 5200.
        self._calls("real_ont", "relocate3-longread", [
            ("HEG4", "Chr1", 100, "homozygous"),
            ("HEG4", "Chr1", 1000, "homozygous"),
            ("HEG4", "Chr1", 5000, "heterozygous"),
        ], ["HEG4", "NB"])  # A123 long missing; NB long present with 0 calls
        self._calls("real_illumina", "relocate3-blat-bwaaln", [
            ("HEG4_1", "Chr1", 104, "homozygous"),
            ("HEG4_1", "Chr1", 1050, "homozygous"),
            ("HEG4_2", "Chr1", 102, "heterozygous"),
            ("HEG4_2", "Chr1", 5200, "heterozygous"),
            ("NB_1", "Chr3", 77, "homozygous"),
        ], ["HEG4_1", "HEG4_2", "NB_1", "A123_1"])
        self._r2("HEG4_1", [("Chr1", 100, "homozygous"), ("Chr1", 1000, "homozygous")])
        self._r2("NB_1", [])
        # HEG4_2 and A123_1 have no RelocaTE2 file.

    def _run(self, *extra):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = concordance.main(["--config", str(self._config()), *extra])
        return rc, err.getvalue()

    def test_pairs_and_control(self):
        self._build()
        rc, err = self._run()
        self.assertEqual(rc, 0, err)
        out = self.report / "concordance"
        pairs = _read(out / "pairs.tsv")
        self.assertEqual(list(pairs[0]), concordance.PAIRS_FIELDS)
        idx = {(r["line"], r["comparison"], r["set_a"], r["set_b"], r["window"]): r
               for r in pairs}

        def get(line, comp, a, b, w):
            r = idx[(line, comp, a, b, str(w))]
            return tuple(r[k] for k in ("n_a", "n_b", "shared", "shared_same_status",
                                        "a_only", "b_only", "jaccard"))

        self.assertEqual(get("HEG4", "long_vs_short", "long:HEG4", "short:HEG4_1", 10),
                         ("3", "2", "1", "1", "2", "1", "0.250000"))
        self.assertEqual(get("HEG4", "long_vs_short", "long:HEG4", "short:HEG4_1", 100),
                         ("3", "2", "2", "2", "1", "0", "0.666667"))
        # Union at 10 bp: {102,104} collapse -> 3 calls (102|104, 1050, 5200).
        self.assertEqual(get("HEG4", "long_vs_short_union", "long:HEG4", "short_union:HEG4", 10),
                         ("3", "3", "1", "0", "2", "2", "0.200000"))
        self.assertEqual(get("HEG4", "long_vs_r2", "long:HEG4", "r2:HEG4_1", 10),
                         ("3", "2", "2", "2", "1", "0", "0.666667"))
        self.assertEqual(get("HEG4", "long_vs_r2_union", "long:HEG4", "r2_union:HEG4", 10),
                         ("3", "2", "2", "2", "1", "0", "0.666667"))
        # Union rows record which sets went in (HEG4_2 has no RelocaTE2 file).
        self.assertEqual(
            idx[("HEG4", "long_vs_short_union", "long:HEG4", "short_union:HEG4", "10")]
            ["members"], "short:HEG4_1;short:HEG4_2")
        self.assertEqual(
            idx[("HEG4", "long_vs_r2_union", "long:HEG4", "r2_union:HEG4", "10")]["members"],
            "r2:HEG4_1")
        self.assertEqual(
            idx[("HEG4", "long_vs_r2", "long:HEG4", "r2:HEG4_1", "10")]["members"], "")
        self.assertEqual(get("HEG4", "short_vs_r2", "short:HEG4_1", "r2:HEG4_1", 10),
                         ("2", "2", "1", "1", "1", "1", "0.333333"))
        self.assertEqual(get("HEG4", "short_vs_short", "short:HEG4_1", "short:HEG4_2", 10),
                         ("2", "2", "1", "0", "1", "1", "0.333333"))
        self.assertEqual(get("NB", "long_vs_short", "long:NB", "short:NB_1", 10),
                         ("0", "1", "0", "0", "0", "1", "0.000000"))
        self.assertEqual(get("NB", "long_vs_r2", "long:NB", "r2:NB_1", 10),
                         ("0", "0", "0", "0", "0", "0", ""))
        # Missing inputs are skipped, never invented.
        comps = {(r["line"], r["comparison"], r["set_b"]) for r in pairs}
        self.assertFalse(any(line == "A123" and c.startswith("long_") for line, c, _ in comps))
        self.assertNotIn(("HEG4", "long_vs_r2", "r2:HEG4_2"), comps)
        self.assertNotIn(("HEG4", "short_vs_r2", "r2:HEG4_2"), comps)
        self.assertIn("A123", err)
        self.assertIn("HEG4_2", err)
        self.assertIn("WARNING", err)

        control = _read(out / "control.tsv")
        self.assertEqual(list(control[0]), concordance.CONTROL_FIELDS)
        self.assertEqual(
            [(r["line"], r["set"], r["caller"], r["sample"], r["nonref_calls"]) for r in control],
            [("NB", "long", "relocate3-longread", "NB", "0"),
             ("NB", "short", "relocate3-blat-bwaaln", "NB_1", "1"),
             ("NB", "r2", "relocate2", "NB_1", "0")])

    def test_outputs_are_lf_and_no_tmp_left(self):
        self._build()
        self._run()
        out = self.report / "concordance"
        for name in ("pairs.tsv", "control.tsv"):
            self.assertNotIn(b"\r", (out / name).read_bytes())
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["control.tsv", "pairs.tsv"])

    def test_no_sample_present_warns_and_keeps_old_outputs(self):
        self._panel("ont", "sample\tcoverage\treplicate\treads\nHEG4\t0\t1\tr\n")
        self._panel("ill", "sample\tcoverage\treplicate\tr1\tr2\nHEG4_1\t0\t1\ta\tb\n")
        out = self.report / "concordance"
        out.mkdir(parents=True)
        (out / "pairs.tsv").write_text("old\n")
        rc, err = self._run()
        self.assertEqual(rc, 0, err)
        self.assertIn("WARNING", err)
        self.assertEqual((out / "pairs.tsv").read_text(), "old\n")
        self.assertFalse((out / "control.tsv").exists())

    def test_caller_not_in_dataset_is_an_error(self):
        self._build()
        self.long_caller = "relocate3-nope"
        rc, err = self._run()
        self.assertNotEqual(rc, 0)
        self.assertIn("relocate3-nope", err)
        self.assertFalse((self.report / "concordance").exists())

    def test_rows_of_other_callers_ignored(self):
        self._build()
        other = self.report / "datasets" / "real_ont" / "per_sample" / "other" / "NB"
        other.mkdir(parents=True)
        (other / "calls.normalized.tsv").write_text(
            "\t".join(CALL_FIELDS) + "\nChr9\t1\tmPing\tTAA\t+\thomozygous\tother\tNB\n")
        rc, err = self._run()
        self.assertEqual(rc, 0, err)
        control = _read(self.report / "concordance" / "control.tsv")
        self.assertEqual(control[0]["nonref_calls"], "0")

    def test_reads_published_per_sample_calls_without_calls_tsv(self):
        # Array tasks published per-sample calls but aggregation never ran:
        # counts must come from the published files, not be zeros.
        self._build()
        for ds in ("real_ont", "real_illumina"):
            self.assertFalse((self.report / "datasets" / ds / "calls.tsv").exists())
        rc, err = self._run()
        self.assertEqual(rc, 0, err)
        pairs = _read(self.report / "concordance" / "pairs.tsv")
        row = next(r for r in pairs if (r["set_a"], r["set_b"], r["window"])
                   == ("long:HEG4", "short:HEG4_1", "10"))
        self.assertEqual((row["n_a"], row["n_b"], row["shared"]), ("3", "2", "1"))
        control = _read(self.report / "concordance" / "control.tsv")
        self.assertEqual([(r["sample"], r["nonref_calls"]) for r in control],
                         [("NB", "0"), ("NB_1", "1"), ("NB_1", "0")])

    def test_stale_calls_tsv_is_ignored(self):
        # calls.tsv from an earlier aggregation lacks HEG4's calls (and claims
        # an unpublished A123 call): the published per-sample files win.
        self._build()
        stale = self.report / "datasets" / "real_ont" / "calls.tsv"
        stale.write_text("\t".join(CALL_FIELDS) + "\n"
                         "Chr1\t9\tmPing\tTAA\t+\thomozygous\trelocate3-longread\tA123\n")
        rc, err = self._run()
        self.assertEqual(rc, 0, err)
        pairs = _read(self.report / "concordance" / "pairs.tsv")
        heg4 = [r for r in pairs if r["set_a"] == "long:HEG4"]
        self.assertTrue(heg4)
        self.assertTrue(all(r["n_a"] == "3" for r in heg4))
        self.assertFalse(any(r["set_a"] == "long:A123" for r in pairs))
        self.assertRegex(err, r"WARNING.*A123")

    def test_unpublished_sample_skipped_with_warning(self):
        self._build()
        rc, err = self._run()
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"WARNING: real_ont: .*A123")
        pairs = _read(self.report / "concordance" / "pairs.tsv")
        self.assertFalse(any(r["set_a"] == "long:A123" for r in pairs))

    def test_configured_flag(self):
        self.assertEqual(concordance.main(["--config", str(self._config()), "--configured"]), 0)
        bare = self.tmp / "bare.toml"
        bare.write_text('[run]\nreport_root = "x"\n')
        self.assertEqual(concordance.main(["--config", str(bare), "--configured"]),
                         concordance.EXIT_UNCONFIGURED)


class ProfileTest(unittest.TestCase):
    def test_longread_profile_concordance_section(self):
        from lib.config import load_config
        cfg = load_config(REPO_ROOT / "config" / "benchmark.longread.toml")["concordance"]
        self.assertEqual(cfg["long_dataset"], "real_ont")
        self.assertEqual(cfg["short_dataset"], "real_illumina")
        self.assertEqual(cfg["windows"], [10, 100])
        self.assertEqual(cfg["control_lines"], ["NB"])
        # L8 caller (RelocaTE3 1fa4314); pre-L8 concordance is in the docs note.
        self.assertEqual(cfg["long_caller"], "relocate3-longread-l8")
        self.assertEqual(cfg["short_caller"], "relocate3-blat-bwaaln")
        self.assertIn("{library}", cfg["relocate2_calls"])
        self.assertEqual(str(R2_HEG4_1), cfg["relocate2_calls"].format(library="HEG4_1"))

    def test_other_profiles_have_no_concordance(self):
        from lib.config import load_config
        for path in sorted((REPO_ROOT / "config").glob("benchmark*.toml")):
            if path.name == "benchmark.longread.toml":
                continue
            with self.subTest(profile=path.name):
                self.assertNotIn("concordance", load_config(path))


def _function(path: Path, name: str) -> str:
    text = path.read_text()
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", text, re.S | re.M)
    if match is None:
        raise AssertionError(f"{name}() not defined in {path}")
    return match.group(0)


class AggregateHookTest(unittest.TestCase):
    """aggregate.sh runs concordance only for configs with [concordance]."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def _run(self, config_text, call="run_concordance"):
        cfg = self.tmp / "c.toml"
        cfg.write_text(config_text)
        log = self.tmp / "py_calls.txt"
        wrapper = self.tmp / "py"
        # Log the arguments, then run the real interpreter from the repo root.
        wrapper.write_text(f'#!/usr/bin/bash\nprintf "%s\\n" "$*" >> "{log}"\n'
                           f'exec "{sys.executable}" "$@"\n')
        wrapper.chmod(0o755)
        script = ("set -euo pipefail\n" + _function(AGGREGATE, "run_concordance")
                  + f'PY=("{wrapper}")\nCONFIG="{cfg}"\n{call}\n')
        result = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                cwd=REPO_ROOT)
        calls = log.read_text().splitlines() if log.exists() else []
        return result, calls

    def test_without_section_does_not_run(self):
        result, calls = self._run(f'[run]\nreport_root = "{self.tmp / "rep"}"\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [f"scoring/concordance.py --config {self.tmp / 'c.toml'} "
                                 "--configured"])
        self.assertFalse((self.tmp / "rep" / "concordance").exists())

    def test_with_section_runs(self):
        for name in ("ont", "ill"):
            (self.tmp / name).mkdir()
        (self.tmp / "ont" / "panel_manifest.tsv").write_text(
            "sample\tcoverage\treplicate\treads\nNB\t0\t1\tr\n")
        (self.tmp / "ill" / "panel_manifest.tsv").write_text(
            "sample\tcoverage\treplicate\tr1\tr2\nNB_1\t0\t1\ta\tb\n")
        nb = self.tmp / "rep" / "datasets" / "lo" / "per_sample" / "c1" / "NB"
        nb.mkdir(parents=True)
        (nb / "calls.normalized.tsv").write_text("chrom\tposition\n")
        result, calls = self._run(self._section_config("c1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertTrue((self.tmp / "rep" / "concordance" / "pairs.tsv").is_file())

    def test_failure_is_a_warning_in_aggregate(self):
        for name in ("ont", "ill"):
            (self.tmp / name).mkdir()
        result, calls = self._run(self._section_config("not-a-caller"),
                                  call=self._aggregate_call() + "\necho after")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertIn("WARN: concordance failed", result.stderr)
        self.assertIn("after", result.stdout)

    def _aggregate_call(self):
        lines = [ln for ln in AGGREGATE.read_text().splitlines()
                 if ln.startswith("run_concordance ||")]
        self.assertEqual(len(lines), 1)
        return lines[0]

    def _section_config(self, long_caller):
        return (f"""
[datasets.lo]
panel_root = "{self.tmp / 'ont'}"
read_type = "ont-hq"
callers = ["c1"]
[datasets.sh]
panel_root = "{self.tmp / 'ill'}"
callers = ["c2"]
[run]
report_root = "{self.tmp / 'rep'}"
[concordance]
long_dataset = "lo"
short_dataset = "sh"
long_caller = "{long_caller}"
short_caller = "c2"
relocate2_calls = "{self.tmp}/{{library}}.txt"
windows = [10]
control_lines = ["NB"]
""")

    def test_invalid_config_fails_loudly(self):
        result, _ = self._run("this is = = not toml\n")
        self.assertNotEqual(result.returncode, 0)

    def test_hook_called_after_dataset_loop(self):
        text = AGGREGATE.read_text()
        loop_end = text.index('done <<< "$DATASET_ROWS"')
        call = text.index("\nrun_concordance ||")
        self.assertGreater(call, loop_end)


if __name__ == "__main__":
    unittest.main()
