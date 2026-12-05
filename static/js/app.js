/**
 * Main dashboard controller wiring form inputs, API client, Leaflet map, and results UI.
 * Uses safe DOM methods (textContent / createElement) for all rendered API content.
 */

import { postOptimizeRoute, validateAndBuildRequestPayload } from "./api.js";
import { RouteMapController } from "./map.js";

function formatNumber(value, digits = 2, suffix = "") {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) {
    return "--";
  }
  return `${Number(value).toFixed(digits)}${suffix}`;
}

function formatCurrency(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) {
    return "--";
  }
  return `$${Number(value).toFixed(2)}`;
}

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(Number(seconds))) {
    return "--";
  }
  const totalSec = Math.max(0, Math.round(Number(seconds)));
  const hours = Math.floor(totalSec / 3600);
  const mins = Math.round((totalSec % 3600) / 60);
  if (hours > 0) {
    return `${hours}h ${mins}m (${totalSec}s)`;
  }
  return `${mins}m (${totalSec}s)`;
}

function setText(el, text) {
  if (el) {
    el.textContent = text;
  }
}

function clearElement(el) {
  while (el.firstChild) {
    el.removeChild(el.firstChild);
  }
}

export function renderFuelStops(container, badgeEl, fuelStops, emptyDataset) {
  clearElement(container);
  const stops = Array.isArray(fuelStops) ? fuelStops : [];
  setText(badgeEl, String(stops.length));

  if (stops.length === 0) {
    const p = document.createElement("p");
    p.className = "empty-note";
    p.textContent = emptyDataset
      ? "No verified fuel stations are currently available in the production dataset; this route was feasible without refuelling."
      : "No en-route fuel purchases were required (destination reachable on starting fuel).";
    container.appendChild(p);
    return;
  }

  for (const stop of stops) {
    const card = document.createElement("article");
    card.className = "stop-card";

    const title = document.createElement("div");
    title.className = "stop-card-title";
    title.textContent = stop.name || stop.station_id || "Fuel Stop";
    card.appendChild(title);

    const locParts = [stop.address, stop.city, stop.state].filter(Boolean);
    if (locParts.length > 0) {
      const meta = document.createElement("div");
      meta.className = "stop-card-meta";
      meta.textContent = locParts.join(", ");
      card.appendChild(meta);
    }

    const metrics = document.createElement("div");
    metrics.className = "stop-card-metrics";

    const price = document.createElement("span");
    price.textContent = `Price: ${
      Number.isFinite(Number(stop.retail_price_per_gallon))
        ? `$${Number(stop.retail_price_per_gallon).toFixed(4)}/gal`
        : "--"
    }`;

    const purchased = document.createElement("span");
    purchased.textContent = `Buy: ${formatNumber(stop.purchase_gallons, 2, " gal")}`;

    const cost = document.createElement("span");
    cost.textContent = `Cost: ${formatCurrency(stop.purchase_cost)}`;

    metrics.appendChild(price);
    metrics.appendChild(purchased);
    metrics.appendChild(cost);
    card.appendChild(metrics);
    container.appendChild(card);
  }
}

export function renderWaypoints(listEl, badgeEl, waypoints) {
  clearElement(listEl);
  const items = Array.isArray(waypoints) ? waypoints : [];
  setText(badgeEl, String(items.length));

  if (items.length === 0) {
    const li = document.createElement("li");
    li.className = "waypoint-item";
    li.textContent = "No waypoints returned.";
    listEl.appendChild(li);
    return;
  }

  for (const wp of items) {
    const li = document.createElement("li");
    li.className = "waypoint-item";

    const title = document.createElement("strong");
    const roleLabel =
      wp.node_type === "start"
        ? "Start"
        : wp.node_type === "finish"
        ? "Destination"
        : wp.is_fuel_stop
        ? `${wp.name || wp.station_id || "Station"} (Fuel Stop)`
        : `${wp.name || wp.station_id || "Station"} (Zero-Purchase Waypoint)`;
    title.textContent = roleLabel;
    li.appendChild(title);

    const meta = document.createElement("div");
    meta.className = "waypoint-meta";
    meta.textContent = `Mile ${formatNumber(wp.route_miles, 1)} · Arrival ${formatNumber(
      wp.fuel_before_purchase_gallons,
      2,
      " gal"
    )} · Purchased ${formatNumber(wp.purchase_gallons, 2, " gal")}`;
    li.appendChild(meta);

    listEl.appendChild(li);
  }
}

