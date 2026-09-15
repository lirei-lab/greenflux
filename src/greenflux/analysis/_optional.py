"""Lazy, feature-gated access to optional analysis dependencies."""

from __future__ import annotations

from types import ModuleType


def require_cvxpy() -> ModuleType:
    """Import cvxpy or raise a clear install hint (extra: greenflux[planning])."""

    try:
        import cvxpy
    except ImportError as exc:  # pragma: no cover - exercised only when extra missing
        raise ImportError(
            "cvxpy is required for stochastic planning. Install it with: "
            "pip install 'greenflux[planning]'"
        ) from exc
    return cvxpy


def require_pandas() -> ModuleType:
    """Import pandas or raise a clear install hint (extra: greenflux[data])."""

    try:
        import pandas
    except ImportError as exc:  # pragma: no cover - exercised only when extra missing
        raise ImportError(
            "pandas is required to build causal frames. Install it with: "
            "pip install 'greenflux[data]'"
        ) from exc
    return pandas


def require_dowhy() -> ModuleType:
    """Import DoWhy or raise a clear install hint (extra: greenflux[causal])."""

    try:
        import dowhy
    except ImportError as exc:  # pragma: no cover - exercised only when extra missing
        raise ImportError(
            "DoWhy is required to estimate causal effects. Install it with: "
            "pip install 'greenflux[causal]'"
        ) from exc
    return dowhy
