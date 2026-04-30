"""Compatibility entrypoint that forwards to the price-scoring CLI.

Run with:
    python rental_pipeline.py
"""

from __future__ import annotations

from price_scoring.cli import main


if __name__ == "__main__":
    main()
