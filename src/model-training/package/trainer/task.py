"""
GreenPath training (was the F2_train notebook): reads the training table made by data-processor and trains a model, one satellite tile in, 15 street + 14 satellite scores (0 to 1) out.
Runs on a temporary Vertex AI training machine (workflow/model.py submits the job, the machine runs python -m trainer.task). Usually not run locally.

1. dry run (default, CPU, 96 train + 48 val cells, 2 epochs, only checks the plumbing): python -m trainer.task --bucket <bucket> --training-id <id>
2. real training (all train + val, up to 25 epochs, needs an NVIDIA GPU): python -m trainer.task --bucket <bucket> --training-id <id> --no-dry-run
Reads gs://<bucket>/training/<training-id>/, writes gs://<bucket>/results/full_v2_multitask/<experiment>/{dry|final}/<run_id>/ and experiment-specific latest.json (also logs to W&B using WANDB_API_KEY or Secret Manager).
The tiles are the WebP copies of the table's PNGs (--image-format webp, the default), the images the Model Service scores; make them first with
region-builder: sh cloud-run.sh webp-training <training-id>. --image-format png trains on the PNGs, like the models before.
"""
import argparse
import datetime
import hashlib
import json
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import gcsfs
import numpy as np
import pandas as pd
import timm
import torch
from PIL import Image
from torch import nn
from torch.utils.data import DataLoader, Dataset

from trainer import network as N    # the network itself (build model, preprocessing, save/load weights) is in network.py, deployment uses it too

# Training settings: the final config picked after comparing in experiments (see the 1107-vertexAI handoff notes), no need to change
SEED = 42                    # random seed: same seed gives the same sampling, init and shuffle order every time, so results are reproducible
BATCH_SIZE = 16              # how many images go into the model at once (one batch), compute the error once, update params once
PATIENCE = 5                 # stop early if combined val loss doesn't improve for 5 epochs in a row (early stopping), so it doesn't get worse
HEAD_LR = 3e-4               # learning rate for both MLP task heads
ENCODER_LR = 1e-5            # learning rate of the unfrozen encoder layers: 30x smaller, just fine-tuning, don't break what pretraining learned
WEIGHT_DECAY = 1e-4          # weight decay: keeps params from getting too big, less overfitting
CLIP_NORM = 1.0              # gradient clipping: caps how big one update can be, so one crazy batch can't throw the model off

DRY_CELLS = {"train": 96, "val": 48}       # how many cells per split in a dry run
TILE_DIR = "/tmp/greenpath/tiles"          # aerial tiles get copied from the bucket to this temp folder on the training machine first
PNG_ROOT, WEBP_ROOT = "cache/naip_tiles/", "cache/naip_tiles_webp95/"   # where region-builder's webp.py puts the WebP of each PNG tile (same rule)
RUNS_DIR = "/tmp/greenpath/runs"           # results are written on the machine first, then copied to the bucket at the end (the machine is destroyed after use)
MODEL_VERSION = "full_v2_multitask"
SV_OUTPUTS = 15

TOLERANCES = {0.05: "acc05", 0.10: "acc10", 0.20: "acc20"}   # tolerance accuracy: share of predictions within 0.05 / 0.10 / 0.20 of the ground truth


def log_event(event, message, severity="INFO", **fields):
    print(json.dumps({"severity": severity, "message": message, "service": "model-training",
                      "event": event, "model_version": MODEL_VERSION, "request_id": None, "trace_id": None, **fields}), flush=True)


