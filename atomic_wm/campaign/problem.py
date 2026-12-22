"""Science problem -> campaign submit body (the Campaign Manager's side).

A client states *what* it wants solved; the ``atomic_campaign`` plugin
turns that into the campaign it runs (``POST problems/{sid}``).  The
translation lives here, next to the Campaign Manager, and not in the
broker: the broker only routes and controls.

    {"problem": "gb_transition", "steps": [63000, 96000, 108000],
     "goal_frames": 1}
    {"problem": "synthetic_steering", "frames": 8}

Each kind is translated by the body builder its workload already has
(:func:`atomic_gb.gb_frame.submit_body`,
:func:`atomic_wm.workload.frames.synthetic_submit_body`), so a campaign
submitted as a problem is the very campaign the matching spec gives.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from atomic_wm.workload.frames import synthetic_submit_body

# the frame file name of a grain-boundary step, as in the demo frame set
GB_PATTERN = 'dump.gbstep1.{step}.cfg'


class ProblemError(ValueError):
    """A problem document the Campaign Manager cannot translate (-> 400)."""


# ---------------------------------------------------------------------------
# the most frames (or steps) one problem may ask for: a campaign is built
# and kept in memory and in the state file
MAX_FRAMES = 10000


def _int(doc: Dict[str, Any], key: str, default: Optional[int],
         minimum: int = 1, maximum: int = MAX_FRAMES) -> Optional[int]:
    value = doc.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) \
            or not minimum <= value <= maximum:
        raise ProblemError('%s must be an integer in [%d, %d], got %r'
                           % (key, minimum, maximum, value))
    return value


def _check_keys(doc: Dict[str, Any], allowed: tuple) -> None:
    extra = sorted(set(doc) - set(allowed) - {'problem', 'name'})
    if extra:
        raise ProblemError('problem %r: unknown key(s) %s'
                           % (doc['problem'], ', '.join(extra)))


# ---------------------------------------------------------------------------
def _gb_transition(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Grain-boundary frames in transition: ``steps``, ``goal_frames``."""

    _check_keys(doc, ('steps', 'goal_frames', 'pattern', 'cores'))
    steps = doc.get('steps')
    if not isinstance(steps, list) or not steps or \
            any(isinstance(s, bool) or not isinstance(s, int) for s in steps):
        raise ProblemError('steps must be a non-empty list of integers')
    if len(steps) > MAX_FRAMES:
        raise ProblemError('steps: at most %d, got %d'
                           % (MAX_FRAMES, len(steps)))
    pattern = doc.get('pattern', GB_PATTERN)
    if not isinstance(pattern, str) or '{step}' not in pattern:
        raise ProblemError("pattern must be a string with a '{step}' "
                           'placeholder')
    try:
        # the grain-boundary workload is a separate package (contrib/gb_frames)
        from atomic_gb import gb_frame
    except ImportError as e:
        raise ProblemError('problem gb_transition needs the atomic-gb '
                           'package (contrib/gb_frames)') from e
    return gb_frame.submit_body(pattern, steps,
                                cores=_int(doc, 'cores', 4),
                                goal=_int(doc, 'goal_frames', None))


def _synthetic_steering(doc: Dict[str, Any]) -> Dict[str, Any]:
    """The synthetic steering demo: ``frames``, ``seed``, ``goal_frames``."""

    _check_keys(doc, ('frames', 'seed', 'goal_frames'))
    aucam = {}
    goal  = _int(doc, 'goal_frames', None)
    if goal is not None:
        aucam['goal_good_frames'] = goal
    return synthetic_submit_body(_int(doc, 'frames', 10),
                                 _int(doc, 'seed', 0, minimum=0,
                                      maximum=2 ** 31 - 1), **aucam)


PROBLEMS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    'gb_transition'     : _gb_transition,
    'synthetic_steering': _synthetic_steering,
}


# ---------------------------------------------------------------------------
def campaign_body(doc: Any) -> Dict[str, Any]:
    """The ``campaigns/{sid}`` submit body that solves the problem *doc*."""

    if not isinstance(doc, dict):
        raise ProblemError('a problem is a JSON object')
    kind = doc.get('problem')
    if not isinstance(kind, str) or kind not in PROBLEMS:
        raise ProblemError('unknown problem %r (known: %s)'
                           % (kind, ', '.join(sorted(PROBLEMS))))
    body = PROBLEMS[kind](doc)
    name = doc.get('name')
    if name is not None:
        if not isinstance(name, str) or not name:
            raise ProblemError('name must be a non-empty string')
        body['name'] = name
    return body
