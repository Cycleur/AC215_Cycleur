"""batch_score.py with the stand-ins of conftest.py: packs are read once and every tile is cut out at its offset."""
import pandas as pd

import batch_score
from conftest import BUCKET, png


def test_packed_and_loose_tiles_score_the_same(bucket):
    white, black = png(255), png(0)
    bucket.put("packs/c.pack", white + black)
    bucket.put("loose/w.png", white)
    bucket.put("loose/b.png", black)
    packed = pd.DataFrame({"h3_index": ["w", "b", "gone"], "tile_path": ["packs/c.pack", "packs/c.pack", None],
                           "tile_ok": [True, True, False], "tile_offset": [0, len(white), 0],
                           "tile_length": [len(white), len(black), 0]})
    loose = pd.DataFrame({"h3_index": ["w", "b"], "tile_path": ["loose/w.png", "loose/b.png"], "tile_ok": [True, True]})
    for cells in (packed, loose):
        table = batch_score.score_table(cells, BUCKET, half=True)
        assert list(table.h3_index) == ["w", "b"]
        assert list(table.score_0) == [1.0, 0.0]
