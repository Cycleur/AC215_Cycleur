"""
Download one training set into greenpath_dataset/ for DVC to snapshot, in place of the tutorial's gcsfuse mount.
Copies training/<training-id>/ (dataset.parquet, meta.json, exclusions.parquet) and the aerial tile at every
tile_path in the table, keeping the paths. Only reads the bucket; the dvc push afterwards is the only write.
Usage (in the container, under src/data-versioning/):
    python cli.py --training-id Yue_20261108_test_collector
"""
import argparse
import os
import shutil

import gcsfs
import pandas as pd

OUT = "greenpath_dataset"                                         # folder tracked by DVC (like cheese_dataset/ in the tutorial)
TABLES = ["dataset.parquet", "meta.json", "exclusions.parquet"]   # embeddings_*.parquet is left out, training does not use it


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--training-id", required=True, help="训练集名，读 training/<training-id>/")
    p.add_argument("--bucket", default=os.environ.get("GREENPATH_BUCKET"), help="bucket 名（默认用 .env 的 GREENPATH_BUCKET）")
    a = p.parse_args()
    fs = gcsfs.GCSFileSystem(token="google_default")              # uses the mounted gcloud login identity
    root = f"{a.bucket}/training/{a.training_id}"

    # The folder holds one version at a time. Earlier versions are in DVC, and dvc pull brings them back.
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)

    # Download the training table
    for name in TABLES:
        fs.get(f"{root}/{name}", f"{OUT}/{name}")
        print("table:", name)

    # Tiles for all splits, in one gcsfs call so they download in parallel
    tiles = sorted(pd.read_parquet(f"{OUT}/dataset.parquet").tile_path.unique())
    for t in tiles:
        os.makedirs(os.path.dirname(f"{OUT}/{t}"), exist_ok=True)
    fs.get([f"{a.bucket}/{t}" for t in tiles], [f"{OUT}/{t}" for t in tiles])
    print(f"tiles: {len(tiles)}")

    # Next: dvc add greenpath_dataset && dvc push (see README)
    print(f"Done: {OUT}/ = training/{a.training_id}/ + {len(tiles)} tiles")


if __name__ == "__main__":
    main()
