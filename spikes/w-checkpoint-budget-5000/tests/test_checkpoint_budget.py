import copy
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import checkpoint_budget_optimizer as optimizer
import checkpoint_budget_verifier as verifier
from checkpoint_budget_model import ModelError, load_fixture, load_json_file, validate_model


class CheckpointBudgetTests(unittest.TestCase):
    def setUp(self):
        self.region, self.profile = load_fixture(ROOT / "fixtures")

    def test_optimizer_finds_14_byte_schedule_at_budget_16(self):
        result = optimizer.optimize(self.region, self.profile)
        self.assertEqual(result["kind"], "schedule")
        self.assertEqual(result["path"], [0, 2, 5, 8])
        self.assertEqual(result["total_bytes"], 14)
        self.assertTrue(verifier.verify_certificate(self.region, self.profile, result))

    def test_refusal_witness_proves_budget_14_cannot_reach_exit(self):
        profile = copy.deepcopy(self.profile)
        profile["work_budget"] = 14
        result = optimizer.optimize(self.region, profile)
        self.assertEqual(result["kind"], "refusal")
        self.assertEqual(result["closed_positions"], [0, 1, 2, 3, 4])
        self.assertTrue(verifier.verify_certificate(self.region, profile, result))

    def test_rejects_tampered_path_cost(self):
        result = optimizer.optimize(self.region, self.profile)
        result["total_bytes"] += 1
        self.assertFalse(verifier.verify_certificate(self.region, self.profile, result))

    def test_rejects_tampered_lower_bound(self):
        result = optimizer.optimize(self.region, self.profile)
        result["lower_bounds"][8] -= 1
        self.assertFalse(verifier.verify_certificate(self.region, self.profile, result))

    def test_rejects_certificate_bound_to_different_profile(self):
        result = optimizer.optimize(self.region, self.profile)
        changed = copy.deepcopy(self.profile)
        changed["record_format"]["header_bytes"] += 1
        self.assertFalse(verifier.verify_certificate(self.region, changed, result))

    def test_rejects_missing_edge_in_closed_set_witness(self):
        profile = copy.deepcopy(self.profile)
        profile["work_budget"] = 14
        result = optimizer.optimize(self.region, profile)
        result["closed_positions"] = [0]
        self.assertFalse(verifier.verify_certificate(self.region, profile, result))

    def test_rejects_pointer_or_non_u8_region(self):
        bad = copy.deepcopy(self.region)
        bad["variables"]["tmp"] = "*u8"
        with self.assertRaises(ModelError):
            validate_model(bad, self.profile)

    def test_rejects_mutable_input(self):
        bad = copy.deepcopy(self.region)
        bad["immutable_inputs"] = []
        with self.assertRaises(ModelError):
            validate_model(bad, self.profile)

    def test_exhaustive_small_models_match_dynamic_programming(self):
        self.assertTrue(optimizer.exhaustive_cross_check(seed=42, cases=2000))

    def test_threshold_sweep_checks_one_below_exact_and_one_above_edges(self):
        results = optimizer.threshold_sweep(self.region, self.profile)
        self.assertEqual(len(results), 44)
        self.assertEqual(optimizer.optimize(self.region, {**self.profile, "work_budget": 14})["kind"], "refusal")
        self.assertEqual(optimizer.optimize(self.region, {**self.profile, "work_budget": 16})["total_bytes"], 14)

    def test_rejects_non_scalar_control_flow_operation(self):
        bad = copy.deepcopy(self.region)
        bad["instructions"][2]["op"] = "branch_if"
        with self.assertRaises(ModelError):
            validate_model(bad, self.profile)

    def test_rejects_wrong_operator_arity(self):
        bad = copy.deepcopy(self.region)
        bad["instructions"][1]["uses"] = ["v1"]
        with self.assertRaises(ModelError):
            validate_model(bad, self.profile)

    def test_optimizer_beats_farthest_affordable_greedy(self):
        optimal = optimizer.optimize(self.region, self.profile)
        greedy = optimizer.farthest_affordable_schedule(self.region, self.profile)
        self.assertEqual(optimal["path"], [0, 2, 5, 8])
        self.assertEqual(optimal["total_bytes"], 14)
        self.assertEqual(greedy["path"], [0, 4, 7, 8])
        self.assertEqual(greedy["total_bytes"], 16)

    def test_rejects_profile_without_atomic_selector_assumption(self):
        bad = copy.deepcopy(self.profile)
        bad["selector_atomic"] = False
        with self.assertRaises(ModelError):
            validate_model(self.region, bad)

    def test_rejects_unknown_region_fields(self):
        bad = copy.deepcopy(self.region)
        bad["foreign_calls"] = []
        with self.assertRaises(ModelError):
            validate_model(bad, self.profile)

    def test_rejects_non_string_input_name_without_crashing(self):
        bad = copy.deepcopy(self.region)
        bad["immutable_inputs"] = [["input_a"]]
        with self.assertRaises(ModelError):
            validate_model(bad, self.profile)

    def test_rejects_non_string_operand_without_crashing(self):
        bad = copy.deepcopy(self.region)
        bad["instructions"][0]["uses"] = [["input_a"]]
        with self.assertRaises(ModelError):
            validate_model(bad, self.profile)

    def test_rejects_path_that_uses_an_infeasible_edge(self):
        result = optimizer.optimize(self.region, self.profile)
        result["path"] = [0, 8]
        self.assertFalse(verifier.verify_certificate(self.region, self.profile, result))

    def test_rejects_potential_that_breaks_a_feasible_edge_inequality(self):
        result = optimizer.optimize(self.region, self.profile)
        result["lower_bounds"][3] += 100
        self.assertFalse(verifier.verify_certificate(self.region, self.profile, result))

    def test_rejects_certificate_bound_to_different_region(self):
        result = optimizer.optimize(self.region, self.profile)
        changed = copy.deepcopy(self.region)
        changed["instructions"][0]["work"] += 1
        self.assertFalse(verifier.verify_certificate(changed, self.profile, result))

    def test_rejects_tampered_record_format_binding(self):
        result = optimizer.optimize(self.region, self.profile)
        result["record_format_sha256"] = "0" * 64
        self.assertFalse(verifier.verify_certificate(self.region, self.profile, result))

    def test_rejects_non_string_operation_without_crashing(self):
        bad = copy.deepcopy(self.region)
        bad["instructions"][0]["op"] = ["u8_copy"]
        with self.assertRaises(ModelError):
            validate_model(bad, self.profile)

    def test_live_values_are_exact_at_every_checkpoint_position(self):
        live = validate_model(self.region, self.profile)
        self.assertEqual(live, {
            0: [], 1: ["v1"], 2: ["v2"], 3: ["v2", "v3"],
            4: ["v2", "v3", "v4"], 5: ["v3", "v4", "v5"],
            6: ["v3", "v4", "v5", "v6"], 7: ["v3", "v5", "v7"], 8: [],
        })

    def test_rejects_region_larger_than_quadratic_verifier_limit(self):
        bad = copy.deepcopy(self.region)
        bad["instructions"] = bad["instructions"] * 33
        with self.assertRaisesRegex(ModelError, "instruction verifier limit"):
            validate_model(bad, self.profile)

    def test_rejects_work_values_outside_u32_profile_range(self):
        bad = copy.deepcopy(self.region)
        bad["instructions"][0]["work"] = 1 << 32
        with self.assertRaisesRegex(ModelError, "unsigned 32-bit"):
            validate_model(bad, self.profile)

    def test_rejects_unknown_certificate_fields(self):
        certificate = optimizer.optimize(self.region, self.profile)
        certificate["ignored_extension"] = True
        self.assertFalse(verifier.verify_certificate(self.region, self.profile, certificate))

    def test_rejects_json_input_over_resource_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "oversized.json"
            path.write_text('{"padding":"' + ("x" * (256 * 1024)) + '"}', encoding="utf-8")
            with self.assertRaisesRegex(ModelError, "JSON input exceeds"):
                load_json_file(path)


if __name__ == "__main__":
    unittest.main()
