"""The home screen's night landscape (src/frontend/public/home-landscape-dark.mp4), graded from the day one.

It keeps the day video's order of light and dark (the river brightest, the hills darker; never a negative), only
moved down into the app's dark greys: luma is remapped onto a short dark range, the colour (RGB minus luma) is kept
at half strength, and coloured light adds a little brightness so the scanning light still reads as light (a pale
peach left dark turns brown). Frames come in debanded at 16 bits and leave with a triangular dither, so the slow
gradients do not band. Same frames and timing as the day video, so the message box still catches the light on cue.

Run from the repository root (needs ffmpeg and numpy):

    V=src/frontend/public/home-landscape.mp4
    IN="scale=in_color_matrix=bt709:in_range=tv,format=yuv444p16le,deband=1thr=0.012:2thr=0.012:3thr=0.012:range=24:blur=1"
    ffmpeg -v error -i $V -vf "$IN,scale=in_color_matrix=bt709:in_range=tv,format=rgb48le" -f rawvideo - \
      | python tools/landscape-video/grade_dark.py 1280 720 \
      | ffmpeg -v error -y -f rawvideo -pix_fmt rgb24 -s 1280x720 -r 30 -i - \
          -vf "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" -c:v libx264 -preset slow -crf 20 -tune grain \
          -profile:v high -level 3.1 -movflags +faststart \
          -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv src/frontend/public/home-landscape-dark.mp4
    ffmpeg -v error -y -i src/frontend/public/home-landscape-dark.mp4 -frames:v 1 -q:v 3 src/frontend/public/home-landscape-dark.jpg
"""
import sys

import numpy as np

Y0, Y1 = 200.0, 253.0   # the day video's darkest and brightest (sRGB luma)
LO, HI = 10.0, 33.0     # where they land at night (sRGB grey)
CURVE = 1.4             # >1 keeps more of the range dark
COLOUR = 0.5            # how much of the day colour is kept
GLOW = 0.7              # brightness added per unit of colour, so the light glows instead of going brown
LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
rng = np.random.default_rng(7)


def grade(rgb48):
    a = rgb48.astype(np.float32) / 257.0
    y = a @ LUMA
    t = np.clip((y - Y0) / (Y1 - Y0), 0, 1)
    c = a - y[..., None]
    night = LO + (HI - LO) * t ** CURVE + GLOW * np.sqrt((c * c).mean(-1))
    out = night[..., None] + COLOUR * c
    out += rng.random(out.shape, np.float32) - rng.random(out.shape, np.float32)     # triangular dither, +-1
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


if __name__ == "__main__":
    w, h = int(sys.argv[1]), int(sys.argv[2])
    size = w * h * 3 * 2
    src, dst = sys.stdin.buffer, sys.stdout.buffer
    while (buf := src.read(size)) and len(buf) == size:
        dst.write(grade(np.frombuffer(buf, "<u2").reshape(h, w, 3)).tobytes())
