"""Vercel entry point: the same FastAPI app, run as one serverless function."""
import os
import sys

# a serverless invocation is one request: no background threads, so run inline
os.environ.setdefault("QATAF_SYNC", "1")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app  # noqa: E402,F401
