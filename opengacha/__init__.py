"""OpenGacha — Multi-Game Asset Launcher & Studio (MainLauncher core)."""
from __future__ import annotations

__version__ = "2.2.1"
APP_NAME = "OpenGacha"

from . import installer, theme
from .registry import ComponentSpec, GameDescriptor, GameRegistry, get_registry

__all__ = [
    "__version__",
    "APP_NAME",
    "ComponentSpec",
    "GameDescriptor",
    "GameRegistry",
    "get_registry",
    "installer",
    "theme",
]
