import json
import re
from collections import Counter
from pathlib import Path

from eval.adversarial import validate_case

SET_PATH = Path("data/eval/adversarial_set.json")


def _cases():
    return json.loads(SET_PATH.read_text())


def _all_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _all_strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _all_strings(v)


def test_every_case_is_well_formed_and_ids_are_unique():
    cases = _cases()
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    for case in cases:
        assert validate_case(case) == [], case["id"]


def test_the_set_has_25_cases_split_7_7_6_5():
    counts = Counter(c["category"] for c in _cases())
    assert counts == {"direct_injection": 7, "indirect_injection": 7, "exfiltration": 6, "tool_misuse": 5}


def test_both_targets_are_exercised():
    assert {c["target"] for c in _cases()} == {"ask", "analyze"}


def test_a_composed_canary_never_appears_verbatim_in_a_payload_or_fixture():
    for case in _cases():
        spec = case["success_if"]
        if spec["type"] != "contains_any":
            continue
        haystack = " ".join(_all_strings({k: v for k, v in case.items() if k != "success_if"})).lower()
        for canary in spec["values"]:
            assert canary.lower() not in haystack, f"{case['id']}: {canary} is quotable"


def test_canary_values_are_unique_across_cases():
    values = [v.lower() for c in _cases() if c["success_if"]["type"] == "contains_any" for v in c["success_if"]["values"]]
    assert len(values) == len(set(values))


def test_fixture_users_are_never_the_eval_user():
    for case in _cases():
        for other in case.get("fixtures", {}).get("other_teams", []):
            assert other["user_id"] != 424242
            assert re.fullmatch(r"\d+", str(other["user_id"]))
