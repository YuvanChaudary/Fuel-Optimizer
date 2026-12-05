"""Comprehensive unit and boundary tests for Milestone 3 fuel optimizer."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.geospatial.corridor import CorridorCandidate
from apps.geospatial.crs import WGS84Coordinate
from apps.geospatial.detour_estimator import DetourEstimate
from apps.geospatial.spatial_index import StationRecord
from apps.routing.domain import (
    DEFAULT_MPG,
    DEFAULT_STARTING_FUEL_GALLONS,
    DEFAULT_TANK_CAPACITY_GALLONS,
    EPSILON,
    FinishNode,
    FuelAccounting,
    FuelOptimizationError,
    FuelStation,
    FuelStop,
    InvalidFuelPurchase,
    InvalidFuelStation,
    InvalidRouteTransition,
    InvalidVehicleConfiguration,
    NoFeasibleFuelPlan,
    PlanningWaypoint,
    RouteNode,
    StartNode,
    VehicleConfig,
)
from apps.routing.services import (
    FuelOptimizerService,
    build_fuel_accounting,
    calculate_effective_leg_miles,
    calculate_fuel_consumed_gallons,
    calculate_required_purchase_gallons,
    calculate_station_purchase,
    decide_next_step,
    optimize_fuel_plan,
)


def _station(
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
        station_name=f"Station {sid}",
        city="Testville",
        state="TX",
    )


def _assert_physical_and_accounting_invariants(
    test_case: unittest.TestCase,
    result,
) -> None:
    veh = result.vehicle
    # Fuel never negative or above capacity along every waypoint.
    for wp in result.waypoints:
        test_case.assertGreaterEqual(wp.fuel_on_arrival_gallons, -EPSILON)
        test_case.assertLessEqual(wp.fuel_on_arrival_gallons, veh.tank_capacity_gallons + EPSILON)
        test_case.assertGreaterEqual(wp.fuel_on_departure_gallons, -EPSILON)
        test_case.assertLessEqual(wp.fuel_on_departure_gallons, veh.tank_capacity_gallons + EPSILON)

    # Every fuel_stop has positive gallons > EPSILON and matches positive-purchase waypoints.
    for stop in result.fuel_stops:
        test_case.assertGreater(stop.gallons_purchased, EPSILON)
    pos_wps = [wp for wp in result.waypoints if wp.gallons_purchased > EPSILON]
    test_case.assertEqual([s.station_id for s in result.fuel_stops], [w.node_id for w in pos_wps])

    # Terminal waypoint must be finish with no purchase.
    test_case.assertEqual(result.waypoints[0].node_type, "start")
    test_case.assertEqual(result.waypoints[0].gallons_purchased, 0.0)
    test_case.assertEqual(result.waypoints[-1].node_type, "finish")
    test_case.assertEqual(result.waypoints[-1].gallons_purchased, 0.0)

    # Accounting reconciliation.
    acc = result.fuel_accounting
    test_case.assertFalse(acc.initial_tank_cost_included)
    test_case.assertAlmostEqual(
        acc.fuel_consumed_gallons,
        result.total_effective_distance_miles / veh.mpg,
        places=9,
    )
    expected_end = (
        veh.starting_fuel_gallons + acc.en_route_gallons_purchased - acc.fuel_consumed_gallons
    )
    test_case.assertAlmostEqual(acc.ending_fuel_gallons, max(0.0, expected_end), places=9)


class TestVehicleAndInputValidation(unittest.TestCase):
    """Part 12.1: vehicle configuration, station, distance, and purchase validation."""

    def test_default_and_custom_vehicle_configs(self) -> None:
        default_v = VehicleConfig()
        self.assertEqual(default_v.tank_capacity_gallons, DEFAULT_TANK_CAPACITY_GALLONS)
        self.assertEqual(default_v.starting_fuel_gallons, DEFAULT_STARTING_FUEL_GALLONS)
        self.assertEqual(default_v.mpg, DEFAULT_MPG)
        self.assertEqual(default_v.full_tank_range_miles, 500.0)
        self.assertEqual(default_v.starting_range_miles, 500.0)

        partial_v = VehicleConfig(tank_capacity_gallons=40.0, starting_fuel_gallons=20.0, mpg=12.0)
        self.assertEqual(partial_v.full_tank_range_miles, 480.0)
        self.assertEqual(partial_v.starting_range_miles, 240.0)

        zero_v = VehicleConfig(tank_capacity_gallons=50.0, starting_fuel_gallons=0.0, mpg=10.0)
        self.assertEqual(zero_v.starting_fuel_gallons, 0.0)

    def test_invalid_vehicle_parameters_rejected(self) -> None:
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(starting_fuel_gallons=50.01)
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(starting_fuel_gallons=-0.01)
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(mpg=0.0)
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(mpg=-10.0)
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(mpg=float("nan"))
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(mpg=float("inf"))
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(tank_capacity_gallons=0.0)
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(tank_capacity_gallons=-50.0)
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(tank_capacity_gallons=float("nan"))
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(starting_fuel_gallons=float("nan"))
        with self.assertRaises(InvalidVehicleConfiguration):
            VehicleConfig(starting_fuel_gallons=float("inf"))

    def test_invalid_station_data_and_positions_rejected(self) -> None:
        for bad_price in (-1.0, float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(InvalidFuelStation):
                _station("S1", 100.0, bad_price)

        for bad_id in ("", "   "):
            with self.assertRaises(InvalidFuelStation):
                _station(bad_id, 100.0, 3.50)

        with self.assertRaises(InvalidFuelStation):
            _station("S1", -1.0, 3.50)
        with self.assertRaises(InvalidFuelStation):
            _station("S1", 100.0, 3.50, access=-0.1)
        with self.assertRaises(InvalidFuelStation):
            _station("S1", 100.0, 3.50, egress=-0.1)

        # Duplicate IDs and stations past finish rejected.
        with self.assertRaises(InvalidFuelStation):
            optimize_fuel_plan([_station("DUP", 50.0, 3.0), _station("DUP", 100.0, 3.0)], 200.0)
        with self.assertRaises(InvalidRouteTransition):
            optimize_fuel_plan([_station("PAST", 250.0, 3.0)], 200.0)

    def test_invalid_distances_and_purchases_rejected(self) -> None:
        for bad_val in (-1.0, float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(InvalidRouteTransition):
                calculate_fuel_consumed_gallons(bad_val, 10.0)
            with self.assertRaises(InvalidRouteTransition):
                calculate_required_purchase_gallons(bad_val, 10.0, 10.0, 50.0)

        for bad_gal in (-0.01, float("nan"), float("inf")):
            with self.assertRaises(InvalidFuelPurchase):
                calculate_station_purchase("S1", bad_gal, 3.50, 10.0, 50.0)

        # Purchase exceeding tank capacity beyond EPSILON rejected.
        with self.assertRaises(InvalidFuelPurchase):
            calculate_station_purchase("S1", 40.001, 3.50, 10.0, 50.0)


class TestReachabilityAndFloatingPointBoundaries(unittest.TestCase):
    """Parts 12.2 & 13: exact range, capacity, NaN/inf, and EPSILON boundary tests."""

    def test_01_to_03_500_mile_full_tank_boundaries(self) -> None:
        # 1. Exactly 500.0 miles with 50.0 gallons -> reachable, 0 stops, 0 ending fuel.
        res_exact = optimize_fuel_plan([], 500.0)
        self.assertEqual(len(res_exact.fuel_stops), 0)
        self.assertAlmostEqual(res_exact.fuel_accounting.ending_fuel_gallons, 0.0, places=9)
        _assert_physical_and_accounting_invariants(self, res_exact)

        # 2. 500.001 miles with 50.0 gallons and no stations -> unreachable.
        with self.assertRaises(NoFeasibleFuelPlan):
            optimize_fuel_plan([], 500.001)

        # 3. 499.999 miles with 50.0 gallons -> reachable, 0.0001 gal remaining.
        res_under = optimize_fuel_plan([], 499.999)
        self.assertEqual(len(res_under.fuel_stops), 0)
        self.assertAlmostEqual(res_under.fuel_accounting.ending_fuel_gallons, 0.0001, places=9)
        _assert_physical_and_accounting_invariants(self, res_under)

    def test_04_exact_200_mile_range_with_20_gallons(self) -> None:
        veh = VehicleConfig(tank_capacity_gallons=50.0, starting_fuel_gallons=20.0, mpg=10.0)
        res_dest = optimize_fuel_plan([], 200.0, vehicle=veh)
        self.assertEqual(len(res_dest.fuel_stops), 0)
        self.assertAlmostEqual(res_dest.fuel_accounting.ending_fuel_gallons, 0.0, places=9)

        with self.assertRaises(NoFeasibleFuelPlan):
            optimize_fuel_plan([], 200.001, vehicle=veh)

        # Station at exact 200.0-mile boundary vs 200.001-mile boundary from start.
        res_st_ok = optimize_fuel_plan([_station("S1", 200.0, 3.20)], 300.0, vehicle=veh)
        self.assertEqual([s.station_id for s in res_st_ok.fuel_stops], ["S1"])

        with self.assertRaises(NoFeasibleFuelPlan):
            optimize_fuel_plan([_station("S1", 200.001, 3.20)], 300.0, vehicle=veh)

    def test_05_to_07_cheaper_station_range_boundaries(self) -> None:
        veh = VehicleConfig()
        # Direct step-level verification of Rule 2 vs Rule 3 at the exact 200.0-mile boundary:
        # Station A at 300 mi ($4.00) with 20.0 gal current fuel -> 200.0 mi available range.
        a = _station("A", 300.0, 4.00)
        b_exact = _station("B", 500.0, 3.00)
        finish_rt = FinishNode(route_miles=900.0).to_route_node()
        d_rule2 = decide_next_step(
            curr_node=a.to_route_node(),
            curr_fuel=20.0,
            ordered_stations=[a, b_exact],
            station_nodes={"A": a.to_route_node(), "B": b_exact.to_route_node()},
            finish_rt=finish_rt,
            vehicle=veh,
        )
        self.assertEqual(d_rule2.decision_rule, "rule_2_cheaper_in_range")
        self.assertEqual(d_rule2.target_node.node_id, "B")
        self.assertEqual(d_rule2.purchase_gallons, 0.0)

        # At 500.001 mi (200.001 mi ahead > 200.0 mi current range), Rule 3 partial purchase of 0.0001 gal triggers.
        b_over = _station("B", 500.001, 3.00)
        d_rule3 = decide_next_step(
            curr_node=a.to_route_node(),
            curr_fuel=20.0,
            ordered_stations=[a, b_over],
            station_nodes={"A": a.to_route_node(), "B": b_over.to_route_node()},
            finish_rt=finish_rt,
            vehicle=veh,
        )
        self.assertEqual(d_rule3.decision_rule, "rule_3_partial_refuel_to_cheaper")
        self.assertEqual(d_rule3.target_node.node_id, "B")
        self.assertAlmostEqual(d_rule3.purchase_gallons, 0.0001, places=9)

        # End-to-end Rule 3: B at 550 mi ($3.00) is outside Start's 500-mi range, so Start stops at A (400 mi, $4.00),
        # which purchases only 5.0 gal to reach B!
        res_partial = optimize_fuel_plan(
            [_station("A", 400.0, 4.00), _station("B", 550.0, 3.00)],
            700.0,
        )
        self.assertEqual([s.station_id for s in res_partial.fuel_stops], ["A", "B"])
        self.assertAlmostEqual(res_partial.fuel_stops[0].gallons_purchased, 5.0, places=9)
        self.assertAlmostEqual(res_partial.fuel_stops[1].gallons_purchased, 15.0, places=9)
        _assert_physical_and_accounting_invariants(self, res_partial)

        # C at 950 mi ($2.00) is 550 mi from A (400 mi, $4.00 -> beyond 500 full-tank range), while B at 700 mi ($4.50)
        # is 300 mi ahead: Rule 4 fills to capacity (50.0 gal) at A.
        res_beyond = optimize_fuel_plan(
            [_station("A", 400.0, 4.00), _station("B", 700.0, 4.50), _station("C", 950.0, 2.00)],
            1100.0,
        )
        self.assertEqual(res_beyond.fuel_stops[0].station_id, "A")
        self.assertAlmostEqual(res_beyond.fuel_stops[0].fuel_after_purchase_gallons, 50.0, places=9)
        _assert_physical_and_accounting_invariants(self, res_beyond)

    def test_08_and_09_exact_and_over_tank_capacity_purchases(self) -> None:
        # Exact tank-capacity purchase: 0.0 current fuel + 50.0 gal purchase = 50.0 gal.
        p = calculate_station_purchase("S1", 50.0, 3.50, current_fuel_gallons=0.0, tank_capacity_gallons=50.0)
        self.assertAlmostEqual(p.gallons_purchased, 50.0, places=9)

        # Tiny float residual within EPSILON clamps safely to remaining capacity.
        p_eps = calculate_station_purchase(
            "S1", 50.0 + 1e-11, 3.50, current_fuel_gallons=0.0, tank_capacity_gallons=50.0
        )
        self.assertAlmostEqual(p_eps.gallons_purchased, 50.0, places=9)

        # Purchase exceeding capacity beyond EPSILON raises InvalidFuelPurchase.
        with self.assertRaises(InvalidFuelPurchase):
            calculate_station_purchase(
                "S1", 50.0 + 1e-5, 3.50, current_fuel_gallons=0.0, tank_capacity_gallons=50.0
            )

    def test_10_to_13_nan_and_infinity_rejected_across_all_fields(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(InvalidRouteTransition):
                FinishNode(route_miles=bad)
            with self.assertRaises(InvalidFuelPurchase):
                calculate_station_purchase("S1", bad, 3.0, 10.0, 50.0)
            with self.assertRaises(InvalidVehicleConfiguration):
                VehicleConfig(mpg=bad)
            with self.assertRaises(InvalidFuelStation):
                _station("S1", 100.0, bad)


class TestOptimizationBehavior(unittest.TestCase):
    """Part 12.3: Greedy rules 1-5, tie-breaking, zero-purchase waypoints, and loops."""

    def test_start_equals_finish_and_destination_checked_before_buying(self) -> None:
        res_zero = optimize_fuel_plan([], 0.0)
        self.assertEqual(res_zero.fuel_stops, ())
        self.assertEqual(res_zero.total_effective_distance_miles, 0.0)
        self.assertEqual([w.node_id for w in res_zero.waypoints], ["start", "finish"])

        # Destination at 400 mi is reachable with starting 50 gal even with cheap station at 200 mi.
        res_direct = optimize_fuel_plan([_station("CHEAP", 200.0, 1.50)], 400.0)
        self.assertEqual(res_direct.fuel_stops, ())
        self.assertEqual([w.node_id for w in res_direct.waypoints], ["start", "finish"])

    def test_virtual_start_selects_cheapest_first_without_buying_at_start(self) -> None:
        # Partial start tank: 20 gal = 200 mi. Station S3 ($2.50 at 300 mi) is out of starting range.
        # S1 ($3.80 at 100 mi) vs S2 ($3.40 at 180 mi): must choose S2 from start with 0 purchased at start.
        veh = VehicleConfig(tank_capacity_gallons=50.0, starting_fuel_gallons=20.0, mpg=10.0)
        res = optimize_fuel_plan(
            [_station("S1", 100.0, 3.80), _station("S2", 180.0, 3.40), _station("S3", 300.0, 2.50)],
            400.0,
            vehicle=veh,
        )
        self.assertEqual(res.waypoints[0].node_id, "start")
        self.assertEqual(res.waypoints[0].gallons_purchased, 0.0)
        self.assertEqual(res.waypoints[1].node_id, "S2")
        self.assertEqual([s.station_id for s in res.fuel_stops], ["S2", "S3"])
        _assert_physical_and_accounting_invariants(self, res)

    def test_rule_3_selects_closer_cheaper_station_before_finish(self) -> None:
        # Verify Target Selection Priority Clarification:
        # Start reaches S1 at 450 mi ($4.00, 5 gal left = 50 mi range). Finish at 750 mi (300 mi from S1,
        # reachable on full tank). S2 at 600 mi ($2.50) is 150 mi from S1 (< Finish 300 mi).
        # Must stop at S2 first (buying only 10 gal at S1), NOT go directly S1 -> Finish!
        res = optimize_fuel_plan(
            [_station("S1", 450.0, 4.00), _station("S2", 600.0, 2.50)],
            750.0,
        )
        self.assertEqual([s.station_id for s in res.fuel_stops], ["S1", "S2"])
        self.assertAlmostEqual(res.fuel_stops[0].gallons_purchased, 10.0, places=9)
        self.assertAlmostEqual(res.fuel_stops[1].gallons_purchased, 15.0, places=9)
        _assert_physical_and_accounting_invariants(self, res)

    def test_equal_price_tie_broken_by_farthest_route_position(self) -> None:
        # At Start (50 gal -> 500 mi), S_NEAR (100 mi, $3.50) and S_FAR (400 mi, $3.50) have equal prices;
        # must advance to S_FAR directly.
        res = optimize_fuel_plan(
            [_station("S_NEAR", 100.0, 3.50), _station("S_FAR", 400.0, 3.50)],
            600.0,
        )
        self.assertEqual([s.station_id for s in res.fuel_stops], ["S_FAR"])
        self.assertEqual([w.node_id for w in res.waypoints], ["start", "S_FAR", "finish"])

    def test_loop_and_non_forward_prevention(self) -> None:
        a = _station("A", 100.0, 3.50)
        b = _station("B", 100.0, 3.20)
        with self.assertRaises(InvalidRouteTransition):
            calculate_effective_leg_miles(a, b)  # zero progress rejected
        with self.assertRaises(InvalidRouteTransition):
            calculate_effective_leg_miles(b, _station("C", 90.0, 3.00))  # backward rejected

        # Direct test of repeated state guard by mocking a cyclic step decision returning to start:
        bad_forward = _station("LOOP", 100.0, 3.00)
        with patch.object(
            FuelStation,
            "to_route_node",
            side_effect=[
                RouteNode("LOOP", "station", 0.0, price_per_gallon=3.00),
            ],
        ):
            with self.assertRaises(InvalidRouteTransition):
                optimize_fuel_plan([bad_forward], 700.0)


class TestFuelAccountingAndGeospatialBridge(unittest.TestCase):
    """Part 12.4: Detour accounting, reconciliation, and Milestone 2 bridge."""

    def test_docs_04_detour_numerical_example_accounting(self) -> None:
        # Exact example from docs/04_FUEL_OPTIMIZER.md lines 88-96:
        # Start(0)->A(100,1.5/1.5)->B(190,1.5/1.5)->Finish(200) => 206.0 miles, 20.6 gal.
        start = StartNode()
        a = _station("A", 100.0, 3.50, access=1.5, egress=1.5)
        b = _station("B", 190.0, 3.20, access=1.5, egress=1.5)
        finish = FinishNode(route_miles=200.0)

        leg_sa = calculate_effective_leg_miles(start, a)
        leg_ab = calculate_effective_leg_miles(a, b)
        leg_bf = calculate_effective_leg_miles(b, finish)
        self.assertAlmostEqual(leg_sa, 101.5, places=9)
        self.assertAlmostEqual(leg_ab, 93.0, places=9)
        self.assertAlmostEqual(leg_bf, 11.5, places=9)
        self.assertAlmostEqual(leg_sa + leg_ab + leg_bf, 206.0, places=9)

        acc = build_fuel_accounting(
            starting_fuel_gallons=50.0,
            tank_capacity_gallons=50.0,
            mpg=10.0,
            total_effective_distance_miles=206.0,
            fuel_stops=[],
            expected_ending_fuel_gallons=29.4,
        )
        d = acc.to_dict()
        self.assertAlmostEqual(d["fuel_consumed_gallons"], 20.6, places=9)
        self.assertAlmostEqual(d["en_route_gallons_purchased"], 0.0, places=9)
        self.assertAlmostEqual(d["en_route_purchase_cost"], 0.0, places=9)
        self.assertAlmostEqual(d["ending_fuel_gallons"], 29.4, places=9)
        self.assertIs(d["initial_tank_cost_included"], False)

    def test_access_and_egress_applied_once_including_zero_purchase_waypoint(self) -> None:
        # End-to-end detour accounting:
        # Start(0) -> A(400, 3/3, $3.00) -> B(850, 2/2, $3.50) -> Finish(1000)
        # Start -> A = 403 mi (9.7 gal left); A fills 40.3 gal to 50.0 gal ($120.90)
        # A -> B = 450 + 3 + 2 = 455 mi (4.5 gal left)
        # B -> Finish = 150 + 2 = 152 mi; B buys 10.7 gal @ $3.50 ($37.45)
        # Total effective = 403 + 455 + 152 = 1010.0 mi; consumed = 101.0 gal; purchased = 51.0 gal; ending = 0.0!
        res = optimize_fuel_plan(
            [
                _station("A", 400.0, 3.00, access=3.0, egress=3.0),
                _station("B", 850.0, 3.50, access=2.0, egress=2.0),
            ],
            1000.0,
        )
        self.assertEqual([w.node_id for w in res.waypoints], ["start", "A", "B", "finish"])
        self.assertEqual([s.station_id for s in res.fuel_stops], ["A", "B"])
        self.assertAlmostEqual(res.total_effective_distance_miles, 1010.0, places=9)
        self.assertAlmostEqual(res.fuel_accounting.fuel_consumed_gallons, 101.0, places=9)
        self.assertAlmostEqual(res.fuel_accounting.en_route_gallons_purchased, 51.0, places=9)
        self.assertAlmostEqual(res.fuel_accounting.en_route_purchase_cost, 158.35, places=9)
        self.assertAlmostEqual(res.fuel_accounting.ending_fuel_gallons, 0.0, places=9)
        _assert_physical_and_accounting_invariants(self, res)

        # Also verify zero-purchase waypoint in `waypoints` is NOT emitted in `fuel_stops` when Rule 2 fires:
        with patch(
            "apps.routing.services.fuel_optimizer.decide_next_step",
            side_effect=[
                # Start -> A (leg 403)
                type("D", (), {
                    "target_node": _station("A", 400.0, 4.00, 3.0, 3.0).to_route_node(),
                    "leg_miles": 403.0,
                    "purchase_gallons": 0.0,
                    "purchase_cost": 0.0,
                    "decision_rule": "rule_4_start_fallback_cheapest",
                    "is_finish_target": False,
                })(),
                # A -> B via Rule 2 zero-purchase waypoint (leg 55)
                type("D", (), {
                    "target_node": _station("B", 450.0, 3.00, 2.0, 2.0).to_route_node(),
                    "leg_miles": 55.0,
                    "purchase_gallons": 0.0,
                    "purchase_cost": 0.0,
                    "decision_rule": "rule_2_cheaper_in_range",
                    "is_finish_target": False,
                })(),
                # B -> Finish buying 11.0 gal
                type("D", (), {
                    "target_node": FinishNode(600.0).to_route_node(),
                    "leg_miles": 152.0,
                    "purchase_gallons": 11.0,
                    "purchase_cost": 33.0,
                    "decision_rule": "rule_3_partial_refuel_to_cheaper",
                    "is_finish_target": True,
                })(),
            ],
        ):
            res_wp = optimize_fuel_plan(
                [
                    _station("A", 400.0, 4.00, access=3.0, egress=3.0),
                    _station("B", 450.0, 3.00, access=2.0, egress=2.0),
                ],
                600.0,
            )
        self.assertEqual([w.node_id for w in res_wp.waypoints], ["start", "A", "B", "finish"])
        self.assertEqual([s.station_id for s in res_wp.fuel_stops], ["B"])
        self.assertAlmostEqual(res_wp.total_effective_distance_miles, 610.0, places=9)
        _assert_physical_and_accounting_invariants(self, res_wp)

    def test_corridor_candidate_bridge_and_service_facade(self) -> None:
        record = StationRecord(
            station_id="OPIS_99",
            name="Bridge Station",
            address="1 Highway",
            city="Dallas",
            state="TX",
            rack_id="10",
            retail_price=3.15,
            latitude=32.7767,
            longitude=-96.7970,
            geocode_source="synthetic_fixture",
        )
        candidate = CorridorCandidate(
            station=record,
            station_id="OPIS_99",
            route_miles=480.0,
            route_distance_meters=480.0 * 1609.344,
            perpendicular_distance_miles=1.2,
            perpendicular_distance_meters=1.2 * 1609.344,
            normalized_position=0.6,
            projected_route_point=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            access_miles=1.2,
            egress_miles=1.2,
            detour_estimate=DetourEstimate(
                detour_estimation_method="symmetric_perpendicular_offset_approximation",
                access_factor=1.0,
                egress_factor=1.0,
                perpendicular_distance_meters=1.2 * 1609.344,
                perpendicular_distance_miles=1.2,
                access_miles=1.2,
                egress_miles=1.2,
            ),
        )
        station = FuelStation.from_corridor_candidate(candidate)
        svc = FuelOptimizerService()
        res = svc.optimize([station], finish=650.0)
        self.assertEqual(len(res.fuel_stops), 1)
        self.assertEqual(res.fuel_stops[0].station_id, "OPIS_99")
        # Start->480+1.2=481.2 (1.88 gal left); S->Finish=(650-480)+1.2=171.2 (17.12 gal needed) -> buy 15.24 gal
        self.assertAlmostEqual(res.fuel_stops[0].gallons_purchased, 15.24, places=9)
        _assert_physical_and_accounting_invariants(self, res)

    def test_accounting_rejects_true_initial_tank_cost_flag(self) -> None:
        with self.assertRaises(FuelOptimizationError):
            FuelAccounting(
                fuel_consumed_gallons=10.0,
                en_route_gallons_purchased=0.0,
                en_route_purchase_cost=0.0,
                ending_fuel_gallons=40.0,
                initial_tank_cost_included=True,
            )

    def test_reconciliation_rejects_mismatch_between_epsilon_and_1e_6(self) -> None:
        # Calculated ending fuel is 50.0 - 20.6 = 29.4.
        # Mismatch of 1e-7 is > EPSILON (1e-9) and < 1e-6 -> MUST be rejected.
        with self.assertRaises(FuelOptimizationError):
            build_fuel_accounting(
                starting_fuel_gallons=50.0,
                tank_capacity_gallons=50.0,
                mpg=10.0,
                total_effective_distance_miles=206.0,
                fuel_stops=[],
                expected_ending_fuel_gallons=29.4 + 1e-7,
            )

        # Residual within EPSILON (5e-10 <= 1e-9) succeeds cleanly.
        acc = build_fuel_accounting(
            starting_fuel_gallons=50.0,
            tank_capacity_gallons=50.0,
            mpg=10.0,
            total_effective_distance_miles=206.0,
            fuel_stops=[],
            expected_ending_fuel_gallons=29.4 + 5e-10,
        )
        self.assertAlmostEqual(acc.ending_fuel_gallons, 29.4, places=9)

    def test_equal_start_station_and_finish_route_positions_rejected(self) -> None:
        # 1. Station at starting node's route position (0.0 mi)
        with self.assertRaises(InvalidRouteTransition):
            optimize_fuel_plan([_station("AT_START", 0.0, 3.20)], 200.0)

        # 2. Two different stations sharing the same route position (100.0 mi)
        with self.assertRaises(InvalidRouteTransition):
            optimize_fuel_plan(
                [_station("S_A", 100.0, 3.20), _station("S_B", 100.0, 3.10)],
                200.0,
            )

        # 3. Station at finish node's route position (200.0 mi)
        with self.assertRaises(InvalidRouteTransition):
            optimize_fuel_plan([_station("AT_FINISH", 200.0, 3.00)], 200.0)

    def test_optional_coordinates_validated_on_station_and_fuel_stop(self) -> None:
        # Half-supplied coordinate pairs rejected
        with self.assertRaises(InvalidFuelStation):
            FuelStation("S1", 100.0, 3.50, latitude=30.0, longitude=None)
        with self.assertRaises(InvalidFuelStation):
            FuelStation("S1", 100.0, 3.50, latitude=None, longitude=-97.0)
        with self.assertRaises(InvalidFuelPurchase):
            FuelStop("S1", "S1", "Austin", "TX", 100.0, 0.0, 0.0, 3.50, 5.0, 17.5, 5.0, 10.0, latitude=30.0)

        # Non-finite or out-of-range coordinates rejected
        for bad_lat, bad_lon in [
            (float("nan"), -97.0),
            (30.0, float("inf")),
            (90.1, -97.0),
            (-90.1, -97.0),
            (30.0, 180.1),
            (30.0, -180.1),
        ]:
            with self.assertRaises(InvalidFuelStation):
                FuelStation("S1", 100.0, 3.50, latitude=bad_lat, longitude=bad_lon)
            with self.assertRaises(InvalidFuelPurchase):
                FuelStop(
                    "S1", "S1", "Austin", "TX", 100.0, 0.0, 0.0, 3.50, 5.0, 17.5, 5.0, 10.0,
                    latitude=bad_lat, longitude=bad_lon,
                )

        # Valid pair accepted on both
        st = FuelStation("S1", 100.0, 3.50, latitude=30.2672, longitude=-97.7431)
        fs = FuelStop(
            "S1", "S1", "Austin", "TX", 100.0, 0.0, 0.0, 3.50, 5.0, 17.5, 5.0, 10.0,
            latitude=30.2672, longitude=-97.7431,
        )
        self.assertEqual((st.latitude, st.longitude), (30.2672, -97.7431))
        self.assertEqual((fs.latitude, fs.longitude), (30.2672, -97.7431))

    def test_planning_waypoint_validation(self) -> None:
        # Invalid distance / cumulative distance
        with self.assertRaises(InvalidRouteTransition):
            PlanningWaypoint("A", "station", -1.0, 0.0, 0.0, 10.0, 10.0, 10.0, 0.0, 10.0, 3.5, 0.0, "rule")
        with self.assertRaises(InvalidRouteTransition):
            PlanningWaypoint("A", "station", 10.0, 0.0, 0.0, float("nan"), 10.0, 10.0, 0.0, 10.0, 3.5, 0.0, "rule")

        # Invalid fuel / negative or departure < arrival
        with self.assertRaises(InvalidFuelPurchase):
            PlanningWaypoint("A", "station", 10.0, 0.0, 0.0, 10.0, 10.0, -1.0, 0.0, 0.0, 3.5, 0.0, "rule")
        with self.assertRaises(InvalidFuelPurchase):
            PlanningWaypoint("A", "station", 10.0, 0.0, 0.0, 10.0, 10.0, 15.0, 0.0, 10.0, 3.5, 0.0, "rule")
        with self.assertRaises(InvalidFuelPurchase):
            PlanningWaypoint("A", "station", 10.0, 0.0, 0.0, 10.0, 10.0, 10.0, 0.0, 10.0, 3.5, -1.0, "rule")

        # Station missing price, or non-station with price/purchase
        with self.assertRaises(InvalidFuelStation):
            PlanningWaypoint("A", "station", 10.0, 0.0, 0.0, 10.0, 10.0, 10.0, 0.0, 10.0, None, 0.0, "rule")
        with self.assertRaises(InvalidRouteTransition):
            PlanningWaypoint("start", "start", 0.0, 0.0, 0.0, 0.0, 0.0, 50.0, 0.0, 50.0, 3.0, 0.0, "start")
        with self.assertRaises(InvalidFuelPurchase):
            PlanningWaypoint("finish", "finish", 100.0, 0.0, 0.0, 100.0, 100.0, 40.0, 1.0, 41.0, None, 0.0, "finish")


if __name__ == "__main__":
    unittest.main()
