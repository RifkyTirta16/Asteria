"""Offline & live walk-forward research modules for Fincept Futures."""

from __future__ import annotations

from typing import Any

__all__ = [
    "DEFAULT_OUT_JSON",
    "DEFAULT_OUT_MD",
    "RangingResearchReport",
    "build_multi_fold_windows",
    "evaluate_ranging_walk_forward",
    "render_indonesian_report_markdown",
    "run_and_save_ranging_research",
    "slice_dataset_for_window",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from custom.research import walk_forward_ranging

        return getattr(walk_forward_ranging, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