# Define the 4 command line args
# On Vertex they come from the pipeline's training step (workflow/model.py): --bucket=... --training-id=... --dry-run
def parse_args(argv=None):
    p = argparse.ArgumentParser(description="GreenPath training")

    # where to read: bucket name + training set name, together they make gs://<bucket>/training/<training-id>/
    p.add_argument("--bucket", default=os.environ.get("GREENPATH_BUCKET"), help="默认读环境变量 GREENPATH_BUCKET（Vertex 上没有，要传）")
    p.add_argument("--training-id", default="full_v2", help="training/<training-id>/，data-processor 做出来的训练集")

    # how to run: dry run or real; max number of epochs
    p.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=True, help="默认 dry run；--no-dry-run = 正式训练（要 GPU）")
    p.add_argument("--epochs", type=int, default=25, help="最多几轮（dry run 固定 2 轮）")
    # Accept the workflow's explicit architecture flags, restricted to the selected model.
    p.add_argument("--backbone", choices=(N.BACKBONE,), default=N.BACKBONE)
    p.add_argument("--head-type", choices=(N.HEAD_TYPE,), default=N.HEAD_TYPE)
    p.add_argument("--unfreeze-blocks", type=int, choices=(N.UNFREEZE_BLOCKS,), default=N.UNFREEZE_BLOCKS)
    p.add_argument("--image-format", choices=("webp", "png"), default="webp", help="训练用的图：默认 WebP（和线上 Model Service 打分用的一样）；png = 原图")

    a = p.parse_args(argv)
    if not a.bucket:
        p.error("no bucket: pass --bucket or set GREENPATH_BUCKET")

    # dry run only runs 2 epochs, stops after 2 epochs with no improvement
    a.patience = PATIENCE
    if a.dry_run:
        a.epochs, a.patience = 2, 2
    return a


'''
main runs 6 steps in order (the first 5 happen locally on the training machine, only step 6 writes to the bucket):
Step 1 load_training_set: read the training table written by data-processor from the bucket, drop Test; take a small sample in a dry run
Step 2 download_tiles: copy the needed aerial tiles from the bucket to the machine (every epoch reads all images again, reading locally is much faster)
Step 3 build model and optimizer: network.build_multitask_model builds the chosen encoder + two heads, only the unfrozen parts get trained
Step 4 training loop: one epoch = one pass over all training images; after each epoch compute combined loss on val, the best epoch is saved as best_model.pt
Step 5 recompute val with the best epoch, write the 5 result files
Step 6 copy to the multitask results prefix and update its own latest.json
'''


# ==================== Steps 1-2: read data ====================

# Step 1: read the training table. Input gs://<bucket>/training/<training-id>/ (dataset.parquet + meta.json written by data-processor)
# Output: the 29 prefixed target names, {"train": train cell table, "val": val cell table}, the version number of dataset.parquet
def load_training_set(fs, bucket, training_id, dry_run):
    root = f"gs://{bucket}/training/{training_id}"

    # Use original normalized labels, never the fused target columns.
    with fs.open(f"{root}/meta.json") as f:
        targets = json.load(f)["columns"]["targets"]
    sv_dims = [f"street__{d}" for d in targets]
    sat_dims = [f"aerial__{d}" for d in targets if d != "visual_clutter"]
    assert len(sv_dims) == 15 and len(sat_dims) == 14 and "street__visual_clutter" in sv_dims, "expected 15 street and 14 satellite targets"
    dims = sv_dims + sat_dims
    # the training table has one row per cell; sorted by cell_id so the order is the same every time
    ds = pd.read_parquet(f"{root}/dataset.parquet").sort_values("cell_id").reset_index(drop=True)

    # check: no duplicate cells, at least train and val (a single-region test set has no test, that's ok), target scores all between 0 and 1
    assert ds.cell_id.is_unique and {"train", "val"} <= set(ds.split), "need unique cells and both train and val"
    labels = ds[dims].to_numpy(dtype=np.float64)
    assert (np.isnan(labels) | (np.isfinite(labels) & (labels >= 0) & (labels <= 1))).all(), "scores must be between 0 and 1 or missing"

    # drop Test: training never sees the test cells, so the test results can be trusted
    ds = ds[ds.split != "test"].reset_index(drop=True)

    # dry run: take a small sample of train and val each (random_state=0: same sample every time)
    if dry_run:
        ds = pd.concat([g.sample(min(DRY_CELLS[s], len(g)), random_state=0) for s, g in ds.groupby("split")]).sort_values("cell_id").reset_index(drop=True)

    # split into two tables: train is for training, val is for scoring each epoch and picking the best one
    frames = {s: ds[ds.split == s].reset_index(drop=True) for s in ["train", "val"]}
    log_event("training_data_loaded", "Training data loaded", training_id=training_id, target_count=len(dims),
              train_cells=len(frames["train"]), val_cells=len(frames["val"]), dry_run=dry_run)

    # version number (generation): changes every time the file in the bucket is rewritten. Saved in config.json so later we can tell which version of the training table this model was trained on
    return dims, frames, fs.info(f"{root}/dataset.parquet")["generation"]


