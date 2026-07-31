"""Fast-layer humidity control: pick the cheapest ventilation that respects a humidity limit.

The controller is pure: it is parameterised by a ``predict_rh`` callable returning the predicted
relative humidities for a candidate roof opening. Passing **one** prediction (a nominal forecast)
gives a deterministic controller; passing **many** (a weather ensemble) plus ``epsilon > 0`` gives
a chance-constrained one, ``P(RH > limit) <= epsilon``.

That split is the whole experiment. Satisfying the limit *in the mean* leaves it violated in about
half of the realised futures; requiring it with probability ``1 - epsilon`` forces extra
ventilation, which costs gas. Measuring **violations** (not expected margin) is deliberate: this
repository previously measured the wrong output and concluded, wrongly, that uncertainty modelling
bought nothing.

Ventilating more always satisfies the limit better and always costs more heat, so the optimal
choice is the *smallest* opening that passes — no search over the objective is needed.
"""

from __future__ import annotations


def choose_roof_opening(candidates, predict_rh, *, limit: float, epsilon: float) -> float:
    """Smallest candidate opening whose predicted humidity satisfies the (chance) constraint.

    ``epsilon`` is the tolerated probability of exceeding ``limit``. With a single prediction and
    ``epsilon = 0`` this reduces to "the mean forecast must respect the limit". If no candidate
    passes, the widest opening is returned (best effort).
    """

    openings = sorted(candidates)
    if not openings:
        raise ValueError("need at least one candidate roof opening")
    if not 0.0 <= epsilon <= 1.0:
        raise ValueError("epsilon must be a probability in [0, 1]")

    for roof in openings:
        predictions = list(predict_rh(roof))
        if not predictions:
            raise ValueError("predict_rh must return at least one prediction")
        exceeding = sum(1 for rh in predictions if rh > limit)
        if exceeding / len(predictions) <= epsilon:
            return roof
    return openings[-1]


def choose_actuation_for_lower_bound(candidates, predict, *, limit: float, epsilon: float) -> float:
    """Cheapest actuation whose ensemble stays ABOVE ``limit`` with probability ``1 - epsilon``.

    The mirror of :func:`choose_roof_opening` for a lower-bounded state. Humidity is capped from
    above by ventilating more; air temperature is floored from below by heating more. Both share
    the structure that makes the chance-constrained comparison meaningful: the actuation is
    monotone in the constrained quantity and monotone in cost, so the cheapest feasible candidate
    is the smallest feasible one and a search is a scan.

    Kept as a separate function rather than a ``direction`` flag on the other one because the
    comparison operator is the entire content of each: fusing them would hide it behind a
    parameter, in a module whose whole purpose is to make that choice explicit.
    """

    ordered = sorted(candidates)
    if not ordered:
        raise ValueError("candidates must not be empty")
    if not 0.0 <= epsilon <= 1.0:
        raise ValueError("epsilon must be a probability in [0, 1]")
    for candidate in ordered:
        predictions = list(predict(candidate))
        if not predictions:
            raise ValueError("predict must yield at least one prediction")
        below = sum(1 for value in predictions if value < limit)
        if below / len(predictions) <= epsilon:
            return candidate
    return ordered[-1]
