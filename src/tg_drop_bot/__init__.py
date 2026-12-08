import os

__all__ = ["__version__", "__build__"]

# Frozen package metadata on feature/client-games. Experiments use the Git SHA.
__version__ = "0.46.0"
__build__ = os.environ.get("APP_BUILD_ID") or __version__
