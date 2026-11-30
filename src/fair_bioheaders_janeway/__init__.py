"""Bounded Janeway-side verification worker slice for FAIR-bioHeaders.

This package provides a versioned request/result contract, a bounded subprocess
worker, and a Janeway-side adapter that normalizes journal and preprint
verification requests. It reuses installed Tools-Python / fair-bioheaders-tools
APIs for supported FHR schema and integrity behavior; it does not implement
header parsing, checksum algorithms, schema validation, or export semantics.
"""