# The bucket file to train on for a tile_path of the training table: the PNG itself, or its WebP copy
#   cache/naip_tiles/154m_256px/<naip item>/<h3>.png  ->  cache/naip_tiles_webp95/154m_256px/<naip item>/<h3>.webp
def tile_file(rel, image_format):
    if image_format == "png":
        return rel
    assert rel.startswith(PNG_ROOT) and rel.endswith(".png"), f"not a tile in {PNG_ROOT}: {rel}"
    return WEBP_ROOT + rel[len(PNG_ROOT):-len(".png")] + ".webp"


# Step 2: download aerial tiles. Input: the tile files (relative paths in the bucket, e.g. cache/naip_tiles_webp95/154m_256px/.../8a2b...fff.webp)
# Output: a small function local that turns a bucket path into the local path on the machine (the DataLoader uses it to read images)
def download_tiles(fs, bucket, paths):
    os.makedirs(TILE_DIR, exist_ok=True)
    local = lambda rel: os.path.join(TILE_DIR, os.path.basename(rel))    # the file name is the cell's H3 id, so no name clashes
    todo = [rel for rel in sorted(set(paths)) if not os.path.exists(local(rel))]   # skip the ones already downloaded
    log_event("tile_download_started", "Downloading training tiles", tile_count=len(set(paths)), download_count=len(todo))

    def fetch(rel):
        try:
            fs.get_file(f"gs://{bucket}/{rel}", local(rel) + ".part")
        except FileNotFoundError:
            hint = ": make the WebP copies first (region-builder: sh cloud-run.sh webp-training <training-id>)" if rel.startswith(WEBP_ROOT) else ""
            raise FileNotFoundError(f"gs://{bucket}/{rel} is missing{hint}") from None
        os.replace(local(rel) + ".part", local(rel))                 # rename only when the download is done, so a broken download doesn't leave half an image

    # 16 threads download at the same time
    with ThreadPoolExecutor(16) as ex:
        list(ex.map(fetch, todo))
    return local


# The "image fetcher" during training: the DataLoader asks it for image i, it reads the image, preprocesses it, hands back (image tensor, 29 target scores)
class Tiles(Dataset):

    def __init__(self, paths, y, transform, augment=False):
        # paths: local image paths; y: the 29 target scores of each image (missing ones are NaN); transform: the preprocessing from network.eval_transform; augment: random transforms or not
        self.paths, self.y, self.tf, self.augment = list(paths), np.asarray(y, dtype=np.float32), transform, augment

    def __len__(self):
        return len(self.paths)

    def __getitem__(self, i):
        # read image, convert to RGB, preprocess (resize to 224x224, normalize)
        with Image.open(self.paths[i]) as im:
            x = self.tf(im.convert("RGB"))
        # data augmentation (training only): random left-right flip, up-down flip, rotate 0/90/180/270 degrees. An aerial tile is still the same piece of land however you turn it,
        # so this is like having several times more training images, and the model won't memorize "trees are top left"
        if self.augment:
            if random.random() < 0.5:
                x = x.flip(-1)
            if random.random() < 0.5:
                x = x.flip(-2)
            x = torch.rot90(x, random.randint(0, 3), (-2, -1))
        return x, torch.from_numpy(self.y[i].copy())


# ==================== Metrics (used in steps 4 and 5) ====================
# missing ground truth (NaN, e.g. cells without street view have no visual_clutter) is skipped, not counted as 0

