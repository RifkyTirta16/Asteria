"""Build a private 24h paper Preview without local files, datasets, or production bots."""

import argparse
import json
from pathlib import Path
from custom.scripts.package_m11_preview import stage_app


def package(out: Path):
    out.mkdir(parents=True, exist_ok=False)
    stage_app(
        out,
        "m12_preview",
        (
            "custom/api/m12_preview.py",
            "custom/api/routers/m12.py",
            "custom/api/services/accounts.py",
            "custom/research/m12_market.py",
            "custom/research/m12_assets/index.html",
            "custom/research/m12_assets/study.js",
            "custom/workers/m12_forward.py",
            "custom/workers/m12_queue.py",
            "custom/workers/advisor.py",
            "custom/workers/automation_runner.py",
            "custom/workers/autonomous_core.py",
        ),
    )
    requirements = (out / "requirements.txt").read_text().splitlines() + ["vercel-queue==0.11.6"]
    (out / "requirements.txt").write_text("\n".join(requirements) + "\n")
    (out / "pyproject.toml").write_text(
        '[project]\nname="asteria-m12"\nversion="0.1.0"\nrequires-python=">=3.14"\n'
        + "dependencies="
        + json.dumps(requirements)
        + "\n\n"
        + '[[tool.vercel.subscribers]]\nentrypoint="custom.workers.m12_queue"\n'
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    package(parser.parse_args().out)
