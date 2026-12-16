"""
Trains the multitask model on data-processor's training table: one satellite tile in, 15 street and 14 satellite
scores (0 to 1) out. Runs on a Vertex AI training machine started by workflow/model.py, rarely locally.

    python -m trainer.task --bucket <bucket> --training-id <id>                 dry run on CPU, 96 train + 48 val cells, 2 epochs
    python -m trainer.task --bucket <bucket> --training-id <id> --no-dry-run    real run on a GPU, up to 25 epochs

Reads gs://<bucket>/training/<training-id>/ and writes gs://<bucket>/results/full_v2_multitask/<experiment>/{dry|final}/<run_id>/
plus that experiment's latest.json, logging to W&B when a key is available. It trains on the WebP tiles the model service
scores, so make them first with region-builder (sh cloud-run.sh webp-training <training-id>), or pass --image-format png.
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

from trainer import network as N    # model, preprocessing and weights; the model service uses the same file

# Final settings, chosen in the experiments described in the 1107-vertexAI handoff notes
SEED = 42                    # fixes sampling, init and shuffle order, so runs are reproducible
BATCH_SIZE = 16
PATIENCE = 5                 # early stopping after 5 epochs without a better combined val loss
HEAD_LR = 3e-4               # learning rate for both MLP task heads
ENCODER_LR = 1e-5            # 30x lower for the unfrozen encoder blocks, to keep what pretraining learned
WEIGHT_DECAY = 1e-4
CLIP_NORM = 1.0              # gradient clipping, so one bad batch cannot throw the model off

DRY_CELLS = {"train": 96, "val": 48}       # how many cells per split in a dry run
TILE_DIR = "/tmp/greenpath/tiles"          # local copy of the tiles on the training machine
PNG_ROOT, WEBP_ROOT = "cache/naip_tiles/", "cache/naip_tiles_webp95/"   # region-builder's webp.py mirrors each PNG under WEBP_ROOT
RUNS_DIR = "/tmp/greenpath/runs"           # results go here first, then to the bucket, since the machine is deleted afterwards
MODEL_VERSION = "full_v2_multitask"
SV_OUTPUTS = 15

TOLERANCES = {0.05: "acc05", 0.10: "acc10", 0.20: "acc20"}   # tolerance accuracy: share of predictions within 0.05 / 0.10 / 0.20 of the ground truth


def log_event(event, message, severity="INFO", **fields):
    print(json.dumps({"severity": severity, "message": message, "service": "model-training",
                      "event": event, "model_version": MODEL_VERSION, "request_id": None, "trace_id": None, **fields}), flush=True)


# On Vertex the arguments come from the pipeline's training step in workflow/model.py
def parse_args(argv=None):
    p = argparse.ArgumentParser(description="GreenPath training")

    # Input is gs://<bucket>/training/<training-id>/
    p.add_argument("--bucket", default=os.environ.get("GREENPATH_BUCKET"), help="默认读环境变量 GREENPATH_BUCKET（Vertex 上没有，要传）")
    p.add_argument("--training-id", default="full_v2", help="training/<training-id>/，data-processor 做出来的训练集")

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

    # A dry run trains 2 epochs with a patience of 2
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


# Reading the data

# Read data-processor's dataset.parquet and meta.json. Returns the 29 prefixed target names, {"train": cells, "val": cells}
# and the GCS generation of dataset.parquet.
def load_training_set(fs, bucket, training_id, dry_run):
    root = f"gs://{bucket}/training/{training_id}"

    # Use original normalized labels, never the fused target columns.
    with fs.open(f"{root}/meta.json") as f:
        targets = json.load(f)["columns"]["targets"]
    sv_dims = [f"street__{d}" for d in targets]
    sat_dims = [f"aerial__{d}" for d in targets if d != "visual_clutter"]
    assert len(sv_dims) == 15 and len(sat_dims) == 14 and "street__visual_clutter" in sv_dims, "expected 15 street and 14 satellite targets"
    dims = sv_dims + sat_dims
    # One row per cell, sorted by cell_id for a stable order
    ds = pd.read_parquet(f"{root}/dataset.parquet").sort_values("cell_id").reset_index(drop=True)

    # Cells must be unique, with both train and val present. A single-region set may have no test split.
    assert ds.cell_id.is_unique and {"train", "val"} <= set(ds.split), "need unique cells and both train and val"
    labels = ds[dims].to_numpy(dtype=np.float64)
    assert (np.isnan(labels) | (np.isfinite(labels) & (labels >= 0) & (labels <= 1))).all(), "scores must be between 0 and 1 or missing"

    # Drop the test cells so training never sees them
    ds = ds[ds.split != "test"].reset_index(drop=True)

    # A dry run samples a few train and val cells, the same ones every time
    if dry_run:
        ds = pd.concat([g.sample(min(DRY_CELLS[s], len(g)), random_state=0) for s, g in ds.groupby("split")]).sort_values("cell_id").reset_index(drop=True)

    # val scores each epoch to pick the best one
    frames = {s: ds[ds.split == s].reset_index(drop=True) for s in ["train", "val"]}
    log_event("training_data_loaded", "Training data loaded", training_id=training_id, target_count=len(dims),
              train_cells=len(frames["train"]), val_cells=len(frames["val"]), dry_run=dry_run)

    # The generation changes on every rewrite; config.json keeps it to record which table version was used
    return dims, frames, fs.info(f"{root}/dataset.parquet")["generation"]


# Bucket path of the tile to train on, the PNG itself or its WebP copy
#   cache/naip_tiles/154m_256px/<naip item>/<h3>.png  ->  cache/naip_tiles_webp95/154m_256px/<naip item>/<h3>.webp
def tile_file(rel, image_format):
    if image_format == "png":
        return rel
    assert rel.startswith(PNG_ROOT) and rel.endswith(".png"), f"not a tile in {PNG_ROOT}: {rel}"
    return WEBP_ROOT + rel[len(PNG_ROOT):-len(".png")] + ".webp"


# Copy the tiles to the machine, since every epoch reads them all again. Returns a function that maps a bucket path,
# e.g. cache/naip_tiles_webp95/154m_256px/.../8a2b...fff.webp, to its local path.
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
        os.replace(local(rel) + ".part", local(rel))                 # rename once complete, so a failed download never leaves half an image

    with ThreadPoolExecutor(16) as ex:
        list(ex.map(fetch, todo))
    return local


# Dataset for the DataLoader: item i is the preprocessed tile and its 29 target scores
class Tiles(Dataset):

    def __init__(self, paths, y, transform, augment=False):
        # y holds 29 target scores per image, NaN where missing; transform is network.eval_transform
        self.paths, self.y, self.tf, self.augment = list(paths), np.asarray(y, dtype=np.float32), transform, augment

    def __len__(self):
        return len(self.paths)

    def __getitem__(self, i):
        with Image.open(self.paths[i]) as im:
            x = self.tf(im.convert("RGB"))
        # Training augmentation: random flips and 90-degree rotations. An aerial tile shows the same land however it is
        # turned, so this multiplies the data and keeps the model from learning "trees are top left".
        if self.augment:
            if random.random() < 0.5:
                x = x.flip(-1)
            if random.random() < 0.5:
                x = x.flip(-2)
            x = torch.rot90(x, random.randint(0, 3), (-2, -1))
        return x, torch.from_numpy(self.y[i].copy())


# Metrics. Missing labels, such as visual_clutter for cells without street view, are skipped rather than counted as 0.

# One row per dimension with the label count, MAE and tolerance accuracies. P has one row of 29 predictions per cell
# of frame.
def metric_table(P, frame, dims):
    rows = []
    for j, d in enumerate(dims):
        y = frame[d].to_numpy(dtype=np.float64)
        ok = ~np.isnan(y)                     # labelled cells only
        err = np.abs(y[ok] - P[ok, j])
        rows.append(dict(head="sv" if d.startswith("street__") else "sat", dimension=d, n=int(ok.sum()), mae=err.mean() if ok.any() else np.nan,
                         **{c: (err <= t + 1e-6).mean() if ok.any() else np.nan for t, c in TOLERANCES.items()}))
    return pd.DataFrame(rows)


# Average per-dimension validation metrics separately for each head.
def summary(T):
    return {f"val_{head}_{c}": float(T.loc[T["head"] == head, c].mean())
            for head in ("sv", "sat") for c in ["mae", *TOLERANCES.values()]}


# Training

# Predict the 29 scores, 0 to 1, for every image in a loader
@torch.no_grad()
def predict(model, dl, device, use_amp, amp_dtype):
    model.eval()
    out = []
    for xb, _ in dl:
        with torch.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
            out.append(model(xb.to(device, non_blocking=True)).float().cpu().numpy())
    return np.concatenate(out)


# Smooth L1 (Huber) loss over labelled values only. The labels come from Gemini and are sometimes far off, and Huber is
# not dragged around by those points. A batch with no labels at all gives 0.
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


# Entry point for python -m trainer.task
def main(argv=None):
    started = time.perf_counter()
    a = parse_args(argv)
    fs = gcsfs.GCSFileSystem()                # on Vertex this is the service account set in workflow/model.py
    experiment = N.EXPERIMENT
    out_prefix = f"gs://{a.bucket}/results/{MODEL_VERSION}/{experiment}/{'dry' if a.dry_run else 'final'}"

    # NVIDIA GPU on Vertex or Apple GPU (mps) on a Mac, with mixed precision on either. L4 and Apple GPUs use bfloat16;
    # the T4 has no fast bfloat16, so it uses float16.
    device = torch.device("cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu")
    use_amp = device.type in ("cuda", "mps")
    amp_dtype = torch.bfloat16 if device.type == "mps" or (device.type == "cuda" and torch.cuda.get_device_capability()[0] >= 8) else torch.float16
    log_event("training_started", "Training started", training_id=a.training_id, experiment=experiment,
              backbone=a.backbone, head_type=a.head_type, unfreeze_blocks=a.unfreeze_blocks,
              dry_run=a.dry_run, device=str(device))

    # A real run on CPU would take hours per epoch, so refuse it
    if not use_amp and not a.dry_run:
        raise RuntimeError("No GPU found (NVIDIA or Apple). A real run needs a GPU; use --dry-run to check the plumbing on a CPU.")
    # Loader workers keep the GPU fed: 2 on Vertex, which has 4 CPUs, and 8 on a Mac, kept alive across epochs because
    # starting them takes seconds on macOS
    num_workers = 0 if a.dry_run else (8 if device.type == "mps" else 2 if sys.platform == "linux" else 0)
    keep_workers = num_workers > 0 and device.type == "mps"

    # Load the data and the tiles. Preprocessing is network.eval_transform, the same as in the model service.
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
    # train is shuffled and augmented; val keeps a fixed order without augmentation, so epochs can be compared
    def loader(split):
        augment = split == "train"
        g = torch.Generator()
        g.manual_seed(SEED)                   # shuffling also uses a fixed seed, so it's reproducible
        f = frames[split]
        return DataLoader(Tiles([local(p) for p in files[split]], f[dims].to_numpy(dtype=np.float32), tf, augment=augment), batch_size=BATCH_SIZE, shuffle=augment,
                          num_workers=num_workers, persistent_workers=keep_workers, pin_memory=device.type == "cuda", generator=g if augment else None)

    # Run settings, saved in config.json and best_model.pt to record how the model was trained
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

    # Keep the existing learning rates; omit the encoder group when frozen.
    opt = torch.optim.AdamW(optimizer_groups(model), weight_decay=WEIGHT_DECAY)
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp and amp_dtype == torch.float16)   # with float16, scale up the loss so tiny gradients don't turn into 0; does nothing on CPU
    tl, vl = loader("train"), loader("val")
    names = N.trainable_names(model)          # only these params are saved in best_model.pt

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

    # Training loop. After each epoch val is scored; a new best combined val loss saves best_model.pt, and `patience`
    # epochs in a row without one stop training early.
    ckpt, best, bad, hist, t_start = os.path.join(rdir, "best_model.pt"), float("inf"), 0, [], time.time()
    for ep in range(1, a.epochs + 1):
        model.train()
        t0, loss_sums, label_counts = time.time(), np.zeros(2), np.zeros(2, dtype=int)
        for xb, yb in tl:
            xb, yb = xb.to(device, non_blocking=True), yb.to(device, non_blocking=True)
            opt.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
                out = model(xb)               # predict: 16 images x 29 scores
            sv_loss, sat_loss = head_losses(out.float(), yb)
            loss = sv_loss + sat_loss
            scaler.scale(loss).backward(); scaler.unscale_(opt)   # unscale before clipping, so the norm is in real units
            nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], CLIP_NORM)
            scaler.step(opt); scaler.update()
            counts = [int(torch.isfinite(yb[:, :SV_OUTPUTS]).sum()), int(torch.isfinite(yb[:, SV_OUTPUTS:]).sum())]
            loss_sums += np.array([float(sv_loss.detach()), float(sat_loss.detach())]) * counts
            label_counts += counts

        # Epoch results go to history.parquet at the end, and to W&B when enabled
        P = predict(model, vl, device, use_amp, amp_dtype)
        train_losses = loss_sums / np.maximum(label_counts, 1)
        row = dict(epoch=ep, train_sv_loss=float(train_losses[0]), train_sat_loss=float(train_losses[1]),
                   train_loss=float(train_losses.sum()), **validation_results(P, frames["val"], dims),
                   seconds=time.time() - t0)
        log_event("training_epoch_completed", "Epoch completed", model_run_id=rid, **row)
        hist.append(row)
        if wb is not None:
            wb.log(row)

        # Save only the trained weights, about 14 MB, when val loss improves by at least 1e-5; otherwise count toward patience
        if np.isfinite(row["val_loss"]) and row["val_loss"] < best - 1e-5:
            best, bad = row["val_loss"], 0
            torch.save({"weights": N.trained_weights(model, names), "epoch": ep, "settings": settings}, ckpt)
        else:
            bad += 1
            if bad >= a.patience:
                log_event("training_early_stopped", "Training stopped early", training_id=a.training_id, model_run_id=rid)
                break

    # Reload the best epoch, not the last one, and recompute the val predictions and metrics
    ck = N.load_weights(model, ckpt)
    model.to(device)
    P = predict(model, vl, device, use_amp, amp_dtype)
    T = metric_table(P, frames["val"], dims)
    S = validation_results(P, frames["val"], dims)
    # config.json records the settings, output order, best epoch, timing, val results, and the torch and timm versions,
    # which deployment should stay close to
    cfg = dict(run_id=rid, settings=settings, targets=dims, head_targets={"sv": dims[:SV_OUTPUTS], "sat": dims[SV_OUTPUTS:]}, best_epoch=ck["epoch"], epochs_run=len(hist), train_seconds=round(time.time() - t_start),
               device=str(device), versions=dict(torch=torch.__version__, timm=timm.__version__),
               created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), **S)

    # The other result files go next to best_model.pt: history.parquet per epoch, metrics.parquet per head and dimension,
    # predictions.parquet with all 29 outputs for every val cell, even those without street labels, and config.json
    pd.DataFrame(hist).to_parquet(os.path.join(rdir, "history.parquet"), index=False)
    T.to_parquet(os.path.join(rdir, "metrics.parquet"), index=False)
    pd.DataFrame(P, columns=dims).assign(cell_id=frames["val"].cell_id.values).to_parquet(os.path.join(rdir, "predictions.parquet"), index=False)
    with open(os.path.join(rdir, "config.json"), "w") as f:
        json.dump(cfg, f, indent=2, default=str)
    if wb is not None:
        wb.summary.update(S | {"best_epoch": cfg["best_epoch"], "train_seconds": cfg["train_seconds"]})
        wb.finish()

    # Copy only to this experiment's results prefix.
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
