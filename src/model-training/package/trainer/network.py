"""
Model definition, preprocessing and weight loading, shared by training (task.py) and the model service.
Checkpoints hold only the trained encoder layers and heads. Training uses build_multitask_model (29 outputs); build_model
is the single-head interface. Scoring one tile:
    tf = eval_transform()
    model = build_model(15); load_weights(model, "best_model.pt"); model.eval()
    scores = model(tf(Image.open("tile.png").convert("RGB")).unsqueeze(0))[0]     # 15 scores, each 0 to 1
"""
import timm
import torch
from torch import nn

BACKBONE = "dinov2_s"
SOURCE = "vit_small_patch14_dinov2.lvd142m"      # pretrained DINOv2-S, downloaded on first use (about 90 MB)
HEAD_TYPE = "mlp"
UNFREEZE_BLOCKS = 2
EXPERIMENT = "dinov2_s-mlp-unfreeze2"
IMG_SIZE = 224                                    # image size the model sees: the 256x256 original is resized to 224x224
PREPROCESSING = "resize 224, timm mean/std"      # saved in config.json


# Single-head model: DINOv2 features (384) -> linear head -> sigmoid, so every score is 0 to 1
class Regressor(nn.Module):

    def __init__(self, encoder, head):
        super().__init__()
        self.encoder, self.head = encoder, head

    def forward(self, x):
        return torch.sigmoid(self.head(self.encoder(x)))


# Pretrained DINOv2-S (12 blocks) with a new linear head of n_outputs. Training only updates the last 2 blocks and the
# head; the freezing has no effect when scoring.
def build_model(n_outputs, unfreeze_blocks=2):
    enc = _build_encoder(unfreeze_blocks)
    return Regressor(enc, nn.Linear(enc.num_features, n_outputs))


def _build_encoder(unfreeze_blocks=UNFREEZE_BLOCKS):
    enc = timm.create_model(SOURCE, pretrained=True, num_classes=0, img_size=IMG_SIZE)
    for p in enc.parameters():
        p.requires_grad = False
    # Do not slice [-0:]: that would accidentally unfreeze every block.
    if unfreeze_blocks:
        for module in (enc.blocks[-unfreeze_blocks:], enc.norm, enc.fc_norm):
            module.requires_grad_(True)
    return enc


class MultitaskRegressor(nn.Module):
    """One satellite image produces all 15 street and 14 satellite scores."""

    def __init__(self, encoder):
        super().__init__()
        self.encoder = encoder
        self.sv_head = _build_head(encoder.num_features, 15)
        self.sat_head = _build_head(encoder.num_features, 14)

    def forward(self, x):
        features = self.encoder(x)
        return torch.cat((torch.sigmoid(self.sv_head(features)),
                          torch.sigmoid(self.sat_head(features))), dim=-1)


def _build_head(n_features, n_outputs):
    # Keep layer indices unchanged so the selected trained checkpoint still loads.
    # Sigmoid is applied by MultitaskRegressor.forward.
    return nn.Sequential(nn.Linear(n_features, 128), nn.GELU(), nn.Dropout(0.1),
                         nn.Linear(128, n_outputs))


def build_multitask_model():
    """Selected model: pretrained DINOv2-S, last two blocks + norm, two MLP heads."""
    return MultitaskRegressor(_build_encoder())


# Preprocessing: resize to 224x224 and normalize with timm's mean and std. Training and deployment must match exactly,
# or the scores quietly get worse.
def preprocessing_config(encoder=None):
    enc = encoder if encoder is not None else timm.create_model(
        SOURCE, pretrained=False, num_classes=0, img_size=IMG_SIZE)
    cfg = timm.data.resolve_data_config({}, model=enc)
    cfg["crop_pct"] = 1.0                            # no cropping
    cfg["input_size"] = (3, IMG_SIZE, IMG_SIZE)     # DINOv2 defaults to 518
    return cfg


def eval_transform(encoder=None):
    return timm.data.create_transform(**preprocessing_config(encoder), is_training=False)


# Identify trainable encoder and head parameters for partial checkpoint storage.
def trainable_names(model):
    return {n for n, p in model.named_parameters() if p.requires_grad}


# Save only trainable parameters: task heads and, when enabled, the last blocks
# and final normalization. Frozen weights are restored from the pretrained source.
def trained_weights(model, names):
    return {k: v.cpu() for k, v in model.state_dict().items() if k in names}


# Load best_model.pt into a built model and check that no trained layer is missing
def load_weights(model, path):
    ck = torch.load(path, map_location="cpu", weights_only=False)
    res = model.load_state_dict(ck["weights"], strict=False)       # frozen encoder weights come from the original pretrained source
    assert not res.unexpected_keys, f"the weights do not fit the model: {res.unexpected_keys[:3]}"
    frozen = {n for n, p in model.named_parameters() if not p.requires_grad}
    assert set(res.missing_keys) <= frozen, "a trained layer is missing from the saved weights"
    return ck
