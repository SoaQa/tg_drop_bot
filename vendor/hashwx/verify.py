"""Verify byte-for-byte copies of the pinned upstream HashWX source subset."""

import hashlib
import json
from pathlib import Path

root = Path(__file__).resolve().parent
manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
for name, expected in manifest["files"].items():
    path = root / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit(f"HashWX source checksum mismatch: {name}")
print(f"HashWX {manifest['version']}: {len(manifest['files'])} upstream files verified")
