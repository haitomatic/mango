"""The shared result summary: one state, one leading finding, a few facts and the allowed actions."""

import unittest

from mango import skill_module

# Loaded by path like the package does. Putting the scripts folder on sys.path would shadow mango.
decision = skill_module("decision")

PLAN = {
    "requirements": [
        {"id": "R1", "text": "Keep the footprint under 120 mm."},
        {"id": "R2", "text": "Give both wheels room to spin."},
        {"id": "R3", "text": "Trace a 50 mm square."},
    ],
    "checks": [
        {"id": "width", "requirement": "R1", "kind": "size", "part": "assembly", "axis": "x", "max": 119.9},
        {"id": "left_gap", "requirement": "R2", "kind": "gap", "a": "left_wheel", "b": "deck", "min": 2},
        {"id": "right_gap", "requirement": "R2", "kind": "gap", "a": "right_wheel", "b": "deck", "min": 2},
        {"id": "running_fit", "requirement": "R2", "kind": "review", "method": "Spin each wheel."},
        {"id": "trace", "requirement": "R3", "kind": "review", "method": "Draw it on paper."},
    ],
}
PASSING = [
    {"id": "topology", "status": "pass", "detail": "9 valid solids"},
    {"id": "motion_path", "status": "pass", "requirement": "R3", "value": 0.19202, "unit": "mm",
     "detail": "The tool stays within 0.192 mm of the target path (tolerance 1 mm). Largest deviation at 3 s."},
    {"id": "component_drive_motor", "status": "manual", "value": 0.0, "unit": "mm",
     "detail": "drive_motor on left_motor. Proposed, not verified."},
    {"id": "component_glide", "status": "manual", "value": 0.0, "unit": "mm",
     "detail": "glide on skid. Proposed."},
    {"id": "width", "status": "pass", "requirement": "R1", "value": 113.0000012, "unit": "mm",
     "detail": "assembly along X measured 113 mm (max 119.9 mm)"},
    {"id": "left_gap", "status": "pass", "requirement": "R2", "value": 3.0, "unit": "mm",
     "detail": "left_wheel to deck measured 3 mm (min 2 mm)"},
    {"id": "right_gap", "status": "pass", "requirement": "R2", "value": 3.0, "unit": "mm",
     "detail": "right_wheel to deck measured 3 mm (min 2 mm)"},
    {"id": "running_fit", "status": "manual", "requirement": "R2", "detail": "Spin each wheel."},
    {"id": "trace", "status": "manual", "requirement": "R3", "detail": "Draw it on paper."},
]
BALANCE = {
    "status": "estimate",
    "margin_mm": 3.454,
    "margin_lower_mm": -18.318,
    "parts": [
        {"id": "deck", "mass_g": 35, "source": "estimated"},
        {"id": "left_motor", "mass_g": 11, "source": "motor"},
        {"id": "skid", "mass_g": 4, "source": "estimated"},
    ],
}
BALANCE_ROW = {"id": "static_balance", "status": "manual", "detail": "Estimated support margin 3.45 mm."}


def snapshot(**changes):
    state = {"run": "002", "candidate": "002-abc", "status": "review", "checks": PASSING, "freshness": "current"}
    state.update(changes)
    return state


def failing(*ids):
    rows = []
    for row in PASSING:
        if row["id"] in ids:
            row = {**row, "status": "fail", "value": 1.0, "detail": row["id"] + " measured 1 mm (min 2 mm)"}
        rows.append(row)
    return rows


