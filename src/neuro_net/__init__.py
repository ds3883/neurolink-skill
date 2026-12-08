# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Headless graph engine. No dependency on the NeuroLink profiler or an LLM."""

from .core import Graph, Permit

__all__ = ["Graph", "Permit"]
