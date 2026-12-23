"""A minimal, trace-first agent harness for HarnessBench.

The package implements one agent loop around an OpenAI-compatible chat
completions endpoint, a small workspace-confined tool box, and a step-level
trajectory recorder.  It is intentionally dependency-free so the image only
needs the pinned task toolchain.
"""

__version__ = "0.2.3"
