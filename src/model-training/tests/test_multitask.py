"""Offline tests: no pretrained downloads, cloud writes or W&B connections."""
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import torch
from PIL import Image
from torch import nn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "package"))
from trainer import network as N, task  # noqa: E402


TARGETS = [f"dimension_{i}" for i in range(14)] + ["visual_clutter"]
TILE = "cache/naip_tiles/154m_256px/ma_m_4207101_ne_19_060_20230901/8a2a300c8407fff.png"
WEBP = "cache/naip_tiles_webp95/154m_256px/ma_m_4207101_ne_19_060_20230901/8a2a300c8407fff.webp"
DIMS = [f"street__{d}" for d in TARGETS] + [f"aerial__{d}" for d in TARGETS[:-1]]


class TinyEncoder(nn.Module):
    num_features = 3

    def __init__(self, source=N.SOURCE):
        super().__init__()
        self.num_features = 3
        self.pretrained_cfg = N.timm.get_pretrained_cfg(source).to_dict()
        self.norm_pre = nn.LayerNorm(3)
        self.drop = nn.Dropout(0.3)
        self.blocks = nn.Sequential(nn.Linear(3, self.num_features),
                                    *(nn.Linear(self.num_features, self.num_features) for _ in range(3)))
        self.norm = nn.LayerNorm(self.num_features)
        self.fc_norm = nn.LayerNorm(self.num_features)

    def forward(self, x):
        return self.fc_norm(self.norm(self.blocks(self.drop(self.norm_pre(x.mean(dim=(-2, -1)))))))


class LocalFS:
    """Map gs:// URIs into a temporary directory; never construct a cloud client."""

    def __init__(self, root):
        self.root = Path(root)
        self.writes = []

    def path(self, uri):
        return self.root / uri.removeprefix("gs://")

    def open(self, uri, mode="r"):
        path = self.path(uri)
        if "w" in mode:
            self.writes.append(uri)
            path.parent.mkdir(parents=True, exist_ok=True)
        return path.open(mode)

    def info(self, uri):
        return {"generation": "fixture-v1"}

    def put_file(self, source, uri):
        self.writes.append(uri)
        self.path(uri).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, self.path(uri))


def frame():
    data = pd.DataFrame({d: [0.2, np.nan if d.startswith("street__") else 0.6, 0.8]
                         for d in DIMS})
    data["cell_id"] = ["a", "b", "c"]
    data["split"] = ["train", "val", "test"]
    data["tile_path"] = [TILE] * 3
    for d in TARGETS:
        data[d] = 0.99  # Deliberately different fused labels.
    return data


