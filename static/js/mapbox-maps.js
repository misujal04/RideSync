const accessToken = document
  .querySelector('meta[name="mapbox-public-token"]')
  ?.getAttribute("content")
  ?.trim();
const locationInputs = Array.from(
  document.querySelectorAll("[data-mapbox-location-role]"),
);
const mapElements = Array.from(
  document.querySelectorAll("#ride-map, #explore-map"),
);
const mapStates = new Map();
const selectedCoordinates = new WeakMap();
const emptyRoute = { type: "FeatureCollection", features: [] };

function setMapStatus(message) {
  document
    .querySelectorAll("#ride-route-status, #explore-route-status")
    .forEach((element) => {
      element.textContent = message;
    });
}

function createSessionToken() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0"));
  return `${hex.slice(0, 4).join("")}-${hex.slice(4, 6).join("")}-${hex.slice(6, 8).join("")}-${hex.slice(8, 10).join("")}-${hex.slice(10).join("")}`;
}

function createSearchUrl(endpoint, params) {
  const url = new URL(`https://api.mapbox.com/search/searchbox/v1/${endpoint}`);
  Object.entries(params).forEach(([name, value]) => {
    url.searchParams.set(name, value);
  });
  url.searchParams.set("access_token", accessToken);
  return url;
}

async function fetchJson(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) {
    throw new Error(`Mapbox request failed with HTTP ${response.status}.`);
  }
  const payload = await response.json();
  if (payload.message || payload.code === "NotAuthorized") {
    throw new Error(payload.message || "Mapbox rejected the public token.");
  }
  return payload;
}

function hideSuggestions(input, state) {
  state.list.hidden = true;
  input.setAttribute("aria-expanded", "false");
  state.activeIndex = -1;
}

function showMessage(input, state, message) {
  state.list.replaceChildren();
  const item = document.createElement("li");
  item.className = "mapbox-suggestion-message";
  item.setAttribute("role", "status");
  item.textContent = message;
  state.list.append(item);
  state.list.hidden = false;
  input.setAttribute("aria-expanded", "true");
}

function setActiveSuggestion(input, state, index) {
  const options = Array.from(state.list.querySelectorAll('[role="option"]'));
  if (!options.length) return;
  state.activeIndex = (index + options.length) % options.length;
  options.forEach((option, optionIndex) => {
    option.setAttribute(
      "aria-selected",
      optionIndex === state.activeIndex ? "true" : "false",
    );
  });
  options[state.activeIndex].focus();
}

function renderSuggestions(input, state, suggestions) {
  state.list.replaceChildren();
  suggestions.forEach((suggestion) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    const name = document.createElement("span");
    const address = document.createElement("span");

    item.setAttribute("role", "presentation");
    button.type = "button";
    button.className = "mapbox-suggestion-option";
    button.setAttribute("role", "option");
    button.setAttribute("aria-selected", "false");
    name.className = "mapbox-suggestion-name";
    name.textContent = suggestion.name_preferred || suggestion.name;
    address.className = "mapbox-suggestion-address";
    address.textContent =
      suggestion.full_address || suggestion.place_formatted || "";
    button.append(name, address);
    button.addEventListener("mousedown", (event) => event.preventDefault());
    button.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setActiveSuggestion(input, state, state.activeIndex + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        setActiveSuggestion(input, state, state.activeIndex - 1);
      } else if (event.key === "Escape") {
        event.preventDefault();
        hideSuggestions(input, state);
        input.focus();
      }
    });
    button.addEventListener("click", () =>
      selectSuggestion(input, state, suggestion),
    );
    item.append(button);
    state.list.append(item);
  });

  const attribution = document.createElement("li");
  attribution.className = "mapbox-search-attribution";
  attribution.textContent = "Search powered by Mapbox";
  state.list.append(attribution);
  state.activeIndex = -1;
  state.list.hidden = suggestions.length === 0;
  input.setAttribute("aria-expanded", suggestions.length ? "true" : "false");
}

async function selectSuggestion(input, state, suggestion) {
  state.controller?.abort();
  const requestId = ++state.requestId;
  const sessionToken = state.sessionToken;
  if (!sessionToken) return;
  state.controller = new AbortController();
  showMessage(input, state, "Loading location…");

  try {
    const url = createSearchUrl(
      `retrieve/${encodeURIComponent(suggestion.mapbox_id)}`,
      {
        session_token: sessionToken,
        language: "en",
      },
    );
    const payload = await fetchJson(url, state.controller.signal);
    if (requestId !== state.requestId) return;
    const feature = payload.features?.[0];
    const coordinates = feature?.geometry?.coordinates;
    if (
      !Array.isArray(coordinates) ||
      coordinates.length < 2 ||
      !coordinates.slice(0, 2).every(Number.isFinite)
    ) {
      throw new Error("Mapbox did not return usable coordinates for this place.");
    }

    selectedCoordinates.set(input, coordinates.slice(0, 2));
    state.sessionToken = null;
    hideSuggestions(input, state);
    input.dispatchEvent(new Event("ridesync:location-selected", { bubbles: true }));
  } catch (error) {
    if (error.name === "AbortError" || requestId !== state.requestId) return;
    console.error("Mapbox location lookup failed.", error);
    showMessage(
      input,
      state,
      "Location lookup failed. Check the Mapbox token and Search Box access.",
    );
  }
}

