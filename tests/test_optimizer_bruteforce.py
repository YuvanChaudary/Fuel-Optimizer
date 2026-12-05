"""Independent exhaustive brute-force reference solver and verification suite.

This module implements a standalone exhaustive reference solver for small synthetic
fuel-station graphs (1 to 5 stations) to verify the physical feasibility and cost
behavior of ``optimize_fuel_plan``.

Independence guarantee:
- The exhaustive solver uses ONLY raw domain input structures and documented math constants.
- It NEVER calls ``optimize_fuel_plan``, ``FuelOptimizerService``, ``cost_calculator``,
  or greedy target-selection logic.
"""

from __future__ import annotations

import sys
import unittest
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.routing.domain import (
    EPSILON,
    FinishNode,
    FuelStation,
    NoFeasibleFuelPlan,
    StartNode,
    VehicleConfig,
)
from apps.routing.services.fuel_optimizer import optimize_fuel_plan


@dataclass(frozen=True)
class ExhaustiveSolution:
    """Result returned by the independent brute-force reference solver."""

    feasible: bool
    minimum_cost: float | None
    purchases_by_station: tuple[tuple[str, float], ...]
    path: tuple[str, ...]
    paths_evaluated: int


def _bf_leg_miles(
    u_route: float,
    u_egress: float,
    v_route: float,
    v_access: float,
) -> float:
    """Standalone effective leg formula independent of production helpers."""
    return (v_route - u_route) + u_egress + v_access


def _deduplicate_quantities(raw_quantities: list[float]) -> list[float]:
    """Deduplicate candidate fuel quantities within EPSILON in ascending order."""
    sorted_vals = sorted(raw_quantities)
    unique: list[float] = []
    for val in sorted_vals:
        if not unique or abs(val - unique[-1]) > EPSILON:
            unique.append(val)
    return unique


