"""Lazy service access to the installed, versioned full catalog."""
from __future__ import annotations

import json
from pathlib import Path
import threading

from .coconut_store import CoconutCatalog


class CorpusAccess:
    def __init__(self, project_root):
        self.project_root = Path(project_root)
        self._catalog = None
        self._lock = threading.RLock()

    def _root(self):
        config = self.project_root / "storage/coconut-catalog.json"
        if not config.is_file():
            return None
        value = json.loads(config.read_text(encoding="utf-8"))
        if value.get("format") != "pfn-installed-corpus-v1":
            raise ValueError("Invalid installed corpus descriptor")
        return Path(value["path"]).resolve()

    def status(self):
        root = self._root()
        if root is None:
            return {"status": "not_installed", "runtime_requires_source_sdf": False}
        if (root / "manifest.json").is_file():
            return self.catalog().status()
        progress = root / "progress.json"
        if progress.is_file():
            value = json.loads(progress.read_text(encoding="utf-8"))
            return {k: v for k, v in value.items() if k not in {"output", "source_stamp"}}
        return {"status": "not_ready"}

    def catalog(self):
        root = self._root()
        if root is None or not (root / "manifest.json").is_file():
            raise ValueError("COCONUT后台库尚未完成准备")
        with self._lock:
            if self._catalog is None or self._catalog.root != root:
                if self._catalog:
                    self._catalog.close()
                self._catalog = CoconutCatalog(root)
            return self._catalog

    def context(self, label_system, label_id, *, split_version="structure_v1", per_class=2, variant="full"):
        catalog = self.catalog()
        rows = catalog.context_rows(label_system, label_id, split_version=split_version,
                                    per_class=per_class, variant=variant)
        return {"revision": catalog.revision, "row_ids": rows, "X": catalog.features(rows, variant=variant)}

    def close(self):
        with self._lock:
            if self._catalog:
                self._catalog.close()
                self._catalog = None
