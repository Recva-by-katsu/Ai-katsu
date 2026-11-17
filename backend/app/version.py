"""Single source of truth for the application version.

`install.sh`, the dashboard and the API all report the same string, so bump it
here only (plus dashboard/package.json and API.md, which CI checks for drift).
"""

__version__ = "1.0.4"
