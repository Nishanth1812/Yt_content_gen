"""Print read-only performance summaries for generated pipeline runs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.config import PipelineConfig
from pipeline.benchmark import summarize_manifests


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize PlotFlicks run manifests")
    parser.add_argument(
        "--content-root",
        default=PipelineConfig.content_root,
        help="Content workspace containing Final Videos/",
    )
    args = parser.parse_args()
    print(json.dumps(summarize_manifests(args.content_root), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