async function loadSuggestions(input, state, query, requestId) {
  state.controller?.abort();
  state.controller = new AbortController();
  try {
    const url = createSearchUrl("suggest", {
      q: query.slice(0, 256),
      language: "en",
      limit: "5",
      country: "IN",
      proximity: "73.8567,18.5204",
      session_token: state.sessionToken,
    });
    const payload = await fetchJson(url, state.controller.signal);
    if (requestId !== state.requestId) return;
    renderSuggestions(input, state, payload.suggestions || []);
    if (!payload.suggestions?.length) {
      showMessage(input, state, "No matching places found.");
    }
  } catch (error) {
    if (error.name === "AbortError" || requestId !== state.requestId) return;
    console.error("Mapbox place suggestions failed.", error);
    showMessage(
      input,
      state,
      "Place search failed. Check the Mapbox token and Search Box access.",
    );
  }
}

function initializeLocationInput(input) {
  const list = document.createElement("ul");
  list.id = `${input.id}-mapbox-suggestions`;
  list.className = "mapbox-suggestions";
  list.setAttribute("role", "listbox");
  list.hidden = true;
  input.parentElement.classList.add("mapbox-autocomplete-container");
  input.parentElement.append(list);
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", list.id);
  input.setAttribute("aria-expanded", "false");

  const state = { list, requestId: 0, activeIndex: -1, sessionToken: null };

  input.addEventListener("input", () => {
    selectedCoordinates.delete(input);
    state.controller?.abort();
    window.clearTimeout(state.timer);
    const query = input.value.trim();
    const requestId = ++state.requestId;
    if (query.length < 3) {
      state.sessionToken = null;
      hideSuggestions(input, state);
      input.dispatchEvent(new Event("ridesync:location-changed", { bubbles: true }));
      return;
    }
    state.sessionToken ||= createSessionToken();
    state.timer = window.setTimeout(
      () => loadSuggestions(input, state, query, requestId),
      250,
    );
    input.dispatchEvent(new Event("ridesync:location-changed", { bubbles: true }));
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" && !state.list.hidden) {
      event.preventDefault();
      setActiveSuggestion(input, state, 0);
    } else if (event.key === "Escape") {
      hideSuggestions(input, state);
    } else if (event.key === "Enter" && !state.list.hidden) {
      const active = state.list.querySelector('[aria-selected="true"]');
      if (active) {
        event.preventDefault();
        active.click();
      }
    }
  });
  input.addEventListener("blur", () => {
    window.setTimeout(() => hideSuggestions(input, state), 120);
  });
}

function clearRoute(state) {
  state.map.getSource("ridesync-route")?.setData(emptyRoute);
}

function formatRouteSummary(route) {
  const distance =
    Number.isFinite(route.distance)
      ? `${(route.distance / 1000).toFixed(1)} km`
      : "distance unavailable";
  const duration =
    Number.isFinite(route.duration)
      ? `${Math.max(1, Math.round(route.duration / 60))} min`
      : "ETA unavailable";
  return `Driving-profile estimate · ${distance} · ${duration}`;
}

async function previewRoute(form) {
  const state = mapStates.get(form.dataset.routePreviewMap);
  const originInput = form.querySelector('[data-mapbox-location-role="origin"]');
  const destinationInput = form.querySelector(
    '[data-mapbox-location-role="destination"]',
  );
  if (!state || !originInput || !destinationInput) return;

  const origin = selectedCoordinates.get(originInput);
  const destination = selectedCoordinates.get(destinationInput);
  if (!origin || !destination) {
    state.requestId += 1;
    state.lastRouteKey = "";
    state.controller?.abort();
    clearRoute(state);
    state.status.textContent =
      "Choose pickup and destination from the suggestions to preview a route.";
    return;
  }

  const routeKey = `${origin.join(",")};${destination.join(",")}`;
  if (state.lastRouteKey === routeKey) return;
  const requestId = ++state.requestId;
  state.lastRouteKey = routeKey;
  state.controller?.abort();
  state.controller = new AbortController();
  clearRoute(state);
  state.status.textContent = "Calculating driving-profile route…";

  try {
    const coordinates = `${origin.join(",")};${destination.join(",")}`;
    const url = new URL(
      `https://api.mapbox.com/directions/v5/mapbox/driving/${coordinates}`,
    );
    url.searchParams.set("alternatives", "false");
    url.searchParams.set("geometries", "geojson");
    url.searchParams.set("overview", "full");
    url.searchParams.set("access_token", accessToken);
    const payload = await fetchJson(url, state.controller.signal);
    if (requestId !== state.requestId) return;
    const route = payload.routes?.[0];
    if (!route?.geometry?.coordinates?.length) {
      state.lastRouteKey = "";
      state.status.textContent = "Mapbox could not find a road route for those places.";
      return;
    }

    const mapReady = await state.ready;
    if (requestId !== state.requestId) return;
    if (!mapReady) {
      state.status.textContent =
        "Mapbox could not load the map. Check the public token and style access.";
      return;
    }
    state.map.getSource("ridesync-route").setData({
      type: "Feature",
      properties: {},
      geometry: route.geometry,
    });
    const bounds = route.geometry.coordinates.reduce(
      (result, coordinate) => result.extend(coordinate),
      new window.mapboxgl.LngLatBounds(
        route.geometry.coordinates[0],
        route.geometry.coordinates[0],
      ),
    );
    state.map.fitBounds(bounds, { padding: 48, maxZoom: 14 });
    state.status.textContent = formatRouteSummary(route);
  } catch (error) {
    if (error.name === "AbortError" || requestId !== state.requestId) return;
    state.lastRouteKey = "";
    console.error("Mapbox route preview failed.", error);
    state.status.textContent =
      "Route preview failed. Check the Mapbox token and Directions access.";
  }
}

