"""Compatibility entry for the deployed backfill command."""
from runpy import run_module


if __name__ == "__main__":
    run_module("radar5.retrieval.index_sync", run_name="__main__")
