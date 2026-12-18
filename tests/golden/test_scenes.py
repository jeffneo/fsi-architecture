"""Scene-level golden tests not yet built. Each is skipped until its phase builds the query; the answer keys already
exist (seed/answers/tiny.json) and are cross-checked by test_answer_keys.py. Built scenes: test_scene_a.py and
test_scene_b.py (Phase 1), test_scene_c.py and test_lake.py (Phase 2)."""

import pytest

PENDING = {
    "D": "Phase 3: features and models",
    "E": "Phase 4: GraphRAG with citations",
    "F": "Phase 5: pricing incident impact",
    "G": "Phase 6: ontology version diff",
}


@pytest.mark.parametrize("scene", list(PENDING))
def test_scene_against_answer_key(scene):
    pytest.skip(PENDING[scene])
