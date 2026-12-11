"""fusion.py: a two-head run's 15 street + 14 aerial outputs become the 15 scores."""
import numpy as np
import pytest

import fusion

DIMS = ["tree_canopy", "water_access", "visual_clutter"]
TARGETS = ["street__tree_canopy", "street__water_access", "street__visual_clutter", "aerial__tree_canopy", "aerial__water_access"]
BLOCK = {"outputs": DIMS, "w": {"tree_canopy": 0.3, "water_access": 0.0, "visual_clutter": 1.0},
         "c": {"tree_canopy": -0.1, "water_access": 0.05, "visual_clutter": 0.2}}


def test_each_score_is_w_street_plus_1_minus_w_aerial_plus_c():
    raw = np.array([[0.8, 0.4, 0.5, 0.6, 0.2]])
    names, *_ = plan = fusion.plan(TARGETS, BLOCK)
    assert names == DIMS
    np.testing.assert_allclose(fusion.fuse(raw, plan)[0], [0.3 * 0.8 + 0.7 * 0.6 - 0.1, 0.2 + 0.05, 0.5 + 0.2], atol=1e-6)


def test_scores_are_clipped_to_0_1():
    raw = np.array([[0.05, 0.0, 0.95, 0.05, 0.0], [1.0, 1.0, 1.0, 1.0, 0.99]])
    out = fusion.fuse(raw, fusion.plan(TARGETS, BLOCK))
    assert out.min() >= 0.0 and out.max() <= 1.0
    assert out[0, 0] == 0.0 and out[0, 2] == 1.0


def test_the_outputs_follow_the_order_of_the_fusion_block_not_of_the_model():
    block = dict(BLOCK, outputs=["visual_clutter", "tree_canopy", "water_access"])
    raw = np.array([[0.8, 0.4, 0.5, 0.6, 0.2]])
    np.testing.assert_allclose(fusion.fuse(raw, fusion.plan(TARGETS, block))[0], [0.7, 0.56, 0.25], atol=1e-6)


def test_a_dimension_without_an_aerial_output_needs_w_1():
    block = dict(BLOCK, w=dict(BLOCK["w"], visual_clutter=0.5))
    with pytest.raises(AssertionError, match="no aerial__visual_clutter"):
        fusion.plan(TARGETS, block)


def test_a_dimension_the_model_does_not_predict_is_refused():
    block = dict(BLOCK, outputs=DIMS + ["grassland"], w=dict(BLOCK["w"], grassland=0.5), c=dict(BLOCK["c"], grassland=0.0))
    with pytest.raises(AssertionError, match="no street__grassland"):
        fusion.plan(TARGETS, block)