def solve_exhaustive_reference(
    stations: list[FuelStation],
    finish_route_miles: float,
    vehicle: VehicleConfig | None = None,
    start: StartNode | None = None,
    finish_access_miles: float = 0.0,
) -> ExhaustiveSolution:
    """Independently enumerate event-based feasible purchasing paths on small station graphs.

    Candidate purchase quantities at each station are generated from:
    - minimum extra fuel to reach each feasible forward station;
    - minimum extra fuel to reach finish;
    - quantity required to fill the tank to capacity.

    For continuous linear fuel purchasing with fixed station prices and linear fuel
    consumption, optimal purchase decisions on acyclic forward station graphs occur at
    these exact event quantities (arrive empty at a target station/finish or fill full).
    """
    veh = vehicle or VehicleConfig()
    st_node = start or StartNode()
    ordered = sorted(stations, key=lambda s: (s.route_miles, s.station_id))

    cap = veh.tank_capacity_gallons
    mpg = veh.mpg
    full_range = cap * mpg
    finish_rt = finish_route_miles

    best_cost: float | None = None
    best_purchases: tuple[tuple[str, float], ...] = ()
    best_path: tuple[str, ...] = ()
    paths_evaluated = 0

    def _dfs_from_station(
        idx: int,
        fuel_arrival: float,
        cost_so_far: float,
        purchases: tuple[tuple[str, float], ...],
        path: tuple[str, ...],
    ) -> None:
        nonlocal best_cost, best_purchases, best_path, paths_evaluated

        curr = ordered[idx]
        raw_candidates: list[float] = []

        # Candidate: exact fill to tank capacity.
        fill_qty = max(0.0, cap - fuel_arrival)
        raw_candidates.append(0.0 if fill_qty < 0.0 else fill_qty)

        # Candidate: exact purchase to reach Finish.
        leg_finish = _bf_leg_miles(curr.route_miles, curr.egress_miles, finish_rt, finish_access_miles)
        if leg_finish <= full_range + EPSILON:
            req_finish = max(0.0, leg_finish / mpg - fuel_arrival)
            raw_candidates.append(req_finish)

        # Candidate: exact purchase to reach each forward station j > idx.
        forward_targets: list[tuple[int, float]] = []
        for j in range(idx + 1, len(ordered)):
            nxt = ordered[j]
            if nxt.route_miles <= curr.route_miles or nxt.route_miles >= finish_rt:
                continue
            leg_j = _bf_leg_miles(curr.route_miles, curr.egress_miles, nxt.route_miles, nxt.access_miles)
            if leg_j <= full_range + EPSILON:
                forward_targets.append((j, leg_j))
                req_j = max(0.0, leg_j / mpg - fuel_arrival)
                raw_candidates.append(req_j)

        valid_candidates: list[float] = []
        for qty in raw_candidates:
            if qty < -EPSILON:
                continue
            q = 0.0 if qty < 0.0 else qty
            if fuel_arrival + q > cap + EPSILON:
                continue
            if fuel_arrival + q > cap:
                q = max(0.0, cap - fuel_arrival)
            valid_candidates.append(q)

        for q in _deduplicate_quantities(valid_candidates):
            fuel_depart = min(cap, fuel_arrival + q)
            new_cost = cost_so_far + q * curr.price_per_gallon
            new_purchases = (
                purchases + ((curr.station_id, q),) if q > EPSILON else purchases
            )

            # Option A: travel directly from curr to Finish if feasible with fuel_depart.
            if leg_finish <= fuel_depart * mpg + EPSILON:
                paths_evaluated += 1
                if best_cost is None or new_cost < best_cost - EPSILON:
                    best_cost = new_cost
                    best_purchases = new_purchases
                    best_path = path + (FinishNode(route_miles=finish_rt).node_id,)

            # Option B: travel to any reachable forward station j.
            for j, leg_j in forward_targets:
                if leg_j <= fuel_depart * mpg + EPSILON:
                    raw_next_fuel = fuel_depart - leg_j / mpg
                    if raw_next_fuel < -EPSILON:
                        continue
                    next_fuel = 0.0 if raw_next_fuel < 0.0 else raw_next_fuel
                    _dfs_from_station(
                        j,
                        next_fuel,
                        new_cost,
                        new_purchases,
                        path + (ordered[j].station_id,),
                    )

    # Start node transitions (cannot purchase fuel at start).
    start_fuel = veh.starting_fuel_gallons
    start_range = start_fuel * mpg
    leg_start_finish = _bf_leg_miles(
        st_node.route_miles, st_node.egress_miles, finish_rt, finish_access_miles
    )
    if leg_start_finish <= start_range + EPSILON:
        paths_evaluated += 1
        best_cost = 0.0
        best_purchases = ()
        best_path = (st_node.node_id, "finish")

    for j, st in enumerate(ordered):
        if st.route_miles <= st_node.route_miles or st.route_miles >= finish_rt:
            continue
        leg_sj = _bf_leg_miles(st_node.route_miles, st_node.egress_miles, st.route_miles, st.access_miles)
        if leg_sj <= start_range + EPSILON:
            raw_fuel = start_fuel - leg_sj / mpg
            if raw_fuel >= -EPSILON:
                _dfs_from_station(
                    j,
                    0.0 if raw_fuel < 0.0 else raw_fuel,
                    0.0,
                    (),
                    (st_node.node_id, st.station_id),
                )

    return ExhaustiveSolution(
        feasible=best_cost is not None,
        minimum_cost=best_cost,
        purchases_by_station=best_purchases,
        path=best_path,
        paths_evaluated=paths_evaluated,
    )


def _st(
    sid: str,
    route_miles: float,
    price: float,
    access: float = 0.0,
    egress: float = 0.0,
) -> FuelStation:
    return FuelStation(
        station_id=sid,
        route_miles=route_miles,
        price_per_gallon=price,
        access_miles=access,
        egress_miles=egress,
    )


