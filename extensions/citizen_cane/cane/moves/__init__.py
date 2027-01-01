"""The moves library: named graphics, animations, camera moves and flashes.

lettering builds graphic elements; motion holds the curves that animate them and
move the camera; cane.render draws them onto frames. moves/catalog.json names the
function behind each ported move ("impl").
"""
from .motion import ENTER

__all__ = ["GRAPHICS", "ENTER", "Element", "build"]


def __getattr__(name):
    # lettering needs skia; motion is plain maths. Checking styles and edits imports this
    # package without the render dependencies, so lettering loads only when asked for.
    if name in ("GRAPHICS", "Element", "build"):
        from . import lettering
        return getattr(lettering, name)
    raise AttributeError(name)
