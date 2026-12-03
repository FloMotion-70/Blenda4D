# SPDX-License-Identifier: GPL-3.0-or-later
"""The Cyc Wall: a photo-studio backdrop. A floor runs back, bends up through a quarter-circle Curve and rises as the
back wall, so the corner has no seam. Width runs along X, Length is the floor's depth (front to the foot of the wall,
the curve included) and Height the top of the wall. Defaults: 10 m x 5 m x 10 m with a 2 m curve. Type picks a straight
backdrop, a round one (a half or full circle) or one with a ceiling."""

CYC_WALL = "cyc"

# Type: Straight (floor, curve, back wall), Round (the same profile turned about the floor's centre by Angle: 180 a half
# circle, 360 a full one; Length is then the floor's radius) or Floor and Ceiling (the wall curves forward again at the
# top into a ceiling Ceiling Depth deep).
TYPES = [("Straight", 0), ("Round", 1), ("Floor and Ceiling", 2)]
ONLY = {"Width": (0, 2), "Angle": (1,), "Ceiling Depth": (2,)}       # rows a type uses; every other row is always used

# (socket name, socket type, default, row key)
PARAMS = (
    ("Type", "INT", 0, "cyc.type"),
    ("Width", "FLOAT", 1000.0, "cyc.width"),
    ("Height", "FLOAT", 500.0, "cyc.height"),
    ("Length", "FLOAT", 1000.0, "cyc.length"),
    ("Curve", "FLOAT", 200.0, "cyc.curve"),
    ("Angle", "FLOAT", 180.0, "cyc.angle"),
    ("Ceiling Depth", "FLOAT", 400.0, "cyc.ceiling_depth"),
    ("Width Segments", "INT", 10, "cyc.width_segments"),
    ("Floor Segments", "INT", 10, "cyc.floor_segments"),
    ("Curve Segments", "INT", 12, "cyc.curve_segments"),
    ("Wall Segments", "INT", 6, "cyc.wall_segments"),
)


def inputs():
    """The generator inputs, in primitives.PRIMS form."""
    return list(PARAMS)
