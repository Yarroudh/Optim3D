"""Public interface for Optim3D."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("optim3d")
except PackageNotFoundError:
    __version__ = "uninstalled"

from .project import Project

__all__ = ["Project", "__version__"]
