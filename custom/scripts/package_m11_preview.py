"""Stage the separate M11 Gemini Preview. Never deploy, pull environment variables or package local state."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

from custom.research import m11_gemini as trial
from custom.research.m11_local import save


def package(source: Path, out: Path):
    bundles = [source / f"m10ds-{name}.json" for name in trial.BUNDLES]
    _, signals = trial.cohort(bundles)
    if trial.protocol.fingerprint(signals) != trial.SIGNAL_HASH:
        raise ValueError("Only the original M11 datasets are eligible")
    out.mkdir(parents=True, exist_ok=False)
    bench = out / "bench"
    bench.mkdir()
    for item in bundles:
        shutil.copyfile(item, bench / item.name)
    assets = Path("custom/research/m11_preview_assets")
    for filename in ("lab.html", "lab.js"):
        shutil.copyfile(assets / filename, bench / filename)
    save(bench / "signals.json", signals)
    trial.fixed_signals(bench)
    stage_app(out, "m11_preview")


def stage_app(out: Path, module: str, extra=()):
    files = [
        Path(p)
        for p in (
            "requirements.txt",
            ".python-version",
            "custom/__init__.py",
            "custom/logging.py",
            "custom/api/m11_preview.py",
            "custom/api/security.py",
            "custom/api/deps.py",
            "custom/api/routers/auth.py",
            "custom/api/schemas.py",
            "custom/api/services/access.py",
            "custom/research/__init__.py",
            "custom/research/m11_gemini.py",
            "custom/research/m11_lab.py",
            "custom/research/m11_local.py",
            "custom/research/m11_report.py",
            "custom/research/m10_diagnostics.py",
            "custom/research/m10_dataset.py",
            "custom/research/m10_benchmark.py",
        )
    ]
    for folder in ("custom/storage", "custom/storage/repos", "custom/data", "custom/engine"):
        files += list(Path(folder).glob("*.py"))
    files += list(Path("custom/configs").glob("*.json"))
    files.extend(Path(p) for p in extra)
    for path in files:
        assert path.is_file() and not path.is_symlink(), path
        dest = out / path
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(path, dest)
    (out / "app.py").write_text(f"from custom.api.{module} import app as app\n")
    (out / "vercel.json").write_text(json.dumps({"framework": "fastapi"}))
    (out / ".vercelignore").write_text("**/__pycache__\n**/*.pyc\n**/*.db\n**/*.env*\n**/.git\n")
    print("Prepared", len(files), "files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    package(args.datasets, args.out)
