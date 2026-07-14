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