class StateTests(unittest.TestCase):
    def test_every_state_and_what_it_allows(self):
        cases = {
            "ready": (snapshot(), ["review", "revise", "open"], True),
            "approved": (snapshot(approved=True), ["review", "revise", "open"], False),
            "pending": (snapshot(pending="Make it narrower"), ["resume", "discard", "review"], False),
            "stale": (snapshot(freshness="changed"), ["rebuild", "review", "revise"], False),
            "missing": (snapshot(missing=["balance.json"]), ["rebuild", "review"], False),
            "failed": (snapshot(status="failed", candidate=None, checks=failing("left_gap")),
                       ["revise", "review", "open"], False),
            "draft": (snapshot(run=None, candidate=None, checks=[]), ["rebuild", "revise", "review"], False),
        }
        for state, (given, actions, allowed) in cases.items():
            with self.subTest(state):
                found = decision.decide(given, PLAN, surface=decision.TERMINAL | {"open"})
                self.assertEqual(found["state"], state)
                self.assertEqual([a["id"] for a in found["actions"]], actions)
                self.assertEqual(found["approval"]["allowed"], allowed)
                self.assertTrue(found["headline"])

    def test_interrupted_and_stale_states_come_before_check_results(self):
        # A pending request outranks a changed design, which outranks a failed check.
        given = snapshot(pending="Make it narrower", freshness="changed", checks=failing("width"))
        self.assertEqual(decision.decide(given, PLAN)["state"], "pending")
        stale = decision.decide(snapshot(freshness="changed", checks=failing("width")), PLAN)
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["finding"]["title"], "Rebuild before review")
        self.assertEqual(stale["counts"]["fail"], 1)

    def test_a_missing_file_never_reads_as_a_pass(self):
        found = decision.decide(snapshot(missing=["balance.json"]), PLAN, {"balance": BALANCE})
        self.assertEqual(found["state"], "missing")
        self.assertIn("balance.json", found["headline"])
        self.assertFalse(found["approval"]["allowed"])

    def test_an_earlier_run_points_to_the_latest_or_says_it_failed(self):
        earlier = decision.decide(snapshot(freshness="previous", latest="003"), PLAN, surface=decision.BROWSER)
        self.assertEqual(earlier["revision"], "Run 002 · previous revision")
        self.assertEqual(earlier["actions"][0], {"id": "latest", "label": "Return to latest"})
        broken = decision.decide(
            snapshot(freshness="previous", latest="003", latest_failed=True), PLAN, surface=decision.BROWSER
        )
        self.assertIn("did not reach review", broken["headline"])
        self.assertNotIn("latest", [a["id"] for a in broken["actions"]])

    def test_a_build_summarizes_itself_before_its_candidate_exists(self):
        # review.md and preview.html are written before the manifest that names the candidate.
        building = snapshot(candidate=None, building=True)
        self.assertEqual(decision.decide(building, PLAN)["state"], "ready")
        self.assertEqual(decision.decide(snapshot(candidate=None), PLAN)["state"], "failed")
        failed = snapshot(candidate=None, building=True, status="failed", checks=failing("width"))
        self.assertEqual(decision.decide(failed, PLAN)["state"], "failed")

    def test_the_count_of_other_findings(self):
        # Every surface says how many findings wait behind the one it shows.
        found = decision.decide(snapshot(), PLAN)
        self.assertEqual(found["more"], len(found["findings"]) - 1)
        stale = decision.decide(snapshot(freshness="changed"), PLAN)
        self.assertEqual(stale["more"], len(stale["findings"]))
        self.assertEqual(decision.decide(snapshot(checks=[]), PLAN)["more"], 0)

    def test_a_build_that_stopped_before_checking(self):
        stopped = snapshot(status="failed", candidate=None, checks=[], error="Model raised. Line 4.")
        found = decision.decide(stopped, PLAN)
        self.assertEqual(found["headline"], "The build stopped before review.")
        self.assertEqual(found["finding"]["title"], "Build stopped")
        self.assertEqual(found["finding"]["detail"], "Model raised.")


class FindingTests(unittest.TestCase):
    def test_failed_requirement_leads_and_repeats_are_grouped(self):
        failed = snapshot(status="failed", candidate=None, checks=failing("left_gap", "right_gap"))
        found = decision.decide(failed, PLAN)
        lead = found["finding"]
        self.assertEqual(lead["title"], "R2 failed 2 checks")
        self.assertEqual(lead["checks"], ["left_gap", "right_gap"])
        self.assertEqual(lead["parts"], ["left_wheel", "deck", "right_wheel"])
        self.assertEqual(lead["requirement_text"], "Give both wheels room to spin.")
        self.assertEqual(lead["action"], "Review fit")
        self.assertIn("1 more failure for the same issue", lead["detail"])
        self.assertEqual(found["headline"], "2 of 5 automatic checks failed.")

    def test_a_requirement_failure_outranks_one_without_a_requirement(self):
        rows = [{"id": "interference", "status": "fail", "detail": "Overlap 4 mm³"}, *failing("width")]
        found = decision.decide(snapshot(status="failed", candidate=None, checks=rows), PLAN)
        self.assertEqual([g["title"] for g in found["findings"][:2]], ["Width failed", "Interference failed"])

    def test_a_motion_failure_names_its_time_and_parts_from_the_replay(self):
        corners = {"id": "motion_corners", "status": "fail", "requirement": "R3", "value": 4.2, "unit": "mm",
                   "detail": "The tool misses corner 3 of 5."}
        rows = [*failing("motion_path"), corners]
        simulation = {"metrics": {
            "motion_path": {"failed_at_s": 2.154219, "failure": {"parts": ["marker"], "measure": "path_error"}},
            "motion_corners": {"failed_at_s": 3.0, "failure": {"parts": ["marker"], "measure": "corner_error"}},
        }}
        failed = snapshot(status="failed", candidate=None, checks=rows)
        found = decision.decide(failed, PLAN, {"simulation": simulation})
        lead = found["finding"]
        self.assertEqual((lead["title"], lead["checks"]), ("R3 failed 2 checks", ["motion_path", "motion_corners"]))
        # The group opens at its earliest failure, never the worst one.
        self.assertEqual((lead["parts"], lead["at_s"]), (["marker"], 2.154219))
        by_id = {row["id"]: row for row in found["checks"]}
        self.assertEqual((by_id["motion_corners"]["at_s"], by_id["motion_corners"]["parts"]), (3.0, ["marker"]))
        self.assertEqual(found["facts"][0]["at_s"], 2.154219)
        # Untimed and passing checks have no time, and an older or unreadable record adds nothing.
        self.assertIsNone(by_id["width"]["at_s"])
        for studies in ({}, {"simulation": {"metrics": []}}, {"simulation": {"metrics": {"motion_path": 5}}}):
            with self.subTest(studies=studies):
                lead = decision.decide(failed, PLAN, studies)["finding"]
                self.assertEqual((lead["parts"], lead["at_s"]), ([], None))
        nan = {"metrics": {"motion_path": {"failed_at_s": float("nan")}, "motion_corners": {"failed_at_s": True}}}
        self.assertIsNone(decision.decide(failed, PLAN, {"simulation": nan})["finding"]["at_s"])

    def test_uncertain_balance_outranks_ordinary_open_checks(self):
        found = decision.decide(snapshot(checks=[*PASSING, BALANCE_ROW]), PLAN, {"balance": BALANCE})
        lead = found["finding"]
        self.assertEqual(lead["title"], "Balance needs review")
        self.assertEqual(lead["action"], "Review balance")
        self.assertEqual(found["actions"][0]["label"], "Review balance")
        self.assertEqual(lead["parts"], ["deck", "skid"])
        self.assertIn("2 of 3 part masses are estimated", lead["detail"])
        self.assertIn("3.45 mm inside the supports", lead["detail"])
        self.assertIn("18.32 mm outside", lead["detail"])
        # A settled lower bound leaves balance as an ordinary open check.
        settled = {**BALANCE, "margin_lower_mm": 1.2}
        found = decision.decide(snapshot(checks=[*PASSING, BALANCE_ROW]), PLAN, {"balance": settled})
        self.assertEqual(found["finding"]["title"], "Running fit needs a check")
        self.assertEqual(found["actions"][0]["label"], "Review")

    def test_open_checks_follow_brief_order_then_check_id(self):
        found = decision.decide(snapshot(), PLAN)
        titles = [g["title"] for g in found["findings"]]
        self.assertEqual(titles, ["Running fit needs a check", "Trace needs a check", "2 part records open"])
        self.assertEqual(found["counts"], {"pass": 5, "fail": 0, "manual": 4})

    def test_unknown_checks_say_so(self):
        rows = [{"id": "torque_sweep", "status": "manual", "detail": "Sweep pending."}]
        found = decision.decide(snapshot(checks=rows), PLAN)
        self.assertEqual(found["checks"][0]["evidence"], "Unclassified")
        self.assertEqual(found["finding"]["detail"], "Sweep pending.")


