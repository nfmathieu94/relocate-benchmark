"""lib/competitor_calls.py: parse competitor caller outputs into the normalized schema.

Fixtures are tiny synthetic files written in each tool's documented format:
- TEMP2 <prefix>.insertion.bed (README "Outputs", 6+8 = 15 columns, 0-based BED)
- TELR <sample>.telr.json (docs/03_Output_Files.md; list written by TELR_output.py)
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.calls import NORMALIZED_HEADER
from lib.competitor_calls import (
    BenchInputError, parse_telr_json, parse_tldr_table, rmout_to_bed6, safe_te_name,
    tldr_library,
    parse_temp2_insertion_bed, read_name_map, sanitize_te_fasta, write_name_map,
)


class SanitizeTest(unittest.TestCase):
    def test_safe_name_strips_class_suffix_and_invalid_symbols(self):
        self.assertEqual(safe_te_name("Os0004_Gaijin#MITE/Tourist"), "Os0004_Gaijin")
        self.assertEqual(safe_te_name("mPing#DNA/Harbinger"), "mPing")
        self.assertEqual(safe_te_name("Ty1-copia+x(1)"), "Ty1_copia_x_1_")
        self.assertEqual(safe_te_name("plain"), "plain")

    def test_safe_name_replaces_tool_field_separators(self):
        # TEMP2 joins name:start:end:strand; TELR joins nested families with "|"
        self.assertEqual(safe_te_name("a:b|c"), "a_b_c")

    def test_sanitize_fasta_renames_headers_and_maps_back(self):
        fa = ">Os0004_Gaijin#MITE/Tourist desc\nACGT\nAC\n>mPing#DNA/Harbinger\nGG\n"
        out, mapping = sanitize_te_fasta(fa)
        self.assertEqual(out, ">Os0004_Gaijin\nACGT\nAC\n>mPing\nGG\n")
        self.assertEqual(mapping, {"Os0004_Gaijin": "Os0004_Gaijin#MITE/Tourist",
                                   "mPing": "mPing#DNA/Harbinger"})

    def test_sanitize_refuses_collisions(self):
        with self.assertRaisesRegex(BenchInputError, "collide"):
            sanitize_te_fasta(">a-b#X\nA\n>a_b#Y\nC\n")

    def test_sanitize_refuses_empty_or_duplicate(self):
        with self.assertRaises(BenchInputError):
            sanitize_te_fasta(">#X\nA\n")
        with self.assertRaisesRegex(BenchInputError, "collide"):
            sanitize_te_fasta(">a#X\nA\n>a#X\nC\n")

    def test_name_map_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "te_name_map.tsv"
            write_name_map({"b": "b#X/Y", "a": "a#Z"}, path)
            self.assertEqual(path.read_text(), "safe_name\toriginal_name\na\ta#Z\nb\tb#X/Y\n")
            self.assertEqual(read_name_map(path), {"a": "a#Z", "b": "b#X/Y"})


def _write(tmp, name, text):
    path = Path(tmp) / name
    path.write_text(text)
    return path


TEMP2_HEADER = ("#Chr\tStart\tEnd\tTransposonName\tTransposonFrequency\tStrand\tClass\t"
                "SupportReads\tReferenceReads\t5primeSupport\t3primeSupport\tTSD\t"
                "Reliability\t5primeJunctionSupport\t3primeJunctionSupport\n")


def temp2_row(chrom, start, end, te, freq, strand, cls, tsd="TTA", rel="100"):
    return "\t".join([chrom, str(start), str(end), f"{te}:1:430:{strand}", str(freq), strand,
                      cls, "10", "5", "5", "5", tsd, rel, "3", "2"]) + "\n"


class Temp2BedTest(unittest.TestCase):
    def _parse(self, text, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            bed = _write(tmp, "S1.insertion.bed", text)
            return list(parse_temp2_insertion_bed(bed, caller="temp2", sample="S1", **kw))

    def test_published_post_filter_1p1_and_frequency(self):
        rows = self._parse(TEMP2_HEADER
                           + temp2_row("Chr1", 999, 1002, "mPing", 0.5, "+", "1p1")
                           + temp2_row("Chr1", 2000, 2003, "mPing", 0.5, "-", "2p")
                           + temp2_row("Chr1", 3000, 3003, "mPing", 0.05, "+", "1p1")
                           + temp2_row("Chr1", 4000, 4003, "mPing", 0.1, "-", "1p1", tsd="unknown")
                           + temp2_row("Chr1", 5000, 5003, "mPing", 1.0, "+", "singleton"))
        self.assertEqual([(r["position"], r["tsd"], r["strand"]) for r in rows],
                         [(1000, "TTA", "+"), (4001, "UNK", "-")])
        self.assertEqual(rows[0], {"chrom": "Chr1", "position": 1000, "te_family": "mPing",
                                   "tsd": "TTA", "strand": "+", "status": "unknown",
                                   "caller": "temp2", "sample": "S1"})

    def test_tsd_kept_only_when_dna_sequence(self):
        # TEMP2 v1.0.3 writes column 12 as coordinates ("Chr1:83543-83551"), not the
        # sequence its README describes: anything that is not [ACGTN]+ becomes UNK.
        rows = self._parse(temp2_row("Chr1", 9, 12, "mPing", 1.0, "+", "1p1",
                                     tsd="Chr1:83543-83551")
                           + temp2_row("Chr1", 99, 102, "mPing", 1.0, "+", "1p1", tsd="ttaa")
                           + temp2_row("Chr1", 199, 202, "mPing", 1.0, "+", "1p1", tsd="unknown"))
        self.assertEqual([r["tsd"] for r in rows], ["UNK", "TTAA", "UNK"])

    def test_name_map_restores_library_names(self):
        rows = self._parse(temp2_row("Chr1", 9, 12, "Os0004_Gaijin", 1.0, "+", "1p1"),
                           name_map={"Os0004_Gaijin": "Os0004_Gaijin#MITE/Tourist"})
        self.assertEqual(rows[0]["te_family"], "Os0004_Gaijin#MITE/Tourist")

    def test_wrong_column_count_refuses(self):
        with self.assertRaisesRegex(BenchInputError, "15 columns"):
            self._parse("Chr1\t1\t2\tmPing:1:2:+\t1.0\t+\n")


class TelrJsonTest(unittest.TestCase):
    RECORDS = [
        {"type": "non-reference", "ID": "a", "chrom": "Chr1", "start": 999, "end": 1002,
         "family": "Os0004_Gaijin", "strand": "+", "support": "both_sides",
         "tsd_length": 3, "tsd_sequence": "TTA", "te_sequence": "ACGT",
         "genotype": "1/1", "num_sv_reads": 9, "num_ref_reads": 0, "allele_frequency": 1.0},
        {"type": "non-reference", "ID": "b", "chrom": "Chr2", "start": 49, "end": 49,
         "family": "mPing|Os0010", "strand": "-", "support": "single_side",
         "tsd_length": None, "tsd_sequence": None, "te_sequence": "ACGT",
         "genotype": "0/1", "num_sv_reads": 4, "num_ref_reads": 5, "allele_frequency": 0.4},
        {"type": "non-reference", "ID": "c", "chrom": "Chr3", "start": 0, "end": 3,
         "family": "mPing", "strand": ".", "support": "both_sides",
         "tsd_length": 3, "tsd_sequence": "TAA", "te_sequence": "A",
         "genotype": "./.", "num_sv_reads": 2, "num_ref_reads": 2, "allele_frequency": 0.5},
    ]

    def _parse(self, records):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, "S1.telr.json", json.dumps(records))
            return list(parse_telr_json(path, caller="telr", sample="S1",
                                        name_map={"Os0004_Gaijin": "Os0004_Gaijin#MITE/Tourist"}))

    def test_records(self):
        rows = self._parse(self.RECORDS)
        self.assertEqual(rows, [
            {"chrom": "Chr1", "position": 1000, "te_family": "Os0004_Gaijin#MITE/Tourist",
             "tsd": "TTA", "strand": "+", "status": "homozygous", "caller": "telr",
             "sample": "S1"},
            # nested families ("a|b"): the first listed family, decided before any run
            {"chrom": "Chr2", "position": 50, "te_family": "mPing", "tsd": "UNK",
             "strand": "-", "status": "heterozygous", "caller": "telr", "sample": "S1"},
            {"chrom": "Chr3", "position": 1, "te_family": "mPing", "tsd": "TAA",
             "strand": ".", "status": "unknown", "caller": "telr", "sample": "S1"},
        ])

    def test_reference_type_skipped_and_bad_json_refuses(self):
        self.assertEqual(self._parse([{**self.RECORDS[0], "type": "reference"}]), [])
        with self.assertRaisesRegex(BenchInputError, "list"):
            self._parse({"not": "a list"})


TLDR_COLS = ["UUID", "Chrom", "Start", "End", "Strand", "Family", "Subfamily", "StartTE",
             "EndTE", "LengthIns", "Inversion", "UnmapCover", "MedianMapQ", "TEMatch",
             "UsedReads", "SpanReads", "NumSamples", "SampleReads", "EmptyReads",
             "EmptyPhase", "NonRef", "TSD", "Consensus", "Phasing", "Remappable", "Filter"]


def tldr_row(chrom, start, end, strand, fam, subfam, tsd, filt):
    vals = dict.fromkeys(TLDR_COLS, "NA")
    vals.update(UUID="u", Chrom=chrom, Start=str(start), End=str(end), Strand=strand,
                Family=fam, Subfamily=subfam, TSD=tsd, Filter=filt)
    return "\t".join(vals[c] for c in TLDR_COLS) + "\n"


class TldrTest(unittest.TestCase):
    def test_library_headers_superfamily_colon_safe_name(self):
        fa = ">Os0004_Gaijin#MITE/Tourist\nACGT\n>mPing#DNA/Harbinger\nGG\n>plain\nT\n"
        safe, mapping = sanitize_te_fasta(fa)
        self.assertEqual(tldr_library(safe, mapping),
                         ">Tourist:Os0004_Gaijin\nACGT\n>Harbinger:mPing\nGG\n>TE:plain\nT\n")

    def test_library_superfamily_is_made_safe(self):
        safe, mapping = sanitize_te_fasta(">x#LTR/Ty1-copia:a\nA\n")
        self.assertEqual(tldr_library(safe, mapping), ">Ty1_copia_a:x\nA\n")

    def test_table_pass_rows_subfamily_one_based(self):
        text = ("\t".join(TLDR_COLS) + "\n"
                + tldr_row("Chr1", 999, 1001, "+", "Tourist", "Os0004_Gaijin", "TTA", "PASS")
                + tldr_row("Chr1", 2000, 2002, "-", "Harbinger", "mPing", "NA", "PASS")
                + tldr_row("Chr1", 3000, 3002, "+", "Harbinger", "mPing", "TAA", "ShortIns")
                + tldr_row("Chr1", 4000, 4002, "+", "Harbinger", "mPing", "TAA", "PASS,AltIns"))
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, "S1.table.txt", text)
            rows = list(parse_tldr_table(path, caller="tldr", sample="S1",
                                         name_map={"Os0004_Gaijin": "Os0004_Gaijin#MITE/Tourist"}))
        self.assertEqual(rows, [
            {"chrom": "Chr1", "position": 1000, "te_family": "Os0004_Gaijin#MITE/Tourist",
             "tsd": "TTA", "strand": "+", "status": "unknown", "caller": "tldr", "sample": "S1"},
            {"chrom": "Chr1", "position": 2001, "te_family": "mPing", "tsd": "UNK",
             "strand": "-", "status": "unknown", "caller": "tldr", "sample": "S1"},
        ])

    def test_table_missing_columns_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, "S1.table.txt", "UUID\tChrom\n")
            with self.assertRaisesRegex(BenchInputError, "Subfamily"):
                list(parse_tldr_table(path, "tldr", "S1", {}))


RMOUT = """   SW   perc perc perc  query      position in query        matching   repeat   position in repeat
score   div. del. ins.  sequence   begin  end      (left)   repeat     class/family begin end (left) ID

  239   18.9  3.8  0.0  Chr1         2244   2296 (197704) + Os0791     Unspecified  4780  4834   (0)   1
  383   26.5  0.0  0.7  Chr1         2303   2439 (197561) C Os0672     Unspecified  (127)  962   827   2 *
  300   10.0  0.0  0.0  Chr2           10     99 (100)    + mPing      Unspecified     1    90   (340) 3
"""


class RmOutBed6Test(unittest.TestCase):
    def test_converts_to_zero_based_bed6(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, "ref.fa.out", RMOUT)
            self.assertEqual(rmout_to_bed6(path), [
                "Chr1\t2243\t2296\tOs0791\t239\t+",
                "Chr1\t2302\t2439\tOs0672\t383\t-",
                "Chr2\t9\t99\tmPing\t300\t+",
            ])

    def test_malformed_row_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, "ref.fa.out", RMOUT + "  12 bad row\n")
            with self.assertRaisesRegex(BenchInputError, "RepeatMasker"):
                rmout_to_bed6(path)


if __name__ == "__main__":
    unittest.main()
