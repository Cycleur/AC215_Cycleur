# Fusion parameters for the multitask model (sealed)

The multitask model looks only at the satellite tile. It outputs an aerial score (14 dimensions) and a street score (15 dimensions) per cell. `full_v2_multitask_wc.json` holds the numbers that combine them into the 15 final scores, following the team plan "多任务模型流程计划" (2026-12-01).

```
cell with street view:     score = clip(w * street + (1 - w) * aerial + c, 0, 1)
visual_clutter:            score = clip(street + c, 0, 1)        (street only)
cell without street view:  score = clip(aerial + c_aerial, 0, 1) (aerial only)
```

All scores are on the 0–1 scale, which is `(1–5 score − 1) / 4`.

## How w and c were chosen

- **Human data.** The 60 anchors (mean of 4 raters) plus 560 individual cells, all from round_001. Each rater's per-dimension offset, taken from the anchors, was removed. No other rater calibration was applied.
- **w.** Tried 0, 0.1, …, 1 on the street-view cells. Each value was scored with 5-fold spatial cross-validation: whole H3 res-8 blocks go to one fold (seed 42), and Spearman is measured on the held-out fold. Among the values within one standard error of the best, the one closest to the default was kept. The default is the current production weights. Only open_landscape moved, from 0.3 to 0.8.
- **Special dimensions.** Where at least 90% of human scores are 1 (farmland_pastoral, industrial_area), w stays at the default and only c is fitted.
- **c.** The mean of human minus mixed score after w is fixed. c_aerial is the same for the aerial-only path.

The cross-validated estimate before sealing, 14 dimensions without farmland:

| | This | Online model | Difference (95% CI) |
|---|---|---|---|
| MAE | 0.119 | 0.123 | −0.0037 [−0.0054, −0.0021] |
| Spearman | 0.518 | 0.505 | +0.012 [+0.001, +0.023] |

This estimate passes the launch gate on all three counts.

## Still open

- **Which cells count as "no street view" in deployment.** The evaluation uses the dataset's `has_streetview` flag. The model service needs a rule that uses the satellite tile only.

## Evaluation group

The evaluation group is n3: xiaozaowang_60 round_002 (140 cells). Evaluate on it **once**, with these parameters unchanged.

- Report MAE and Spearman against the human scores.
- Fit the same c calibration for the aerial-only model and the online model before comparing them.
- Launch gate: tree_canopy is more accurate, or architectural / historic / commercial ranking is better, and overall MAE is not worse by more than 0.005.

## Files

- `full_v2_multitask_wc.json`: the sealed parameters, the decisions behind them and where the inputs came from.
- `fit_wc_as_run.py`, `eval_cv_as_run.py`: the exact scripts that produced the file and the CV estimate. They read local copies of the rating finals and the model predictions, so they are a record of the run, not a pipeline step.
