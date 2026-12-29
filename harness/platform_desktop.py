"""Windows desktop integration used by the tool registry."""

from .desktop import BUILTIN_APPS, SHORTCUTS, Desktop, launch, launch_target

__all__ = ["BUILTIN_APPS", "SHORTCUTS", "Desktop", "launch", "launch_target"]
