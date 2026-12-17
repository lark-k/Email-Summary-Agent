"""Frozen low-miss operating point and inner-fold search grid."""

import json
from itertools import product
from pathlib import Path

import numpy as np

CFG = json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf-8"))
FIT = CFG["fit"]
POWER = dict(zip(FIT["weights"], FIT["positive_to_negative_ratio_exponent"], strict=True))
GRID = list(product(FIT["C"], FIT["weights"]))
BASIS = [tuple(t) for t in CFG["basis"]]
SCALE = np.asarray(CFG["scales"])
SETTINGS = GRID + [p for p in BASIS if p not in GRID]
