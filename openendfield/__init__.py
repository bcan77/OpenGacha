"""Thin OpenGacha Studio adapter for Arknights: Endfield (100% Rust engine backend)."""
from __future__ import annotations

__version__ = "2.6.2"

from .gui import build_endfield_window, make_endfield_backend, open_endfield_explorer

__all__ = [
    "__version__",
    "build_endfield_window",
    "make_endfield_backend",
    "open_endfield_explorer",
]
