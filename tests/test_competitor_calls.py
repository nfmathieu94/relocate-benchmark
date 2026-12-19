"""lib/competitor_calls.py: parse competitor caller outputs into the normalized schema.

Fixtures are tiny synthetic files written in each tool's documented format:
- McClintock 2 <sample>_<method>_nonredundant.bed (README "McClintock Output";
  name built in scripts/<method>/<method>_post.py, e.g. temp2_post.py at 1e1d993)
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
    BenchInputError, mcclintock_safe_name, parse_mcclintock_bed, parse_telr_json,
    parse_temp2_insertion_bed, read_name_map, sanitize_te_fasta, write_name_map,
)


class SanitizeTest(unittest.TestCase):
    def test_safe_name_strips_class_suffix_and_invalid_symbols(self):
        self.assertEqual(mcclintock_safe_name("Os0004_Gaijin#MITE/Tourist"), "Os0004_Gaijin")
        self.assertEqual(mcclintock_safe_name("mPing#DNA/Harbinger"), "mPing")
        self.assertEqual(mcclintock_safe_name("Ty1-copia+x(1)"), "Ty1_copia_x_1_")
        self.assertEqual(mcclintock_safe_name("plain"), "plain")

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


class McClintockBedTest(unittest.TestCase):
    BED = (
        'track name="S1_temp2" description="S1_temp2"\n'
        "Chr1\t999\t1002\tmPing|non-reference|0.5|S1|temp2|sr|\t0\t+\n"
        "Chr1\t4999\t5000\tOs0004_Gaijin|non-reference|1.0|S1|temp2|rp|\t0\t.\n"
        "Chr2\t100\t530\tmPing|reference|NA|S1|temp2|nonab|\t0\t-\n"
    )

    def test_non_reference_rows_only_one_based_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            bed = _write(tmp, "S1_temp2_nonredundant.bed", self.BED)
            rows = list(parse_mcclintock_bed(bed, caller="mcc-temp2", sample="S1",
                                             name_map={"Os0004_Gaijin": "Os0004_Gaijin#MITE/Tourist"}))
        self.assertEqual(rows, [
            {"chrom": "Chr1", "position": 1000, "te_family": "mPing", "tsd": "UNK",
             "strand": "+", "status": "unknown", "caller": "mcc-temp2", "sample": "S1"},
            {"chrom": "Chr1", "position": 5000, "te_family": "Os0004_Gaijin#MITE/Tourist",
             "tsd": "UNK", "strand": ".", "status": "unknown", "caller": "mcc-temp2",
             "sample": "S1"},
        ])
        self.assertEqual(sorted(rows[0]), sorted(NORMALIZED_HEADER))

    def test_empty_file_gives_no_rows(self):
        # McClintock touches an empty nonredundant BED when a method finds nothing
        with tempfile.TemporaryDirectory() as tmp:
            bed = _write(tmp, "x.bed", "")
            self.assertEqual(list(parse_mcclintock_bed(bed, "c", "S1", {})), [])

    def test_malformed_name_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            bed = _write(tmp, "x.bed", "Chr1\t1\t2\tnopipes\t0\t+\n")
            with self.assertRaisesRegex(BenchInputError, "name"):
                list(parse_mcclintock_bed(bed, "c", "S1", {}))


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

    def test_mcclintock_post_filter_1p1_and_frequency(self):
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


if __name__ == "__main__":
    unittest.main()
