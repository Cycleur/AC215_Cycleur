"""
The model's "blueprint": how to build the model, preprocess images, save and load weights. Training (task.py) and deployment (the API) both use this one file.
Checkpoints store the trained encoder layers and head(s). New training uses build_multitask_model (29 outputs); the deployed single-head interface remains build_model. In deployment (scoring only):
    tf = eval_transform()
    model = build_model(15); load_weights(model, "best_model.pt"); model.eval()
    scores = model(tf(Image.open("tile.png").convert("RGB")).unsqueeze(0))[0]     # 15 scores, each 0 to 1
"""
import timm
import torch
from torch import nn

BACKBONE = "dinov2_s"
SOURCE = "vit_small_patch14_dinov2.lvd142m"      # name of the pretrained model DINOv2-S (downloaded automatically the first time, about 90 MB)
HEAD_TYPE = "mlp"
UNFREEZE_BLOCKS = 2
EXPERIMENT = "dinov2_s-mlp-unfreeze2"
IMG_SIZE = 224                                    # image size the model sees: the 256x256 original is resized to 224x224
PREPROCESSING = "resize 224, timm mean/std"      # saved in config.json


# The model itself: an image goes in, the encoder turns it into 384 features, the linear layer computes 15 scores, sigmoid squashes them to 0-1
class Regressor(nn.Module):

    def __init__(self, encoder, head):
        super().__init__()
        self.encoder, self.head = encoder, head

    def forward(self, x):
        return torch.sigmoid(self.head(self.encoder(x)))


# Build the model. n_outputs = how many scores the model outputs (15 for us), returns the built model
# The encoder is the original pretrained DINOv2-S (12 blocks), then a new linear layer on top
# Freezing / unfreezing only matters for training: training only changes the last 2 blocks and the linear layer, the first 10 blocks stay put. Deployment doesn't train, so these lines do nothing there
def build_model(n_outputs, unfreeze_blocks=2):
    enc = _build_encoder(unfreeze_blocks)
    return Regressor(enc, nn.Linear(enc.num_features, n_outputs))


def _build_encoder(unfreeze_blocks=UNFREEZE_BLOCKS):
    enc = timm.create_model(SOURCE, pretrained=True, num_classes=0, img_size=IMG_SIZE)
    for p in enc.parameters():
        p.requires_grad = False                                                       # freeze everything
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


# Image preprocessing: resize to 224x224, turn into numbers, normalize (subtract mean, divide by std)
# Training and deployment must be exactly the same, otherwise scores quietly get worse
def preprocessing_config(encoder=None):
    enc = encoder if encoder is not None else timm.create_model(
        SOURCE, pretrained=False, num_classes=0, img_size=IMG_SIZE)
    cfg = timm.data.resolve_data_config({}, model=enc)
    cfg["crop_pct"] = 1.0                            # no cropping
    cfg["input_size"] = (3, IMG_SIZE, IMG_SIZE)     # default is 518, change to 224 (3 RGB channels)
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


# Put best_model.pt onto the built model, and check that none of the trained parts are missing
def load_weights(model, path):
    ck = torch.load(path, map_location="cpu", weights_only=False)
    res = model.load_state_dict(ck["weights"], strict=False)       # frozen encoder weights come from the original pretrained source
    assert not res.unexpected_keys, f"the weights do not fit the model: {res.unexpected_keys[:3]}"
    frozen = {n for n, p in model.named_parameters() if not p.requires_grad}
    assert set(res.missing_keys) <= frozen, "a trained layer is missing from the saved weights"
    return ck