class FactTests(unittest.TestCase):
    def test_three_facts_simulated_first_then_brief_order(self):
        found = decision.decide(snapshot(), PLAN)
        facts = [(f["requirement"], f["shown"], f["evidence"]) for f in found["facts"]]
        self.assertEqual(
            facts,
            [
                ("R3", "0.192 mm", "Simulated"),
                ("R1", "113 mm", "Measured in CAD"),
                ("R2", "3 mm", "Measured in CAD"),
            ],
        )
        self.assertEqual(found["facts"][0]["sources"], ["simulation.json", "trace.csv", "report.json"])
        self.assertEqual(
            found["headline"], "Simulated: The tool stays within 0.192 mm of the target path (tolerance 1 mm)."
        )

    def test_a_failure_displaces_a_passing_metric(self):
        found = decision.decide(snapshot(status="failed", candidate=None, checks=failing("width")), PLAN)
        self.assertEqual((found["facts"][0]["id"], found["facts"][0]["status"]), ("width", "fail"))

    def test_evidence_labels(self):
        rows = [
            {"id": "component_deck", "status": "pass", "detail": "deck. Printed from the model."},
            {"id": "component_screw", "status": "pass", "detail": "screw. Verified on 2026-12-01: M3, A."},
            {"id": "electrical_load", "status": "manual", "detail": "Loads unresolved."},
            {"id": "motion_energy", "status": "manual", "detail": "Review loads."},
            {"id": "motion_track", "status": "pass", "detail": "Wheel centres 92 mm apart"},
        ]
        found = {r["id"]: r["evidence"] for r in decision.decide(snapshot(checks=rows), PLAN)["checks"]}
        self.assertEqual(
            found,
            {
                "component_deck": "From records",
                "component_screw": "Verified by reviewer",
                "electrical_load": "Missing",
                "motion_energy": "Estimated",
                "motion_track": "Measured in CAD",
            },
        )

    def test_surface_capabilities_and_labels(self):
        browser = decision.decide(snapshot(), PLAN, surface=decision.BROWSER)
        self.assertEqual([a["label"] for a in browser["actions"]], ["Review", "Inspect", "Export draft"])
        approved = decision.decide(snapshot(approved=True), PLAN, surface=decision.BROWSER)
        self.assertEqual(approved["actions"][-1]["label"], "Export files")
        self.assertEqual(approved["revision"], "Run 002 · approved")
        draft = decision.decide(snapshot(run=None, candidate=None, checks=[]), PLAN)
        self.assertEqual(draft["actions"][0]["label"], "Build")
        self.assertEqual(decision.amount(-0.0001, "mm"), "0 mm")
