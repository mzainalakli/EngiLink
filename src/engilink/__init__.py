"""EngiLink: jembatan antara Claude dan perangkat lunak teknik."""

try:  # ditulis oleh workflow rilis dari nama tag
    from ._version import __version__
except ImportError:  # saat pengembangan
    __version__ = "0.0.0+dev"

APP_NAME = "EngiLink"
GITHUB_REPO = "mzainalakli/EngiLink"
MCP_NAME = "engilink"
