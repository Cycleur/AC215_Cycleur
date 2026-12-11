"""How a two-head (multitask) model's outputs become the 15 scores the app uses.

A multitask run predicts 15 street-view scores (street__*) and 14 aerial scores (aerial__*, no visual_clutter) from the
same satellite tile. Its config.json then carries a "fusion" block, fixed from the human ratings
("多任务模型流程计划", hand-set w and the deployed c of 2026-12-08):

    score = clip(w * street + (1 - w) * aerial + c, 0, 1)     per dimension, w and c from the fusion block
    visual_clutter has no aerial score: w = 1, so it is clip(street + c, 0, 1)

Every cell gets this same formula: the model only ever sees the satellite tile, so there is no "has street photos" case.
A single-head run (no fusion block) returns its 15 outputs unchanged.
"""
import numpy as np

STREET, AERIAL = "street__", "aerial__"


def plan(targets, fusion):
    """targets: the model's output names, in output order. fusion: the config's fusion block.
    Returns (names of the 15 scores, street column, aerial column or None, w, c) as arrays, checked once at startup."""
    col = {name: i for i, name in enumerate(targets)}
    names = list(fusion["outputs"])
    street, aerial, w, c = [], [], [], []
    for d in names:
        wd, cd = float(fusion["w"][d]), float(fusion["c"][d])
        assert 0.0 <= wd <= 1.0, f"fusion w of {d} is {wd}, not between 0 and 1"
        assert STREET + d in col, f"the model has no {STREET}{d} output"
        assert wd == 1.0 or AERIAL + d in col, f"{d} has w {wd} but the model has no {AERIAL}{d} output"
        street.append(col[STREET + d])
        aerial.append(col.get(AERIAL + d, col[STREET + d]))   # w = 1: the aerial column is not used
        w.append(wd)
        c.append(cd)
    return names, np.array(street), np.array(aerial), np.array(w, dtype=np.float32), np.array(c, dtype=np.float32)


def fuse(raw, fused_plan):
    """raw: (cells, model outputs) array. Returns (cells, 15) array of the fused scores, 0-1."""
    _, street, aerial, w, c = fused_plan
    raw = np.asarray(raw, dtype=np.float32)
    return np.clip(w * raw[:, street] + (1.0 - w) * raw[:, aerial] + c, 0.0, 1.0)
