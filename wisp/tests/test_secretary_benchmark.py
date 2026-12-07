"""Reject timing receipts that do not prove every bound request finished on CUDA."""
from importlib import util
from pathlib import Path
import unittest

SPECS = util.spec_from_file_location("resident_benchmark",
                                    Path(__file__).resolve().parents[2] / "tools/bench_secretary_resident.py")
BENCH = util.module_from_spec(SPECS)
SPECS.loader.exec_module(BENCH)
ENGINES = ("local-secretary-v1", "local-secretary-v2")
CASE_IDS = ("synthetic-alpha", "synthetic-beta")
ROWS = [{"engine":name, "case":case, "wall_ms":4921, "tokens":264, "device":"cuda", "http":200}
        for name in ENGINES for case in CASE_IDS]


class TestBenchmark(unittest.TestCase):
    def test_both_adapters_with_a_complete_matrix_pass(self):
        receipt = BENCH.summarize(ENGINES, CASE_IDS, ROWS, 5000)
        self.assertTrue(receipt["all_requests_within_limit"])
        self.assertTrue(receipt["case_matrix_complete"])
        self.assertEqual(receipt["summary"][ENGINES[0]]["requests_within_limit"], 2)

    def test_individual_slow_response_fails_despite_fast_median(self):
        rows = [{**row, "wall_ms":2105} for row in ROWS]
        rows[0] = {**rows[0], "wall_ms":5000.01}
        self.assertFalse(BENCH.summarize(ENGINES, CASE_IDS, rows, 5000)["all_requests_within_limit"])

    def test_failed_response_is_kept_in_denominator(self):
        rows = [{"engine":ENGINES[0],"case":CASE_IDS[0],"wall_ms":10,"error":"SECRETARY_BUSY"}, *ROWS[1:]]
        receipt = BENCH.summarize(ENGINES, CASE_IDS, rows, 5000)
        self.assertFalse(receipt["all_requests_within_limit"])
        self.assertEqual(receipt["summary"][ENGINES[0]]["total"], 2)
        self.assertEqual(receipt["summary"][ENGINES[0]]["complete"], 1)

    def test_empty_or_missing_matrix_never_passes(self):
        for rows in ([], ROWS[:-1], [*ROWS[:-1], ROWS[0]], [*ROWS, ROWS[0]]):
            with self.subTest(size=len(rows)):
                self.assertFalse(BENCH.summarize(ENGINES, CASE_IDS, rows, 5000)["case_matrix_complete"])

    def test_cpu_timing_cannot_pass_cuda_benchmark(self):
        rows = [{**row, "device":"cpu"} for row in ROWS]
        self.assertFalse(BENCH.summarize(ENGINES, CASE_IDS, rows, 5000)["all_requests_within_limit"])

    def test_unusable_draft_timing_cannot_count_as_complete(self):
        rows = [{**ROWS[0], "tokens":0}, *ROWS[1:]]
        self.assertEqual(BENCH.summarize(ENGINES, CASE_IDS, rows, 5000)["summary"][ENGINES[0]]["complete"], 1)

    def test_short_outputs_do_not_prove_full_output_budget(self):
        receipt = BENCH.summarize(ENGINES, CASE_IDS, ROWS, 5000)
        self.assertTrue(receipt["all_requests_within_limit"])
        self.assertFalse(receipt["full_output_budget_within_limit"])
        self.assertEqual(receipt["summary"][ENGINES[0]]["full_output_budget_samples"], 0)
        self.assertIsNone(receipt["summary"][ENGINES[0]]["full_output_budget_max_ms"])

    def test_full_budget_proof_needs_an_in_time_1024_token_response_per_adapter(self):
        rows = [{**row, "tokens": BENCH.TOKEN_LIMIT} if row["case"] == CASE_IDS[0] else row for row in ROWS]
        receipt = BENCH.summarize(ENGINES, CASE_IDS, rows, 5000)
        self.assertTrue(receipt["full_output_budget_within_limit"])
        self.assertEqual(receipt["summary"][ENGINES[1]]["full_output_budget_max_ms"], 4921)
        for overrides in ({"tokens": 1023}, {"wall_ms": 5001}, {"http": 502}, {"device": "cpu"}):
            with self.subTest(overrides=overrides):
                incomplete = [*rows[:2], {**rows[2], **overrides}, rows[3]]
                self.assertFalse(BENCH.summarize(ENGINES, CASE_IDS, incomplete, 5000)["full_output_budget_within_limit"])

    def test_supports_a_sealed_full_output_workload_in_addition_to_the_matrix(self):
        extra_ids = ('synthetic-long',)
        extra_rows = [{**row, 'tokens': 1024, 'case': extra_ids[0]}
                      for row in (ROWS[0], ROWS[2])]
        receipt = BENCH.summarize(ENGINES, CASE_IDS, ROWS + extra_rows, 5000,
                                  full_output_case_ids=extra_ids)
        self.assertTrue(receipt['case_matrix_complete'])
        self.assertTrue(receipt['full_output_budget_within_limit'])
        self.assertTrue(receipt['all_requests_within_limit'])
        self.assertEqual(receipt['summary'][ENGINES[0]]['total'], 3)

        short_matrix_long_outputs = [{**row, 'tokens': 1024} for row in ROWS]
        short_proof = [{**row, 'tokens': 1000} for row in extra_rows]
        receipt = BENCH.summarize(ENGINES, CASE_IDS, short_matrix_long_outputs + short_proof,
                                  5000, full_output_case_ids=extra_ids)
        self.assertTrue(receipt['all_requests_within_limit'])
        self.assertFalse(receipt['full_output_budget_within_limit'])

    def test_dedicated_matrix_cannot_hide_missing_or_invalid_requests(self):
        extra_ids = ('synthetic-long',)
        extra_rows = [{**row, 'tokens': 1024, 'case': extra_ids[0]}
                      for row in (ROWS[0], ROWS[2])]
        for rows in (
            ROWS + extra_rows[:1],
            ROWS[1:] + extra_rows,
            ROWS + extra_rows + extra_rows[:1],
            ROWS + [{**extra_rows[0], 'device': 'cpu'}, extra_rows[1]],
            ROWS + [{**extra_rows[0], 'http': 502}, extra_rows[1]],
            ROWS + [{**extra_rows[0], 'wall_ms': 5000.01}, extra_rows[1]],
        ):
            with self.subTest(rows=rows):
                receipt = BENCH.summarize(ENGINES, CASE_IDS, rows, 5000, full_output_case_ids=extra_ids)
                self.assertFalse(receipt['all_requests_within_limit'])

    def test_http_failure_cannot_count_as_a_completed_draft(self):
        rows = [{**ROWS[0], "http": 502}, *ROWS[1:]]
        receipt = BENCH.summarize(ENGINES, CASE_IDS, rows, 5000)
        self.assertFalse(receipt["all_requests_within_limit"])
        self.assertEqual(receipt["summary"][ENGINES[0]]["complete"], 1)
