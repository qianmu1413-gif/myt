#!/usr/bin/env python3
from __future__ import annotations

import runpy
import sys
from pathlib import Path


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parent
    sys.path.insert(0, str(project_root / "backend"))
    sys.path.insert(0, str(project_root))
    entrypoint = project_root / "deprecated" / "entrypoints" / "import_cloud_from_backup.py"
    runpy.run_path(str(entrypoint), run_name="__main__")