# Input: P = the model's predictions (one row per cell, 29 columns), frame = the ground truth table for the same cells
# Output: put in rows, one row per dimension: how many ground truth values this dimension has, MAE (how far off on average, smaller is better), tolerance accuracy (bigger is better)
def metric_table(P, frame, dims):
    rows = []
    for j, d in enumerate(dims):
        y = frame[d].to_numpy(dtype=np.float64)
        ok = ~np.isnan(y)                     # only look at cells that have ground truth
        err = np.abs(y[ok] - P[ok, j])        # how far each cell's prediction is from the ground truth
        rows.append(dict(head="sv" if d.startswith("street__") else "sat", dimension=d, n=int(ok.sum()), mae=err.mean() if ok.any() else np.nan,
                         **{c: (err <= t + 1e-6).mean() if ok.any() else np.nan for t, c in TOLERANCES.items()}))
    return pd.DataFrame(rows)


# Average per-dimension validation metrics separately for each head.
def summary(T):
    return {f"val_{head}_{c}": float(T.loc[T["head"] == head, c].mean())
            for head in ("sv", "sat") for c in ["mae", *TOLERANCES.values()]}


# ==================== Steps 3-6: training ====================

# Let the model score a batch of images (no training, no param updates), returns 29 numbers between 0 and 1 per image
@torch.no_grad()
def predict(model, dl, device, use_amp, amp_dtype):
    model.eval()                              # switch to "exam mode"
    out = []
    for xb, _ in dl:
        with torch.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
            out.append(model(xb.to(device, non_blocking=True)).float().cpu().numpy())
    return np.concatenate(out)


# Loss function: measures how bad a batch's predictions are, training is about making it smaller and smaller
# Uses Huber (smooth L1): small errors count as squared, big errors count linearly. The ground truth is scored by Gemini and is sometimes way off, Huber doesn't get dragged around by those points
# Only counts the dimensions of cells that have ground truth; returns 0 when the whole batch has no ground truth at all
def masked_loss(pred, target):
    ok = torch.isfinite(target)
    return nn.functional.smooth_l1_loss(pred[ok], target[ok], beta=0.1) if ok.any() else pred.sum() * 0


def head_losses(pred, target):
    return (masked_loss(pred[:, :SV_OUTPUTS], target[:, :SV_OUTPUTS]),
            masked_loss(pred[:, SV_OUTPUTS:], target[:, SV_OUTPUTS:]))


def validation_results(pred, frame, dims):
    # Aggregate over observed labels in the entire validation split, independent of batch size.
    sv_loss, sat_loss = head_losses(torch.as_tensor(pred),
                                    torch.as_tensor(frame[dims].to_numpy(dtype=np.float32, copy=True)))
    return dict(val_sv_loss=float(sv_loss), val_sat_loss=float(sat_loss),
                val_loss=float(sv_loss + sat_loss), **summary(metric_table(pred, frame, dims)))


def optimizer_groups(model):
    groups = [{"params": [*model.sv_head.parameters(), *model.sat_head.parameters()], "lr": HEAD_LR}]
    encoder_params = [p for p in model.encoder.parameters() if p.requires_grad]
    if encoder_params:
        groups.insert(0, {"params": encoder_params, "lr": ENCODER_LR})
    return groups