class MultitaskTests(unittest.TestCase):
    def setUp(self):
        self.factory = patch.object(N.timm, "create_model", side_effect=lambda source, **kw: TinyEncoder(source))
        self.create = self.factory.start()
        self.addCleanup(self.factory.stop)
        # Restore only this module key: restoring all sys.modules can invalidate
        # lazily imported pandas/Arrow extension registrations.
        previous = sys.modules.get("wandb")
        fake_wandb = unittest.mock.Mock()
        fake_wandb.login.return_value = False
        self.wandb = fake_wandb
        sys.modules["wandb"] = fake_wandb
        self.addCleanup(lambda: sys.modules.pop("wandb", None) if previous is None
                        else sys.modules.__setitem__("wandb", previous))

    def test_shapes_and_fine_tuning(self):
        model = N.build_multitask_model().train()
        scores = model(torch.rand(2, 3, 8, 8))
        self.assertEqual(scores.shape, (2, 29))
        self.assertTrue(((scores >= 0) & (scores <= 1)).all())
        self.create.assert_called_with(N.SOURCE, pretrained=True, num_classes=0, img_size=N.IMG_SIZE)
        for i, block in enumerate(model.encoder.blocks):
            self.assertTrue(all(p.requires_grad == (i >= 2) for p in block.parameters()))
        self.assertFalse(any(p.requires_grad for p in model.encoder.norm_pre.parameters()))
        self.assertTrue(all(p.requires_grad for m in (model.encoder.norm, model.encoder.fc_norm) for p in m.parameters()))
        for head, n in ((model.sv_head, 15), (model.sat_head, 14)):
            self.assertEqual(head[0].in_features, model.encoder.num_features)
            self.assertEqual(head[0].out_features, 128)
            self.assertIsInstance(head[1], nn.GELU)
            self.assertEqual(head[2].p, 0.1)
            self.assertEqual(head[3].out_features, n)
        groups = task.optimizer_groups(model)
        self.assertEqual([g["lr"] for g in groups], [task.ENCODER_LR, task.HEAD_LR])
        params = [p for g in groups for p in g["params"]]
        self.assertEqual(len(params), len({id(p) for p in params}))
        self.assertEqual({id(p) for p in params}, {id(p) for p in model.parameters() if p.requires_grad})
        before = {n: p.detach().clone() for n, p in model.encoder.named_parameters()}
        opt = torch.optim.AdamW(groups, weight_decay=task.WEIGHT_DECAY)
        sv, sat = task.head_losses(scores, torch.zeros_like(scores))
        (sv + sat).backward()
        opt.step()
        for n, p in model.encoder.named_parameters():
            if not p.requires_grad:
                torch.testing.assert_close(p, before[n], rtol=0, atol=0)
                self.assertIsNone(p.grad)

    def test_backbone_preprocessing(self):
        encoder = N.build_multitask_model().encoder
        cfg = N.preprocessing_config(encoder)
        expected = N.timm.get_pretrained_cfg(N.SOURCE)
        self.assertEqual(cfg["mean"], expected.mean)
        self.assertEqual(cfg["std"], expected.std)
        self.assertEqual(cfg["interpolation"], expected.interpolation)
        self.assertEqual(cfg["crop_pct"], 1.0)
        self.assertEqual(N.eval_transform(encoder)(Image.new("RGB", (256, 256))).shape, (3, 224, 224))
        # Deployed single-head callers still use the no-argument transform.
        self.assertEqual(N.eval_transform()(Image.new("RGB", (256, 256))).shape, (3, 224, 224))

    def test_masked_loss_and_head_weighting(self):
        pred = torch.zeros(2, 29, requires_grad=True)
        labels = torch.full_like(pred, float("nan"))
        labels[0, 0] = 0.2
        labels[:, 15:] = 0.8
        sv, sat = task.head_losses(pred, labels)
        self.assertAlmostEqual(float(sv.detach()), 0.15, places=6)
        self.assertAlmostEqual(float(sat.detach()), 0.75, places=6)
        self.assertAlmostEqual(float((sv + sat).detach()), 0.9, places=6)
        (sv + sat).backward()
        self.assertTrue(torch.isfinite(pred.grad).all())
        self.assertEqual(float(pred.grad[1, :15].abs().sum()), 0)
        empty = torch.ones(2, 29, requires_grad=True)
        sv, sat = task.head_losses(empty, torch.full_like(empty, float("nan")))
        (sv + sat).backward()
        self.assertEqual(float(empty.grad.abs().sum()), 0)
        self.assertEqual(float((sv + sat).detach()), 0)

    def test_checkpoint_round_trip_and_legacy(self):
        builders = [("selected", N.build_multitask_model), ("legacy", lambda: N.build_model(15))]
        for name, builder in builders:
            with self.subTest(experiment=name), tempfile.TemporaryDirectory() as tmp:
                torch.manual_seed(7)
                original = builder().eval()
                with torch.no_grad():
                    for p in original.parameters():
                        if p.requires_grad:
                            p.add_(0.1)
                weights = N.trained_weights(original, N.trainable_names(original))
                path = Path(tmp) / "best_model.pt"
                torch.save({"weights": weights, "epoch": 1, "settings": {}}, path)
                torch.manual_seed(7)
                restored = builder().eval()
                N.load_weights(restored, path)
                x = torch.rand(2, 3, 8, 8)
                torch.testing.assert_close(original(x), restored(x))
                # A missing trained encoder layer must be rejected, as must a missing head.
                keys = [next(k for k in weights if "head" in k)]
                if "encoder.blocks.3.weight" in weights:
                    keys.append("encoder.blocks.3.weight")
                for key in keys:
                    damaged = {k: v for k, v in weights.items() if k != key}
                    torch.save({"weights": damaged}, path)
                    with self.assertRaisesRegex(AssertionError, "trained layer"):
                        N.load_weights(builder(), path)

    def test_original_labels_and_splits(self):
        fake = unittest.mock.Mock()
        fake.open.side_effect = lambda *a: io.StringIO(json.dumps({"columns": {"targets": TARGETS}}))
        fake.info.return_value = {"generation": "1"}
        with patch.object(task.pd, "read_parquet", return_value=frame()):
            dims, frames, version = task.load_training_set(fake, "bucket", "full_v2", True)
        self.assertEqual(dims, DIMS)
        self.assertEqual(version, "1")
        self.assertEqual(frames["train"].cell_id.tolist(), ["a"])
        self.assertEqual(frames["val"].cell_id.tolist(), ["b"])
        self.assertEqual(frames["train"][dims[0]].iloc[0], 0.2)
        self.assertTrue(frames["val"][dims[:15]].isna().all().all())
        result = task.validation_results(np.full((1, 29), 0.5), frames["val"], dims)
        self.assertEqual(result["val_sv_loss"], 0)
        self.assertAlmostEqual(result["val_loss"], result["val_sat_loss"])

    def test_local_cpu_training_and_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = LocalFS(root / "bucket")
            previous_pointers = [fake.path(f"gs://offline/results/{prefix}/final/latest.json")
                                 for prefix in ("full_v2", "full_v2_multitask")]
            for pointer in previous_pointers:
                pointer.parent.mkdir(parents=True, exist_ok=True)
                pointer.write_text("previous run")
            (root / WEBP).parent.mkdir(parents=True)
            Image.new("RGB", (8, 8), (10, 20, 30)).save(root / WEBP)      # only the WebP: training reads it, not the PNG
            data = frame()
            frames = {s: data[data.split == s].reset_index(drop=True) for s in ("train", "val")}
            transform = lambda im: torch.from_numpy(np.array(im).copy()).permute(2, 0, 1).float() / 255
            self._check_training(root, fake, frames, transform)
            self.assertEqual(len(list(fake.root.rglob("latest.json"))), 3)
            for pointer in previous_pointers:
                self.assertEqual(pointer.read_text(), "previous run")

    def _check_training(self, root, fake, frames, transform):
        backbone, head_type, unfreeze = N.BACKBONE, N.HEAD_TYPE, N.UNFREEZE_BLOCKS
        self.wandb.reset_mock()
        self.wandb.login.return_value = True
        with patch.object(task.gcsfs, "GCSFileSystem", return_value=fake), \
             patch.object(task, "load_training_set", return_value=(DIMS, frames, "1")), \
             patch.object(task, "download_tiles", return_value=lambda p: str(root / p)) as download, \
             patch.object(N, "eval_transform", return_value=transform), \
             patch.object(task, "RUNS_DIR", str(root / "runs")), \
             patch.object(torch.cuda, "is_available", return_value=False), \
             patch.dict(task.os.environ, {"WANDB_API_KEY": "offline-test"}), redirect_stdout(io.StringIO()):
            rid = task.main(["--bucket", "offline", "--training-id", "full_v2", "--backbone", backbone,
                             "--head-type", head_type, "--unfreeze-blocks", str(unfreeze)])
        experiment = f"{backbone}-{head_type}-unfreeze{unfreeze}"
        self.assertIn(experiment, rid)
        self.assertEqual(download.call_args.args[2], [WEBP, WEBP])     # train + val, as WebP
        output = fake.path(f"gs://offline/results/full_v2_multitask/{experiment}/dry/{rid}")
        history = pd.read_parquet(output / "history.parquet")
        metrics = pd.read_parquet(output / "metrics.parquet")
        predictions = pd.read_parquet(output / "predictions.parquet")
        config = json.loads((output / "config.json").read_text())
        self.assertEqual(len(history), 2)
        np.testing.assert_allclose(history.val_loss, history.val_sv_loss + history.val_sat_loss)
        self.assertEqual(config["best_epoch"], int(history.loc[history.val_loss.idxmin(), "epoch"]))
        self.assertEqual(config["settings"]["model_version"], "full_v2_multitask")
        self.assertEqual(config["settings"]["backbone"], backbone)
        self.assertEqual(config["settings"]["head_type"], head_type)
        self.assertEqual(config["settings"]["unfreeze_blocks"], unfreeze)
        self.assertEqual(config["settings"]["image_format"], "webp")
        self.assertGreaterEqual(config["train_seconds"], 0)
        ck = torch.load(output / "best_model.pt", weights_only=False)
        self.assertEqual(json.loads(json.dumps(ck["settings"])), config["settings"])
        wb_settings = self.wandb.init.call_args.kwargs
        self.assertEqual(wb_settings["config"], ck["settings"])
        self.assertIn(experiment, wb_settings["group"])
        self.assertEqual(self.wandb.init.return_value.log.call_count, 2)
        wb_summary = self.wandb.init.return_value.summary.update.call_args.args[0]
        self.assertEqual(wb_summary["train_seconds"], config["train_seconds"])
        self.assertIn("val_sv_mae", wb_summary)
        self.assertIn("val_sat_mae", wb_summary)
        self.assertEqual(config["head_targets"], {"sv": DIMS[:15], "sat": DIMS[15:]})
        self.assertEqual(metrics.groupby("head").size().to_dict(), {"sat": 14, "sv": 15})
        self.assertEqual(predictions.shape, (1, 30))
        self.assertTrue(np.isfinite(predictions[DIMS].to_numpy()).all())
        self.assertTrue(all("/results/full_v2_multitask/" in p for p in fake.writes))
        self.assertTrue((output.parent / "latest.json").exists())
        latest = json.loads((output.parent / "latest.json").read_text())
        self.assertEqual(latest["experiment"], experiment)
        self.assertEqual(latest["run_id"], rid)

    def test_training_reads_the_webp_copy_of_each_tile_and_says_how_to_make_a_missing_one(self):
        self.assertEqual(task.parse_args(["--bucket", "offline"]).image_format, "webp")
        self.assertEqual(task.tile_file(TILE, "webp"), WEBP)
        self.assertEqual(task.tile_file(TILE, "png"), TILE)
        with self.assertRaises(AssertionError):
            task.tile_file("tile.png", "webp")

        class Missing:
            def get_file(self, source, target):
                raise FileNotFoundError(source)
        with tempfile.TemporaryDirectory() as tmp, patch.object(task, "TILE_DIR", tmp), redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(FileNotFoundError, "webp-training"):
                task.download_tiles(Missing(), "offline", [WEBP])

    def test_configuration_validation(self):
        defaults = task.parse_args(["--bucket", "offline"])
        self.assertEqual((defaults.backbone, defaults.head_type, defaults.unfreeze_blocks), ("dinov2_s", "mlp", 2))
        for flag, value in (("--backbone", "clip_b16"), ("--head-type", "linear"), ("--unfreeze-blocks", "0")):
            with self.subTest(flag=flag), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                task.parse_args(["--bucket", "offline", flag, value])


if __name__ == "__main__":
    unittest.main()
