"""Doctor diagnostics, one-click autofix, and sanitized bug-report export (SPEC §11.2)."""

from .diagnostics import autofix, run_diagnostics, sanitized_report

__all__ = ["autofix", "run_diagnostics", "sanitized_report"]
