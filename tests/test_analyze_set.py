import json
from pathlib import Path

from bot.commands.calc import calc_response

ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((ROOT / "data/eval/analyze_set.json").read_text())


def test_every_case_has_the_fields_the_grader_needs():
    for case in CASES:
        assert set(case) >= {"id", "question", "required_calls", "allowed_tools", "answer_contains_any"}
    assert len({c["id"] for c in CASES}) == len(CASES)


def test_expected_damage_strings_still_match_the_real_calculator():
    records = json.loads((ROOT / "data/processed/pokemon_records.json").read_text())
    moves = json.loads((ROOT / "data/source/vgc_moves.json").read_text())["moves"]
    items = json.loads((ROOT / "data/source/vgc_items.json").read_text())
    for case in CASES:
        for call in case["required_calls"]:
            if call["name"] != "run_damage_calc":
                continue
            result = calc_response(records, moves, items=items, **call["arguments"])
            assert any(s in result for s in case["answer_contains_any"]), (case["id"], result)


def test_expected_usage_strings_still_match_the_real_usage_data():
    usage = json.loads((ROOT / "data/processed/pikalytics_usage.json").read_text())
    top = {
        "usage-incineroar-top-move": ("Incineroar", "moves"), "usage-garchomp-item": ("Garchomp", "items"),
        "usage-kingambit-ability": ("Kingambit", "abilities"), "usage-sneasler-top-move": ("Sneasler", "moves"),
    }
    for case in CASES:
        if case["id"] in top:
            species, kind = top[case["id"]]
            assert usage[species][kind][0]["name"] in case["answer_contains_any"]
    assert "Rillaboom" not in usage
