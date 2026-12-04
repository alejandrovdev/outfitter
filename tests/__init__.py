"""Every test runs with the real signalbox and porchlight out of reach: both variables name missing paths."""

import os
import tempfile

NO_TOOLS = {
    "OUTFITTER_SIGNALBOX": os.path.join(tempfile.gettempdir(), "outfitter-tests-no-signalbox"),
    "OUTFITTER_PORCHLIGHT": os.path.join(tempfile.gettempdir(), "outfitter-tests-no-porchlight"),
}
os.environ.update(NO_TOOLS)
