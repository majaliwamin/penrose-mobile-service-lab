"""Modular, read-only-first multi-transport Android device connectivity.

This package extends the existing diagnostics gateway. It never identifies cable
brands or models, never auto-connects, and never performs destructive actions.

Import the concrete service from ``app.services.connectivity.service`` to avoid
an import cycle with the diagnostics command allowlist.
"""
