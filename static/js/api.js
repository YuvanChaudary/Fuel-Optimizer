/**
 * Client-side input validation and backend API communication for POST /api/v1/optimize/.
 * Never holds or exposes upstream routing credentials.
 */

export function validateAndBuildRequestPayload(raw) {
  const parseFinite = (val, label) => {
    if (val === "" || val === null || val === undefined) {
      throw new Error(`${label} is required.`);
    }
    const num = Number(val);
    if (!Number.isFinite(num)) {
      throw new Error(`${label} must be a finite number.`);
    }
    return num;
  };

  const startLat = parseFinite(raw.startLat, "Start latitude");
  const startLng = parseFinite(raw.startLng, "Start longitude");
  const finishLat = parseFinite(raw.finishLat, "Destination latitude");
  const finishLng = parseFinite(raw.finishLng, "Destination longitude");

  if (startLat < -90 || startLat > 90) {
    throw new Error("Start latitude must be between -90 and 90.");
  }
  if (startLng < -180 || startLng > 180) {
    throw new Error("Start longitude must be between -180 and 180.");
  }
  if (finishLat < -90 || finishLat > 90) {
    throw new Error("Destination latitude must be between -90 and 90.");
  }
  if (finishLng < -180 || finishLng > 180) {
    throw new Error("Destination longitude must be between -180 and 180.");
  }
  if (
    Math.abs(startLat - finishLat) <= 1e-9 &&
    Math.abs(startLng - finishLng) <= 1e-9
  ) {
    throw new Error("Start and destination coordinates must be distinct.");
  }

  const mpg = parseFinite(raw.mpg, "Vehicle MPG");
  const tankCapacity = parseFinite(raw.tankCapacity, "Tank capacity");
  const startingFuel = parseFinite(raw.startingFuel, "Starting fuel");
  const corridorMiles = parseFinite(raw.corridorMiles, "Corridor width");

  if (mpg <= 0) {
    throw new Error("Vehicle MPG must be greater than zero.");
  }
  if (tankCapacity <= 0) {
    throw new Error("Tank capacity must be greater than zero.");
  }
  if (startingFuel < 0) {
    throw new Error("Starting fuel cannot be negative.");
  }
  if (startingFuel > tankCapacity) {
    throw new Error("Starting fuel cannot exceed tank capacity.");
  }
  if (corridorMiles <= 0) {
    throw new Error("Corridor width must be greater than zero.");
  }

  return {
    start: { lat: startLat, lng: startLng },
    finish: { lat: finishLat, lng: finishLng },
    vehicle: {
      mpg,
      tank_capacity_gallons: tankCapacity,
      starting_fuel_gallons: startingFuel,
    },
    options: {
      corridor_miles: corridorMiles,
    },
  };
}

export class ApiRequestError extends Error {
  constructor(message, { status = 0, code = "NETWORK_ERROR" } = {}) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
    this.code = code;
  }
}

export function normalizeHttpError(status, parsedBody) {
  const errObj =
    parsedBody && typeof parsedBody === "object" ? parsedBody.error : null;
  const code =
    errObj && typeof errObj.code === "string"
      ? errObj.code
      : `HTTP_${status || 500}`;
  const backendMsg =
    errObj && typeof errObj.message === "string" ? errObj.message : "";

  const fallbackMessages = {
    400: "Invalid route or vehicle parameters.",
    422: "No feasible fuel plan or unsupported geographic region.",
    429: "Rate limit exceeded. Please wait before trying again.",
    500: "Server configuration or internal error prevented optimization.",
    502: "Upstream routing provider returned an error.",
    504: "Upstream routing provider timed out. Please retry.",
  };

  return new ApiRequestError(
    backendMsg || fallbackMessages[status] || "Unable to complete route optimization.",
    { status, code }
  );
}

export async function postOptimizeRoute(apiUrl, payload, fetchImpl = window.fetch.bind(window)) {
  let response;
  try {
    response = await fetchImpl(apiUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(payload),
    });
  } catch (_networkErr) {
    throw new ApiRequestError(
      "Network error while contacting the optimization server.",
      { status: 0, code: "NETWORK_ERROR" }
    );
  }

  let data = null;
  try {
    data = await response.json();
  } catch (_jsonErr) {
    if (!response.ok) {
      throw normalizeHttpError(response.status, null);
    }
    throw new ApiRequestError("Server returned a malformed JSON response.", {
      status: response.status,
      code: "MALFORMED_JSON",
    });
  }

  if (!response.ok) {
    throw normalizeHttpError(response.status, data);
  }

  if (!data || typeof data !== "object") {
    throw new ApiRequestError("Unexpected empty response payload from server.", {
      status: response.status,
      code: "MALFORMED_JSON",
    });
  }

  return data;
}
