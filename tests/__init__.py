"""Every test runs with the real signalbox, porchlight and gh out of reach: their variables name missing paths."""

import os
import tempfile

NO_TOOLS = {
    "OUTFITTER_SIGNALBOX": os.path.join(tempfile.gettempdir(), "outfitter-tests-no-signalbox"),
    "OUTFITTER_PORCHLIGHT": os.path.join(tempfile.gettempdir(), "outfitter-tests-no-porchlight"),
    "OUTFITTER_GH": os.path.join(tempfile.gettempdir(), "outfitter-tests-no-gh"),
}
os.environ.update(NO_TOOLS)
