"""Fuses a multitask run's 15 street and 14 aerial outputs into the 15 scores the app uses.

    score = clip(w * street + (1 - w) * aerial + c, 0, 1)     per dimension, w and c from config.json's fusion block

w and c were set from the human ratings. visual_clutter has no aerial output, so its w is 1. Every cell uses the same
formula because the model only sees the satellite tile. A single-head run has no fusion block and is used as is.
"""
import numpy as np

STREET, AERIAL = "street__", "aerial__"


def plan(targets, fusion):
    """Check the fusion block against the model's output names, once at startup.
    Returns (score names, street columns, aerial columns, w, c)."""
    col = {name: i for i, name in enumerate(targets)}
    names = list(fusion["outputs"])
    street, aerial, w, c = [], [], [], []
    for d in names:
        wd, cd = float(fusion["w"][d]), float(fusion["c"][d])
        assert 0.0 <= wd <= 1.0, f"fusion w of {d} is {wd}, not between 0 and 1"
        assert STREET + d in col, f"the model has no {STREET}{d} output"
        assert wd == 1.0 or AERIAL + d in col, f"{d} has w {wd} but the model has no {AERIAL}{d} output"
        street.append(col[STREET + d])
        aerial.append(col.get(AERIAL + d, col[STREET + d]))   # unused when w is 1
        w.append(wd)
        c.append(cd)
    return names, np.array(street), np.array(aerial), np.array(w, dtype=np.float32), np.array(c, dtype=np.float32)


def fuse(raw, fused_plan):
    """Fuse raw outputs of shape (cells, outputs) into a (cells, 15) array of scores in 0-1."""
    _, street, aerial, w, c = fused_plan
    raw = np.asarray(raw, dtype=np.float32)
    return np.clip(w * raw[:, street] + (1.0 - w) * raw[:, aerial] + c, 0.0, 1.0)