function scheduleRoutePreview(form) {
  window.clearTimeout(form.mapboxRouteTimer);
  form.mapboxRouteTimer = window.setTimeout(() => previewRoute(form), 180);
}

function initializeMapboxMap(element) {
  element.classList.remove("hidden");
  const map = new window.mapboxgl.Map({
    container: element,
    style: "mapbox://styles/mapbox/streets-v12",
    center: [73.8567, 18.5204],
    zoom: 11,
  });
  map.addControl(
    new window.mapboxgl.NavigationControl({ showCompass: false }),
    "bottom-right",
  );

  let resolveReady;
  const state = {
    map,
    status: document.getElementById(
      element.id === "ride-map" ? "ride-route-status" : "explore-route-status",
    ),
    requestId: 0,
    lastRouteKey: "",
    loaded: false,
    ready: new Promise((resolve) => {
      resolveReady = resolve;
    }),
  };
  map.once("load", () => {
    map.addSource("ridesync-route", {
      type: "geojson",
      data: emptyRoute,
    });
    map.addLayer({
      id: "ridesync-route-line",
      type: "line",
      source: "ridesync-route",
      layout: { "line-join": "round", "line-cap": "round" },
      paint: { "line-color": "#1A73E8", "line-width": 5 },
    });
    state.loaded = true;
    resolveReady(true);
  });
  map.on("error", (event) => {
    console.error("Mapbox map error.", event.error || event);
    if (!state.loaded) {
      resolveReady(false);
      if (element.id === "ride-map") {
        element.classList.add("hidden");
        document.getElementById("pune-gmap-svg")?.removeAttribute("hidden");
        document.getElementById("legacy-map-controls")?.classList.remove("hidden");
      }
    }
    if (state.status) {
      state.status.textContent =
        "Mapbox could not load the map. Check the public token and style access.";
    }
  });
  mapStates.set(element.id, state);

  if (element.id === "ride-map") {
    document.getElementById("pune-gmap-svg")?.setAttribute("hidden", "");
    document.getElementById("legacy-map-controls")?.classList.add("hidden");
  }
}

function initializeMapboxScript() {
  if (window.mapboxgl?.Map) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://api.mapbox.com/mapbox-gl-js/v3.37.0/mapbox-gl.js";
    script.async = true;
    script.referrerPolicy = "strict-origin-when-cross-origin";
    script.onload = resolve;
    script.onerror = () => reject(new Error("Mapbox GL JS failed to load."));
    document.head.append(script);
  });
}

if (accessToken && (mapElements.length || locationInputs.length)) {
  initializeMapboxScript()
    .then(() => {
      window.mapboxgl.accessToken = accessToken;
      mapElements.forEach(initializeMapboxMap);
      locationInputs.forEach(initializeLocationInput);

      document.querySelectorAll("form[data-route-preview-map]").forEach((form) => {
        form.addEventListener("ridesync:location-selected", () =>
          scheduleRoutePreview(form),
        );
        form.addEventListener("ridesync:location-changed", () =>
          scheduleRoutePreview(form),
        );
        form.addEventListener("ridesync:locations-swapped", () => {
          const [origin, destination] = form.querySelectorAll(
            '[data-mapbox-location-role]',
          );
          const originCoordinates = selectedCoordinates.get(origin);
          const destinationCoordinates = selectedCoordinates.get(destination);
          selectedCoordinates.delete(origin);
          selectedCoordinates.delete(destination);
          if (destinationCoordinates) selectedCoordinates.set(origin, destinationCoordinates);
          if (originCoordinates) selectedCoordinates.set(destination, originCoordinates);
          scheduleRoutePreview(form);
        });
      });
    })
    .catch((error) => {
      console.error("Mapbox initialization failed.", error);
      document.getElementById("pune-gmap-svg")?.removeAttribute("hidden");
      document.getElementById("legacy-map-controls")?.classList.remove("hidden");
      setMapStatus(
        "Mapbox could not initialize. Check the public token and browser restrictions.",
      );
    });
}
