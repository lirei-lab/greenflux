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
