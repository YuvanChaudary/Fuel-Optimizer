/**
 * Leaflet map controller rendering GeoJSON [lng, lat] features, markers, popups, and bounds.
 * Builds popup DOM nodes safely with textContent (no unsafe innerHTML).
 */

function createPopupElement(title, rows) {
  const container = document.createElement("div");
  const heading = document.createElement("strong");
  heading.textContent = title;
  container.appendChild(heading);

  for (const [label, value] of rows) {
    const line = document.createElement("div");
    line.textContent = `${label}: ${value}`;
    container.appendChild(line);
  }
  return container;
}

export const DEFAULT_TILE_URL =
  "https://tiles.stadiamaps.com/tiles/alidade_smooth/{z}/{x}/{y}{r}.png";
export const DEFAULT_TILE_ATTRIBUTION =
  '&copy; <a href="https://stadiamaps.com/" target="_blank" rel="noopener noreferrer">Stadia Maps</a> ' +
  '&copy; <a href="https://openmaptiles.org/" target="_blank" rel="noopener noreferrer">OpenMapTiles</a> ' +
  '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors';

export class RouteMapController {
  constructor(containerElement, leaflet = window.L, options = {}) {
    this._L = leaflet;
    this._map = this._L.map(containerElement, {
      center: [39.5, -98.35],
      zoom: 4,
    });

    const tileUrl =
      options.tileUrl !== undefined ? String(options.tileUrl).trim() : DEFAULT_TILE_URL;
    const attribution =
      options.tileAttribution !== undefined && String(options.tileAttribution).trim()
        ? String(options.tileAttribution).trim()
        : DEFAULT_TILE_ATTRIBUTION;
    const maxZoom = Number.isFinite(Number(options.maxZoom)) ? Number(options.maxZoom) : 20;
    const onTileError = typeof options.onTileError === "function" ? options.onTileError : null;
    const onTileLoad = typeof options.onTileLoad === "function" ? options.onTileLoad : null;

    if (!tileUrl) {
      if (this._map.attributionControl && typeof this._map.attributionControl.addAttribution === "function") {
        this._map.attributionControl.addAttribution(attribution);
      }
      if (onTileError) {
        onTileError("Map tile provider is not configured. Route geometry and markers remain active.");
      }
    } else {
      let tileFailed = false;
      const tileLayer = this._L.tileLayer(tileUrl, {
        maxZoom,
        attribution,
      });

      if (typeof tileLayer.on === "function") {
        tileLayer.on("tileerror", () => {
          if (!tileFailed) {
            tileFailed = true;
            if (onTileError) {
              onTileError(
                "Map basemap tiles are temporarily unavailable. Route geometry and markers remain active."
              );
            }
          }
        });
        tileLayer.on("load", () => {
          if (tileFailed) {
            tileFailed = false;
            if (onTileLoad) {
              onTileLoad();
            }
          }
        });
      }

      tileLayer.addTo(this._map);
    }

    this._overlayGroup = this._L.featureGroup().addTo(this._map);
  }

  clear() {
    this._overlayGroup.clearLayers();
  }

  renderOptimizationResult(data) {
    this.clear();
    const L = this._L;

    // 1. Render primary GeoJSON FeatureCollection (L.geoJSON handles [lng, lat] -> [lat, lng]).
    if (data && data.geojson && Array.isArray(data.geojson.features)) {
      L.geoJSON(data.geojson, {
        style: (feature) => {
          if (feature?.properties?.role === "route") {
            return { color: "#0f766e", weight: 4.5, opacity: 0.9 };
          }
          return {};
        },
        pointToLayer: (feature, latlng) => {
          const role = feature?.properties?.role;
          if (role === "start") {
            return L.circleMarker(latlng, {
              radius: 8,
              color: "#ffffff",
              weight: 2,
              fillColor: "#15803d",
              fillOpacity: 1,
            });
          }
          if (role === "finish") {
            return L.circleMarker(latlng, {
              radius: 8,
              color: "#ffffff",
              weight: 2,
              fillColor: "#1e293b",
              fillOpacity: 1,
            });
          }
          if (role === "fuel_stop") {
            return L.circleMarker(latlng, {
              radius: 7.5,
              color: "#ffffff",
              weight: 2,
              fillColor: "#b45309",
              fillOpacity: 1,
            });
          }
          return L.circleMarker(latlng, {
            radius: 5.5,
            color: "#ffffff",
            weight: 1.5,
            fillColor: "#64748b",
            fillOpacity: 0.9,
          });
        },
        onEachFeature: (feature, layer) => {
          const props = feature?.properties || {};
          if (props.role === "start") {
            layer.bindPopup(createPopupElement("Route Start", []));
          } else if (props.role === "finish") {
            layer.bindPopup(createPopupElement("Destination", []));
          } else if (props.role === "fuel_stop") {
            const rows = [];
            if (props.retail_price_per_gallon !== undefined && props.retail_price_per_gallon !== null) {
              rows.push(["Price", `$${Number(props.retail_price_per_gallon).toFixed(4)}/gal`]);
            }
            if (props.purchase_gallons !== undefined && props.purchase_gallons !== null) {
              rows.push(["Purchased", `${Number(props.purchase_gallons).toFixed(2)} gal`]);
            }
            if (props.purchase_cost !== undefined && props.purchase_cost !== null) {
              rows.push(["Cost", `$${Number(props.purchase_cost).toFixed(2)}`]);
            }
            layer.bindPopup(createPopupElement(props.name || props.station_id || "Fuel Stop", rows));
          }
        },
      }).addTo(this._overlayGroup);
    }

    // 2. Render zero-purchase station waypoints (distinct muted slate markers) if present.
    if (data && Array.isArray(data.waypoints)) {
      for (const wp of data.waypoints) {
        if (
          wp &&
          wp.node_type === "station" &&
          !wp.is_fuel_stop &&
          Number.isFinite(Number(wp.lat)) &&
          Number.isFinite(Number(wp.lng))
        ) {
          const marker = L.circleMarker([Number(wp.lat), Number(wp.lng)], {
            radius: 5.5,
            color: "#ffffff",
            weight: 1.5,
            fillColor: "#64748b",
            fillOpacity: 0.9,
          });
          marker.bindPopup(
            createPopupElement(wp.name || wp.station_id || "Planning Waypoint", [
              ["Role", "Zero-purchase waypoint"],
              ["Route Mile", Number(wp.route_miles ?? 0).toFixed(1)],
            ])
          );
          marker.addTo(this._overlayGroup);
        }
      }
    }

    const bounds = this._overlayGroup.getBounds();
    if (bounds && bounds.isValid()) {
      this._map.fitBounds(bounds, { padding: [36, 36], maxZoom: 12 });
    }
  }
}
