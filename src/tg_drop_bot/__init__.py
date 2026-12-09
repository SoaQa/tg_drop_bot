import os

__all__ = ["__version__", "__build__"]

__version__ = "0.42.0"
__build__ = os.environ.get("APP_BUILD_ID") or __version__
