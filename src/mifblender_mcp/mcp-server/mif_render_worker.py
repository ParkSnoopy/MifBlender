#!/usr/bin/env python3
"""Compatibility entry point for the worker shipped inside the Blender add-on."""
import importlib.util
import os
import sys

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "blender-addon", "MifBlender", "remote_worker.py")
_SPEC = importlib.util.spec_from_file_location("_mif_render_worker", _PATH)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError("MifBlender's bundled remote worker could not be loaded")
_WORKER = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_WORKER)

if __name__ == "__main__":
    raise SystemExit(_WORKER.main())

# Existing Python clients importing this entry point keep the worker's globals.
sys.modules[__name__] = _WORKER
