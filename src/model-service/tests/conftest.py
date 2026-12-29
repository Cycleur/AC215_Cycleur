"""Runs the model service without the trained model, the bucket or a GPU.

scorer.py loads everything at import, so the stand-ins go in first. A tiny network replaces artifacts/network.py, which
is not in git, and scores each tile by its mean brightness, so white gives 1.0 and black 0.0. A temporary config.json
holds 15 score names, and an in-memory bucket replaces gcsfs. Dataset d1 has cells a (white), b (black) and c (no
aerial coverage); region r1 has cell d (white).
"""
import io
import json
import os
import sys
import tempfile
import types
from contextlib import contextmanager
from fnmatch import fnmatch
from pathlib import Path

import gcsfs
import pandas as pd
import pytest
import torch
from PIL import Image
from torchvision.transforms import Compose, Normalize, ToTensor

TARGETS = [f"score_{i}" for i in range(15)]
BUCKET = "test-bucket"


def png(brightness):
    """A small grey PNG tile (0 = black, 255 = white)."""
    out = io.BytesIO()
    Image.new("RGB", (4, 4), (brightness,) * 3).save(out, "PNG")
    return out.getvalue()


def cells(*rows):
    """A cells file as the collector writes it: rows of (h3_index, tile_path, tile_ok, tile_reason)."""
    out = io.BytesIO()
    pd.DataFrame(rows, columns=["h3_index", "tile_path", "tile_ok", "tile_reason"]).to_parquet(out)
    return out.getvalue()


class Bucket:
    """The bucket in memory, {path: (bytes, last written)}, with the three calls scorer.py makes."""

    def __init__(self):
        self.files = {}

    def put(self, path, data, updated="2026-01-01"):
        self.files[f"{BUCKET}/{path}"] = (data, updated)

    def glob(self, pattern, detail=False):
        found = {path: {"updated": updated} for path, (_, updated) in self.files.items() if fnmatch(path, pattern)}
        return found if detail else list(found)

    def cat(self, paths):
        return {path: self.files[path][0] for path in paths}

    def pipe(self, path, data):
        self.files[path] = (data, "2026-01-01")

    @contextmanager
    def open(self, path, mode):
        assert mode == "wb"
        file = io.BytesIO()
        yield file
        self.files[path] = (file.getvalue(), "2026-01-01")

    def invalidate_cache(self, path=None):
        pass


class Brightness(torch.nn.Module):
    """Stand-in for the trained network: all n scores of an image are its mean brightness."""

    def __init__(self, n_outputs):
        super().__init__()
        self.n_outputs = n_outputs

    def forward(self, x):
        return x.mean(dim=(1, 2, 3)).unsqueeze(1).repeat(1, self.n_outputs)


BUCKET_FILES = Bucket()
BUCKET_FILES.put("datasets/d1/cells/area.parquet", cells(("a", "tiles/a.png", True, None), ("b", "tiles/b.png", True, None),
                                                         ("c", None, False, "no_naip_coverage")))
BUCKET_FILES.put("regions/r1/cells.parquet", cells(("d", "tiles/d.png", True, None)))
for name, brightness in (("a", 255), ("b", 0), ("d", 255)):
    BUCKET_FILES.put(f"tiles/{name}.png", png(brightness))

network = types.ModuleType("artifacts.network")
network.build_model = Brightness
network.eval_transform = lambda: Compose([ToTensor(), Normalize([0.0] * 3, [1.0] * 3)])   # the shape of the real one (it also resizes)
network.load_weights = lambda model, path: None
sys.modules["artifacts"] = types.SimpleNamespace(network=network)
sys.modules["artifacts.network"] = network
gcsfs.GCSFileSystem = lambda **options: BUCKET_FILES
os.environ.update(GREENPATH_BUCKET=BUCKET, DATASETS="d1")

folder = Path(tempfile.mkdtemp()) / "artifacts"
folder.mkdir()
(folder / "config.json").write_text(json.dumps({"run_id": "test-run", "settings": {"training_id": "test-training"},
                                                "targets": TARGETS}))
here = os.getcwd()
os.chdir(folder.parent)                     # scorer.py reads artifacts/config.json from where it starts
try:
    import scorer                           # noqa: E402
finally:
    os.chdir(here)


@pytest.fixture(autouse=True)
def fresh_service(monkeypatch):
    """Every test starts from the index built at import and the bucket above, whatever the last test added."""
    monkeypatch.setattr(scorer, "INDEX", scorer.INDEX)
    monkeypatch.setattr(scorer, "SEEN", dict(scorer.SEEN))
    monkeypatch.setattr(scorer, "_look", dict(scorer._look))
    monkeypatch.setattr(BUCKET_FILES, "files", dict(BUCKET_FILES.files))


@pytest.fixture
def bucket():
    return BUCKET_FILES