class TestOptimizerAgainstBruteForce(unittest.TestCase):
    """Part 14: Empirical verification comparing greedy optimizer against exhaustive oracle."""

    def _assert_greedy_matches_or_bounds_exhaustive(
        self,
        scenario_name: str,
        stations: list[FuelStation],
        finish_miles: float,
        vehicle: VehicleConfig | None = None,
        expect_feasible: bool = True,
        expect_zero_gap: bool = False,
    ) -> tuple[float | None, float | None, float | None]:
        veh = vehicle or VehicleConfig()
        ref = solve_exhaustive_reference(stations, finish_miles, vehicle=veh)

        if not expect_feasible:
            self.assertFalse(ref.feasible, f"{scenario_name}: brute force unexpectedly feasible")
            with self.assertRaises(NoFeasibleFuelPlan):
                optimize_fuel_plan(stations, finish_miles, vehicle=veh)
            return None, None, None

        self.assertTrue(ref.feasible, f"{scenario_name}: brute force expected feasible")
        assert ref.minimum_cost is not None

        greedy = optimize_fuel_plan(stations, finish_miles, vehicle=veh)

        # Verify physical feasibility, tank bounds, destination arrival, and accounting reconciliation.
        for wp in greedy.waypoints:
            self.assertGreaterEqual(wp.fuel_on_arrival_gallons, -EPSILON)
            self.assertLessEqual(wp.fuel_on_arrival_gallons, veh.tank_capacity_gallons + EPSILON)
            self.assertGreaterEqual(wp.fuel_on_departure_gallons, -EPSILON)
            self.assertLessEqual(wp.fuel_on_departure_gallons, veh.tank_capacity_gallons + EPSILON)
        self.assertEqual(greedy.waypoints[-1].node_type, "finish")
        self.assertFalse(greedy.fuel_accounting.initial_tank_cost_included)

        greedy_cost = greedy.fuel_accounting.en_route_purchase_cost
        cost_gap = greedy_cost - ref.minimum_cost

        # Greedy heuristic cost must never be lower than exhaustive global minimum.
        self.assertGreaterEqual(
            greedy_cost,
            ref.minimum_cost - 1e-6,
            f"{scenario_name}: greedy ({greedy_cost}) beat exhaustive minimum ({ref.minimum_cost})",
        )
        if expect_zero_gap:
            self.assertAlmostEqual(
                cost_gap,
                0.0,
                places=6,
                msg=f"{scenario_name}: expected zero gap, got {cost_gap}",
            )
        return greedy_cost, ref.minimum_cost, cost_gap

    def test_scenario_1_cheaper_station_farther_ahead(self) -> None:
        # Start reaches A (400 mi, $4.00) with 10 gal left. B (550 mi, $2.50), Finish 800 mi.
        stations = [_st("A", 400.0, 4.00), _st("B", 550.0, 2.50)]
        self._assert_greedy_matches_or_bounds_exhaustive(
            "1_cheaper_farther_ahead", stations, 800.0, expect_zero_gap=True
        )

    def test_scenario_2_multiple_expensive_stations_before_cheaper_station(self) -> None:
        # Start -> A (300 mi, $3.80) -> B (650 mi, $4.20) -> C (850 mi, $2.60) -> Finish 1100 mi.
        # At A ($3.80), Rule 4 fills up because C is 550 mi away (> 500 full range);
        # arrives at B ($4.20) with 15 gal, buys only 5 gal to reach C ($2.60), then reaches Finish.
        stations = [_st("A", 300.0, 3.80), _st("B", 650.0, 4.20), _st("C", 850.0, 2.60)]
        self._assert_greedy_matches_or_bounds_exhaustive(
            "2_multiple_expensive_before_cheaper", stations, 1100.0, expect_zero_gap=True
        )

    def test_scenario_3_destination_reachable_without_buying(self) -> None:
        stations = [_st("A", 150.0, 2.00), _st("B", 350.0, 2.50)]
        greedy_cost, ref_min, gap = self._assert_greedy_matches_or_bounds_exhaustive(
            "3_dest_reachable_no_purchase", stations, 480.0, expect_zero_gap=True
        )
        self.assertEqual(greedy_cost, 0.0)
        self.assertEqual(ref_min, 0.0)
        self.assertEqual(gap, 0.0)

    def test_scenario_4_equal_price_stations_with_detours(self) -> None:
        # Station B has slightly larger detour, equal prices; compare greedy tie-break vs optimal.
        stations = [
            _st("A", 250.0, 3.50, access=1.0, egress=1.0),
            _st("B", 450.0, 3.50, access=2.0, egress=2.0),
            _st("C", 700.0, 3.50, access=1.0, egress=1.0),
        ]
        self._assert_greedy_matches_or_bounds_exhaustive(
            "4_equal_price_stations", stations, 900.0, expect_zero_gap=False
        )

    def test_scenario_5_cheap_station_unreachable(self) -> None:
        # C at 920 mi ($1.99) is beyond 500-mile range from B (400 mi), while D at 850 mi ($4.50) is reachable.
        # C cannot be reached from B without visiting D or skipping C (or visiting D then Finish directly).
        stations = [
            _st("A", 200.0, 4.00),
            _st("B", 400.0, 3.80),
            _st("D", 850.0, 4.50),
            _st("C_UNREACHABLE_DIRECT", 920.0, 1.99),
        ]
        self._assert_greedy_matches_or_bounds_exhaustive(
            "5_cheap_station_unreachable_direct", stations, 1050.0, expect_zero_gap=False
        )

    def test_scenario_6_no_feasible_fuel_plan(self) -> None:
        # Gap between A (200) and B (750) is 550 miles > 500 miles full-tank range.
        stations = [_st("A", 200.0, 3.50), _st("B", 750.0, 3.20)]
        self._assert_greedy_matches_or_bounds_exhaustive(
            "6_no_feasible_plan", stations, 900.0, expect_feasible=False
        )

    def test_scenario_7_zero_purchase_waypoint_and_asymmetric_detours(self) -> None:
        # A (400 mi, $4.00, 2/2) -> B (460 mi, $2.80, 1.5/2.5) -> C (800 mi, $3.90, 1/1) -> Finish 1000 mi
        stations = [
            _st("A", 400.0, 4.00, access=2.0, egress=2.0),
            _st("B", 460.0, 2.80, access=1.5, egress=2.5),
            _st("C", 800.0, 3.90, access=1.0, egress=1.0),
        ]
        self._assert_greedy_matches_or_bounds_exhaustive(
            "7_zero_purchase_and_asymmetric_detours", stations, 1000.0, expect_zero_gap=True
        )

    def test_scenario_8_heuristic_cost_gap_honestly_reported(self) -> None:
        # Demonstrate a genuine heuristic cost gap where greedy-by-price incurs a larger detour:
        # Start with 20.0 gal (200.0 mi), Finish at 400.0 mi:
        #   S1 at 100 mi, $3.40/gal, access=20.0, egress=20.0 (+40 detour mi -> 440 effective mi)
        #   S2 at 150 mi, $3.50/gal, access=0.0,  egress=0.0  (+0  detour mi -> 400 effective mi)
        # Greedy at Start minimizes price_per_gallon and chooses S1: buys 24 gal @ $3.40 = $81.60.
        # Exhaustive brute-force picks S2 directly: buys 20 gal @ $3.50 = $70.00 (cost gap = +$11.60).
        veh = VehicleConfig(tank_capacity_gallons=50.0, starting_fuel_gallons=20.0, mpg=10.0)
        stations = [
            _st("S1_CHEAP_DETOUR", 100.0, 3.40, access=20.0, egress=20.0),
            _st("S2_ON_ROUTE", 150.0, 3.50, access=0.0, egress=0.0),
        ]
        greedy_cost, ref_min, gap = self._assert_greedy_matches_or_bounds_exhaustive(
            "8_greedy_heuristic_gap", stations, 400.0, vehicle=veh, expect_zero_gap=False
        )
        assert greedy_cost is not None and ref_min is not None and gap is not None
        self.assertAlmostEqual(greedy_cost, 81.60, places=6)
        self.assertAlmostEqual(ref_min, 70.00, places=6)
        self.assertAlmostEqual(gap, 11.60, places=6)


if __name__ == "__main__":
    unittest.main()