function initDashboard() {
  const form = document.getElementById("optimize-form");
  if (!form) {
    return;
  }

  const apiUrl = document.body.dataset.apiUrl || "/api/v1/optimize/";
  const optimizeBtn = document.getElementById("optimize-btn");
  const optimizeBtnLabel = document.getElementById("optimize-btn-label");
  const optimizeSpinner = document.getElementById("optimize-spinner");
  const statusBadge = document.getElementById("status-badge");
  const validationBanner = document.getElementById("validation-banner");
  const errorPanel = document.getElementById("error-panel");
  const errorTitle = document.getElementById("error-title");
  const errorCode = document.getElementById("error-code");
  const errorMessage = document.getElementById("error-message");
  const resultsSection = document.getElementById("results-section");
  const warningsPanel = document.getElementById("warnings-panel");
  const warningsList = document.getElementById("warnings-list");
  const mapLoadingOverlay = document.getElementById("map-loading-overlay");
  const mapTileNotice = document.getElementById("map-tile-notice");

  const showTileNotice = (message) => {
    if (!mapTileNotice) {
      return;
    }
    mapTileNotice.textContent = message;
    mapTileNotice.classList.remove("hidden");
  };

  const clearTileNotice = () => {
    if (!mapTileNotice) {
      return;
    }
    mapTileNotice.textContent = "";
    mapTileNotice.classList.add("hidden");
  };

  const mapController =
    typeof window.L !== "undefined"
      ? new RouteMapController(document.getElementById("map-container"), window.L, {
          tileUrl: document.body.dataset.tileUrl,
          tileAttribution: document.body.dataset.tileAttribution,
          maxZoom: document.body.dataset.tileMaxZoom,
          onTileError: showTileNotice,
          onTileLoad: clearTileNotice,
        })
      : null;

  let isSubmitting = false;

  const setStatusBadge = (text, variant) => {
    statusBadge.textContent = text;
    statusBadge.className = `status-badge status-${variant}`;
  };

  const setLoading = (loading) => {
    isSubmitting = loading;
    optimizeBtn.disabled = loading;
    optimizeSpinner.classList.toggle("hidden", !loading);
    mapLoadingOverlay.classList.toggle("hidden", !loading);
    optimizeBtnLabel.textContent = loading ? "Optimizing…" : "Optimize Route";
    if (loading) {
      setStatusBadge("Optimizing", "loading");
    }
  };

  document.getElementById("preset-short-btn")?.addEventListener("click", () => {
    document.getElementById("start-lat").value = "30.2672";
    document.getElementById("start-lng").value = "-97.7431";
    document.getElementById("finish-lat").value = "32.7767";
    document.getElementById("finish-lng").value = "-96.7970";
  });

  document.getElementById("preset-long-btn")?.addEventListener("click", () => {
    document.getElementById("start-lat").value = "30.2672";
    document.getElementById("start-lng").value = "-97.7431";
    document.getElementById("finish-lat").value = "41.8781";
    document.getElementById("finish-lng").value = "-87.6298";
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (isSubmitting) {
      return;
    }

    validationBanner.classList.add("hidden");
    errorPanel.classList.add("hidden");

    let payload;
    try {
      payload = validateAndBuildRequestPayload({
        startLat: document.getElementById("start-lat").value,
        startLng: document.getElementById("start-lng").value,
        finishLat: document.getElementById("finish-lat").value,
        finishLng: document.getElementById("finish-lng").value,
        mpg: document.getElementById("vehicle-mpg").value,
        tankCapacity: document.getElementById("tank-capacity").value,
        startingFuel: document.getElementById("starting-fuel").value,
        corridorMiles: document.getElementById("corridor-miles").value,
      });
    } catch (validationErr) {
      validationBanner.textContent = validationErr.message;
      validationBanner.classList.remove("hidden");
      setStatusBadge("Invalid Input", "error");
      return;
    }

    setLoading(true);
    try {
      const data = await postOptimizeRoute(apiUrl, payload);

      const route = data.route || {};
      const fa = data.fuel_accounting || {};
      const dq = data.data_quality || {};
      const perf = data.performance || {};

      setText(document.getElementById("route-distance"), formatNumber(route.distance_miles, 2, " mi"));
      setText(document.getElementById("route-duration"), formatDuration(route.duration_seconds));

      setText(document.getElementById("acc-purchase-cost"), formatCurrency(fa.en_route_purchase_cost));
      setText(document.getElementById("acc-gallons-purchased"), formatNumber(fa.en_route_gallons_purchased, 2, " gal"));
      setText(document.getElementById("acc-ending-fuel"), formatNumber(fa.ending_fuel_gallons, 2, " gal"));
      setText(document.getElementById("acc-starting-fuel"), formatNumber(fa.starting_fuel_gallons, 2, " gal"));
      setText(document.getElementById("acc-fuel-consumed"), formatNumber(fa.fuel_consumed_gallons, 2, " gal"));
      setText(
        document.getElementById("acc-initial-included"),
        fa.initial_tank_cost_included === false ? "false (excluded)" : String(fa.initial_tank_cost_included ?? "--")
      );

      const emptyDataset = Number(dq.verified_station_count) === 0;
      renderFuelStops(
        document.getElementById("fuel-stops-container"),
        document.getElementById("stops-count-badge"),
        data.fuel_stops,
        emptyDataset
      );
      renderWaypoints(
        document.getElementById("waypoints-list"),
        document.getElementById("waypoints-count-badge"),
        data.waypoints
      );

      setText(
        document.getElementById("dq-verified-count"),
        dq.verified_station_count !== undefined ? String(dq.verified_station_count) : "--"
      );
      setText(
        document.getElementById("dq-candidate-count"),
        dq.candidate_station_count !== undefined ? String(dq.candidate_station_count) : "--"
      );
      setText(document.getElementById("dq-dataset-version"), dq.station_dataset_version || "--");
      setText(
        document.getElementById("perf-cache-hit"),
        perf.cache_hit === true ? "true (cached)" : perf.cache_hit === false ? "false" : "--"
      );
      setText(
        document.getElementById("perf-routing-calls"),
        perf.routing_api_calls !== undefined ? String(perf.routing_api_calls) : "--"
      );
      setText(document.getElementById("perf-time-ms"), formatNumber(perf.processing_time_ms, 2, " ms"));

      const warnings = Array.isArray(dq.warnings) ? dq.warnings : [];
      clearElement(warningsList);
      if (warnings.length > 0 || emptyDataset) {
        if (emptyDataset && !warnings.some((w) => w.includes("No verified fuel stations"))) {
          const li = document.createElement("li");
          li.textContent = "No verified fuel stations are currently available in the production dataset.";
          warningsList.appendChild(li);
        }
        for (const warning of warnings) {
          const li = document.createElement("li");
          li.textContent = String(warning);
          warningsList.appendChild(li);
        }
        warningsPanel.classList.remove("hidden");
        setStatusBadge("Complete (Notices)", "warning");
      } else {
        warningsPanel.classList.add("hidden");
        setStatusBadge("Optimized", "success");
      }

      resultsSection.classList.remove("hidden");
      if (mapController) {
        mapController.renderOptimizationResult(data);
      }
    } catch (err) {
      errorTitle.textContent =
        err.status === 422 ? "Route / Fuel Plan Infeasible" : "Optimization Failed";
      errorCode.textContent = err.code || "ERROR";
      errorMessage.textContent = err.message || "Unable to optimize route.";
      errorPanel.classList.remove("hidden");
      setStatusBadge("Error", "error");
    } finally {
      setLoading(false);
    }
  });
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initDashboard);
  } else {
    initDashboard();
  }
}
