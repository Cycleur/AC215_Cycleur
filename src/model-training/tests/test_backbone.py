"""Real selected timm architecture, with no pretrained download."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import timm
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "package"))
from trainer import network as N  # noqa: E402


class BackboneTests(unittest.TestCase):
    def test_selected_model(self):
        previous_threads = torch.get_num_threads()
        torch.set_num_threads(2)
        self.addCleanup(torch.set_num_threads, previous_threads)
        encoder = timm.create_model(N.SOURCE, pretrained=False, num_classes=0, img_size=N.IMG_SIZE)
        with patch.object(N.timm, "create_model", return_value=encoder) as factory:
            model = N.build_multitask_model()
        factory.assert_called_once_with(N.SOURCE, pretrained=True, num_classes=0, img_size=N.IMG_SIZE)
        for name, p in encoder.named_parameters():
            self.assertEqual(p.requires_grad, name.startswith(("blocks.10.", "blocks.11.", "norm.", "fc_norm.")), name)
        model.eval()
        with torch.no_grad():
            out = model(torch.zeros(1, 3, N.IMG_SIZE, N.IMG_SIZE))
        self.assertEqual(out.shape, (1, 29))
        self.assertTrue(torch.isfinite(out).all())
        self.assertTrue(((out >= 0) & (out <= 1)).all())
        self.assertEqual(model.sv_head[0].in_features, encoder.num_features)


if __name__ == "__main__":
    unittest.main()
