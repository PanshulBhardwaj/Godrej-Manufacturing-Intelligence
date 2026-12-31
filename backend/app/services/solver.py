"""One place that says what a solver result means. A solver that stopped is never reported as an order that cannot be made."""
from __future__ import annotations

from ortools.linear_solver import pywraplp

S = pywraplp.Solver
SOLVED = ("optimal", "feasible")          # there is a plan; "feasible" = not proven to be the best one


class NoAnswer(Exception):
    """The solver ended without a plan and without proof that there is none."""

    def __init__(self, kind: str, text: str):
        super().__init__(text)
        self.kind, self.text = kind, text


class Plan(dict):
    """plant -> units. proven=False: the plan can be carried out, but a better one was not ruled out."""

    def __init__(self, v, proven: bool = True, cost: float | None = None):
        super().__init__(v)
        self.proven, self.cost = proven, cost


def outcome(s) -> bool | None:
    """Solve. True = proven best, False = a plan, not proven best, None = proven impossible. Anything else raises NoAnswer."""
    exact = pywraplp.MPSolverParameters()
    exact.SetDoubleParam(exact.RELATIVE_MIP_GAP, 1e-9)        # the library stops 0.01% short of the best plan by default and still calls it optimal
    exact.SetDoubleParam(exact.PRIMAL_TOLERANCE, 1e-9)    # the usual 1e-7 is relative: from millions of units on it is whole units over a plant's capacity
    st = s.Solve(exact)
    if st == S.OPTIMAL:
        return True
    if st == S.FEASIBLE:
        return False
    if st == S.INFEASIBLE:
        return None
    if st == S.NOT_SOLVED:
        raise NoAnswer("time_limit", "The calculation reached its time limit before it found a plan.")
    if st == S.UNBOUNDED:
        raise NoAnswer("unbounded", "The calculation has no lower limit on cost, which points to a wrong figure in the data.")
    if st == S.MODEL_INVALID:
        raise NoAnswer("invalid_model", "The calculation could not be set up from this data.")
    raise NoAnswer("technical", "The calculation stopped because of a technical problem.")