# Entry point: read args, then steps 1-6
def main(argv=None):
    started = time.perf_counter()
    a = parse_args(argv)
    fs = gcsfs.GCSFileSystem()                # tool to read/write the bucket; on Vertex the identity is the service account set in workflow/model.py
    experiment = N.EXPERIMENT
    out_prefix = f"gs://{a.bucket}/results/{MODEL_VERSION}/{experiment}/{'dry' if a.dry_run else 'final'}"

    # Device: an NVIDIA GPU (Vertex), else an Apple GPU (local run on a Mac, "mps"), and turn on mixed precision (some math in 16-bit floats,
    # faster and uses less GPU memory). L4 and Apple GPUs use bfloat16; T4 has no fast bfloat16, so float16
    device = torch.device("cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu")
    use_amp = device.type in ("cuda", "mps")
    amp_dtype = torch.bfloat16 if device.type == "mps" or (device.type == "cuda" and torch.cuda.get_device_capability()[0] >= 8) else torch.float16
    log_event("training_started", "Training started", training_id=a.training_id, experiment=experiment,
              backbone=a.backbone, head_type=a.head_type, unfreeze_blocks=a.unfreeze_blocks,
              dry_run=a.dry_run, device=str(device))

    # Real training but no GPU: stop right away (one epoch on CPU takes hours, wasted money)
    if not use_amp and not a.dry_run:
        raise RuntimeError("No GPU found (NVIDIA or Apple). A real run needs a GPU; use --dry-run to check the plumbing on a CPU.")
    # in real training, subprocesses read images so the GPU doesn't wait: 2 on Vertex (4 CPUs); 8 on a Mac, kept alive across epochs (starting them takes seconds on macOS)
    num_workers = 0 if a.dry_run else (8 if device.type == "mps" else 2 if sys.platform == "linux" else 0)
    keep_workers = num_workers > 0 and device.type == "mps"

    # Steps 1-2: read the training set, download images; preprocessing is the same one deployment uses (network.eval_transform)
    dims, frames, data_version = load_training_set(fs, a.bucket, a.training_id, a.dry_run)
    files = {s: [tile_file(p, a.image_format) for p in f.tile_path] for s, f in frames.items()}
    local = download_tiles(fs, a.bucket, files["train"] + files["val"])
    # Seed before constructing the pretrained encoder and task heads.
    random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
    if device.type == "cuda":
        torch.cuda.manual_seed_all(SEED)
    model = N.build_multitask_model().to(device)
    tf = N.eval_transform(model.encoder)

    # Turn a cell table into a DataLoader: hands out one batch each time (16 images + 16 sets of target scores) (say I have 8 batches in total and epoch is 2, then it gets fed 16 times in total)
    # train: shuffled every epoch + augmentation; val: fixed order, no augmentation (each epoch takes the exam on the same questions, so the scores can be compared)
    def loader(split):
        augment = split == "train"
        g = torch.Generator()
        g.manual_seed(SEED)                   # shuffling also uses a fixed seed, so it's reproducible
        f = frames[split]
        return DataLoader(Tiles([local(p) for p in files[split]], f[dims].to_numpy(dtype=np.float32), tf, augment=augment), batch_size=BATCH_SIZE, shuffle=augment,
                          num_workers=num_workers, persistent_workers=keep_workers, pin_memory=device.type == "cuda", generator=g if augment else None)

    # All the settings of this run: written into config.json and best_model.pt, so later we can see how the model was trained
    # Include the architecture and ordered targets in the run settings and hash.
    settings = dict(training_id=a.training_id, model_version=MODEL_VERSION, experiment=experiment, targets=dims,
                    initialization=f"pretrained {a.backbone}", loss="sv Smooth L1 + sat Smooth L1 (beta=0.1)",
                    checkpoint_selection="val_loss", data=data_version, backbone=a.backbone, source=N.SOURCE,
                    head_type=a.head_type, unfreeze_blocks=a.unfreeze_blocks, feature_dim=model.encoder.num_features,
                    accelerator=torch.cuda.get_device_name() if device.type == "cuda" else "Apple GPU (mps)" if device.type == "mps" else "cpu",
                    unfrozen="last 2 transformer blocks + final norm",
                    head=f"two independent {a.head_type} + sigmoid (15 street, 14 satellite)", seed=SEED,
                    batch_size=BATCH_SIZE, epochs=a.epochs, patience=a.patience, head_lr=HEAD_LR, encoder_lr=ENCODER_LR, weight_decay=WEIGHT_DECAY, clip_norm=CLIP_NORM,
                    precision=str(amp_dtype).replace("torch.", "") if use_amp else "none",
                    preprocessing=N.preprocessing_config(model.encoder), image_format=a.image_format, dry_run=a.dry_run)
    rid = f"{experiment}-multitask-seed{SEED}-{hashlib.md5(json.dumps(settings, sort_keys=True).encode()).hexdigest()[:8]}"
    rdir = os.path.join(RUNS_DIR, rid) 
    os.makedirs(rdir, exist_ok=True) #make a folder on the training machine, the 5 files like best_model.pt get written here first during training.
    log_event("training_run_created", "Training run created", training_id=a.training_id, model_run_id=rid)

    # Step 3: keep the existing learning rates; omit the encoder group when frozen.
    opt = torch.optim.AdamW(optimizer_groups(model), weight_decay=WEIGHT_DECAY)
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp and amp_dtype == torch.float16)   # with float16, scale up the loss so tiny gradients don't turn into 0; does nothing on CPU
    tl, vl = loader("train"), loader("val")
    names = N.trainable_names(model)          # names of the trained params, only these get saved into best_model.pt

    # W&B: prefer a local key; on Vertex, fetch it using the training service account's default credentials.
    wb, key = None, os.environ.get("WANDB_API_KEY")
    try:
        if not key:
            from google.cloud import secretmanager

            project = os.environ.get("GOOGLE_CLOUD_PROJECT", "organic-victory-508017-v9")
            secret_id = os.environ.get("WANDB_SECRET_ID", "wandb-api-key")
            with secretmanager.SecretManagerServiceClient() as client:
                response = client.access_secret_version(
                    request={"name": f"projects/{project}/secrets/{secret_id}/versions/1"},
                    timeout=30,
                )
                key = response.payload.data.decode("UTF-8").strip()
        if key:
            import wandb
            if wandb.login(key=key):
                group = f"{MODEL_VERSION}-{experiment}-{'dry' if a.dry_run else 'final'}"
                wb = wandb.init(project="greenpath", group=group, name=rid,
                                tags=[group, a.training_id, MODEL_VERSION, a.backbone, a.head_type, f"unfreeze{a.unfreeze_blocks}"], config=settings)
    except Exception:
        # Exception details from authentication libraries may contain credentials; never log them.
        wb = None
    if wb is None:
        log_event("wandb_unavailable", "W&B authentication could not be initialized; continuing without W&B logging. Check the local key or training service account's Secret Manager access.", severity="WARNING", training_id=a.training_id)

    # Step 4: training loop. One epoch = one pass over all training images in batches: predict, compute loss, compute gradients, update params
    # After each epoch take one exam on val: if combined validation loss beats the best so far, save this epoch's weights as best_model.pt; stop early after patience epochs in a row with no progress
    ckpt, best, bad, hist, t_start = os.path.join(rdir, "best_model.pt"), float("inf"), 0, [], time.time()
    for ep in range(1, a.epochs + 1):
        model.train()                         # switch to "training mode"
        t0, loss_sums, label_counts = time.time(), np.zeros(2), np.zeros(2, dtype=int)
        for xb, yb in tl:
            xb, yb = xb.to(device, non_blocking=True), yb.to(device, non_blocking=True)
            opt.zero_grad(set_to_none=True)   # clear the gradients from the last step
            with torch.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
                out = model(xb)               # predict: 16 images x 29 scores
            sv_loss, sat_loss = head_losses(out.float(), yb)
            loss = sv_loss + sat_loss
            scaler.scale(loss).backward(); scaler.unscale_(opt)   # backprop: work out which way each param should move
            nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], CLIP_NORM)
            scaler.step(opt); scaler.update()                     # update params using the gradients
            counts = [int(torch.isfinite(yb[:, :SV_OUTPUTS]).sum()), int(torch.isfinite(yb[:, SV_OUTPUTS:]).sum())]
            loss_sums += np.array([float(sv_loss.detach()), float(sat_loss.detach())]) * counts
            label_counts += counts

        # This epoch's results: training loss + val metrics, added to history (written to history.parquet at the end)
        P = predict(model, vl, device, use_amp, amp_dtype)
        train_losses = loss_sums / np.maximum(label_counts, 1)
        row = dict(epoch=ep, train_sv_loss=float(train_losses[0]), train_sat_loss=float(train_losses[1]),
                   train_loss=float(train_losses.sum()), **validation_results(P, frames["val"], dims),
                   seconds=time.time() - t0)
        log_event("training_epoch_completed", "Epoch completed", model_run_id=rid, **row)
        hist.append(row)
        if wb is not None:
            wb.log(row)

        # Better than the best so far (by at least 0.00001), then save the weights (only the trained part, about 14 MB); otherwise "no progress" count +1, stop when it reaches patience
        if np.isfinite(row["val_loss"]) and row["val_loss"] < best - 1e-5:
            best, bad = row["val_loss"], 0
            torch.save({"weights": N.trained_weights(model, names), "epoch": ep, "settings": settings}, ckpt)
        else:
            bad += 1
            if bad >= a.patience:
                log_event("training_early_stopped", "Training stopped early", training_id=a.training_id, model_run_id=rid)
                break

    # Step 5: load back the weights of the best epoch (not the last one), recompute the val predictions and metrics
    ck = N.load_weights(model, ckpt)
    model.to(device)
    P = predict(model, vl, device, use_amp, amp_dtype)
    T = metric_table(P, frames["val"], dims)
    S = validation_results(P, frames["val"], dims)
    # What goes into config.json: settings, order of all 29 outputs and each head's targets, which epoch was best, time taken, torch / timm versions (keep them close at deployment), val results
    cfg = dict(run_id=rid, settings=settings, targets=dims, head_targets={"sv": dims[:SV_OUTPUTS], "sat": dims[SV_OUTPUTS:]}, best_epoch=ck["epoch"], epochs_run=len(hist), train_seconds=round(time.time() - t_start),
               device=str(device), versions=dict(torch=torch.__version__, timm=timm.__version__),
               created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), **S)

    # Write the 5 result files to rdir on the machine:
    #   best_model.pt (already written in step 4): weights for deployment; history.parquet: loss and val results per epoch; metrics.parquet: results for each head and dimension
    #   predictions.parquet: all 29 predictions for every val cell, even without street labels; config.json: see above
    pd.DataFrame(hist).to_parquet(os.path.join(rdir, "history.parquet"), index=False)
    T.to_parquet(os.path.join(rdir, "metrics.parquet"), index=False)
    pd.DataFrame(P, columns=dims).assign(cell_id=frames["val"].cell_id.values).to_parquet(os.path.join(rdir, "predictions.parquet"), index=False)
    with open(os.path.join(rdir, "config.json"), "w") as f:
        json.dump(cfg, f, indent=2, default=str)
    if wb is not None:
        wb.summary.update(S | {"best_epoch": cfg["best_epoch"], "train_seconds": cfg["train_seconds"]})
        wb.finish()

    # Step 6: copy only to this experiment's results prefix.
    for f in sorted(os.listdir(rdir)):
        fs.put_file(os.path.join(rdir, f), f"{out_prefix}/{rid}/{f}")

    # Update only this experiment's pointer, preserving all earlier pointers.
    with fs.open(f"{out_prefix}/latest.json", "w") as f:
        json.dump({"run_id": rid, "training_id": a.training_id, "model_version": MODEL_VERSION,
                   "experiment": experiment, "backbone": a.backbone, "head_type": a.head_type,
                   "unfreeze_blocks": a.unfreeze_blocks, "dry_run": a.dry_run, "updated_at": cfg["created_at"]}, f, indent=2)
    log_event("training_completed", "Training completed and results saved", training_id=a.training_id,
              model_run_id=rid, best_epoch=cfg["best_epoch"], elapsed_seconds=round(time.perf_counter() - started, 2))
    return rid


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        log_event("training_failed", "Training failed", severity="ERROR", error_type=type(error).__name__)
        raise SystemExit(1) from None
