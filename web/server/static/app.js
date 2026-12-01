/* One shared demo device. The server owns location selection, grouping and counts. */
"use strict";
const $ = (id) => document.getElementById(id);
const areaRadiusM = Number($("map-radius").dataset.radiusM);
const colours = { yellow: "#b58b00", red: "#c7433b" };
let snapshot = null;
let snapshotAt = 0;
let connected = false;
let busy = false;
let refreshPromise = null;
let picking = false;
let sharing = false;
let shareGeneration = 0;
let shareTimer = null;
let deviceMarker = null;
let accuracyCircle = null;
let selectionMarker = null;
let centredOnce = false;
let drawing = false;
let route = [];
let routeLine = null;
let routeDots = [];
let ride = null;
const areaLayers = new Map();

const map = window.L ? L.map("map").setView([45.4973, -73.5789], 16) : null;
if (map) {
  const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  tiles.on("tileerror", () => notice("Map tiles could not load. Check your internet connection; coordinate controls still work."));
  map.on("click", (event) => {
    if (drawing) { addRoutePoint(event.latlng); return; }
    if (!picking) return;
    $("lat").value = event.latlng.lat.toFixed(6);
    $("lon").value = event.latlng.lng.toFixed(6);
    if (selectionMarker) selectionMarker.remove();
    selectionMarker = L.circleMarker(event.latlng, { radius: 7, color: "#173f38", dashArray: "3 3" }).addTo(map);
    feedback("Test position selected. Press Apply test location to share it.");
  });
} else {
  notice("Map library could not load. Check your internet connection. You can still enter test coordinates below the device controls.");
  $("select-map").disabled = true;
  $("draw-route").disabled = true;
}

function notice(message) {
  $("map-notice").textContent = message;
  $("map-notice").hidden = false;
}

function feedback(message, error = false) {
  $("feedback").textContent = message;
  $("feedback").classList.toggle("error", error);
}

async function api(path, method = "GET", data) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(path, {
      method, cache: "no-store", signal: controller.signal,
      ...(data === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error?.message || "The server rejected the request.");
    return result;
  } catch (error) {
    if (error.name === "AbortError") throw new Error("Request timed out. Check the shared counts before trying again; writes are not automatically retried.");
    if (error instanceof TypeError) throw new Error("Cannot reach the server. Check the connection before trying again.");
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

function elapsedSeconds() {
  return Math.max(0, (performance.now() - snapshotAt) / 1000);
}

function currentDevice() {
  if (!snapshot) return null;
  const device = snapshot.device;
  const age = device.phone ? device.phone.age_seconds + elapsedSeconds() : null;
  const stale = device.mode === "phone" && age !== null && age >= device.stale_after_seconds;
  return { ...device, age, status: stale ? "stale" : device.status, can_report: device.can_report && !stale };
}

function renderStatus() {
  const device = currentDevice();
  $("connection-dot").className = `dot ${connected ? "online" : "offline"}`;
  $("connection-text").textContent = connected ? "Connected · shared view" : "Server disconnected · showing last data";
  $("collision").disabled = busy || !connected || !device?.can_report;
  $("reset").disabled = busy || !connected || !snapshot?.totals.areas;
  $("use-phone").disabled = busy || !connected;
  $("share-phone").disabled = sharing || busy || !connected;
  $("location-form").querySelector("button").disabled = busy || !connected;
  $("stop-sharing").hidden = !sharing;
  $("centre").disabled = !map || !device?.position;
  renderRiderSpeed();
  $("ride-start").disabled = !ride && (route.length < 2 || !connected);
  $("ride-start").textContent = ride ? "Stop ride" : "Start ride";
  $("ride-clear").disabled = !!ride || route.length === 0;
  $("draw-route").disabled = !map || !!ride;
  if (!device) return;
  const labels = { manual: "Manual test location", fresh: "Phone location active", stale: "Location stale", unavailable: "Waiting for phone location" };
  if (device.mode === "phone" && device.phone?.source === "simulated") {
    labels.fresh = "Simulated travel active";
    labels.stale = "Simulated travel stopped";
  }
  $("location-status").textContent = labels[device.status];
  $("map-mode").textContent = labels[device.status];
  const accuracy = device.phone?.accuracy_m;
  $("location-detail").textContent = device.mode === "manual"
    ? "Simulated position shared by both screens. Phone updates will not move it."
    : device.phone
      ? device.phone.source === "simulated"
        ? `Simulated route position · last update ${Math.floor(device.age)} s ago. Keep the ride running to update it.`
        : `Last fix ${Math.floor(device.age)} s ago · accuracy ±${Math.round(accuracy)} m.${accuracy > areaRadiusM ? ` Accuracy exceeds the ${areaRadiusM} m zone radius.` : ""}${device.status === "stale" ? " New incidents blocked." : ""}`
      : "Use your phone to share location, or choose a manual test position.";
  $("coordinates").textContent = device.position
    ? `${device.position.lat.toFixed(6)} / ${device.position.lon.toFixed(6)}` : "— / —";
}

function renderMap() {
  const device = snapshot.device;
  const areas = snapshot.areas;
  $("total-incidents").textContent = snapshot.totals.incidents;
  $("total-unlocated").textContent = `${snapshot.totals.unlocated ?? 0} without GPS`;
  $("total-areas").textContent = snapshot.totals.areas;
  $("total-red").textContent = snapshot.totals.red;
  $("empty-areas").hidden = areas.length > 0;
  const list = $("area-list");
  const signature = JSON.stringify(areas);
  // Keep focused buttons and open popups stable across unchanged polling results.
  if (list.dataset.signature !== signature) {
    list.dataset.signature = signature;
    list.replaceChildren();
    for (const area of areas) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      const dot = document.createElement("i");
      dot.className = `swatch ${area.status}`;
      dot.setAttribute("aria-hidden", "true");
      const name = document.createElement("span");
      name.textContent = `Area ${area.id} · ${area.status}`;
      const count = document.createElement("span");
      count.className = "area-count";
      count.textContent = `${area.incident_count} incident${area.incident_count === 1 ? "" : "s"}`;
      button.append(dot, name, count);
      button.addEventListener("click", () => {
        if (!map) return;
        map.setView([area.lat, area.lon], 18);
        areaLayers.get(area.id)?.openPopup();
      });
      item.append(button);
      list.append(item);
    }
  }
  if (!map) return;
  for (const [id, layer] of areaLayers) {
    if (!areas.some((area) => area.id === id)) {
      layer.remove();
      areaLayers.delete(id);
    }
  }
  for (const area of areas) {
    let layer = areaLayers.get(area.id);
    const colour = colours[area.status];
    if (!layer) {
      layer = L.circle([area.lat, area.lon], { radius: area.radius_m, weight: 2, fillOpacity: 0.3 }).addTo(map);
      areaLayers.set(area.id, layer);
    }
    layer.setStyle({ color: colour, fillColor: colour });
    const content = `<strong>Area ${area.id} · ${area.status}</strong><br>${area.incident_count} incidents in the last 7 days · fixed ${area.radius_m} m radius`;
    if (layer.getPopup()) layer.setPopupContent(content);
    else layer.bindPopup(content);
  }
  // While riding locally, the animated position is newer than the last server snapshot.
  const point = ride ? ride.point : device.position ? [device.position.lat, device.position.lon] : null;
  if (point) {
    placeDeviceMarker(point);
    if (!centredOnce) {
      map.setView(point, 18);
      centredOnce = true;
    }
    if (!ride && device.mode === "phone" && device.phone && device.phone.source !== "simulated") {
      if (!accuracyCircle) accuracyCircle = L.circle(point, { weight: 1, color: "#476a9a", fillOpacity: 0.06, interactive: false }).addTo(map);
      accuracyCircle.setLatLng(point).setRadius(device.phone.accuracy_m);
      accuracyCircle.bringToBack();
    } else if (accuracyCircle) {
      accuracyCircle.remove();
      accuracyCircle = null;
    }
  } else {
    if (deviceMarker) deviceMarker.remove();
    if (accuracyCircle) accuracyCircle.remove();
    deviceMarker = accuracyCircle = null;
  }
}

function placeDeviceMarker(point) {
  if (!deviceMarker) {
    deviceMarker = L.circleMarker(point, { radius: 7, weight: 3, color: "white", fillColor: "#173f38", fillOpacity: 1 }).addTo(map);
    deviceMarker.bindTooltip("Shared demo device");
  } else deviceMarker.setLatLng(point);
}

/* Ride simulation: animate along a drawn route, pushing timestamped simulated fixes.
   It never reports incidents; it only moves the device so the reporting system can be tested. */
function rideMessage(message, warning = false) {
  $("ride-message").textContent = message;
  $("ride-message").classList.toggle("warning", warning);
}

function setDrawing(value) {
  drawing = value;
  if (value) setPicking(false);
  $("draw-route").setAttribute("aria-pressed", String(value));
  $("draw-route").textContent = value ? "Finish drawing" : route.length ? "Extend route" : "Draw route on map";
  if (map) map.getContainer().style.cursor = value ? "crosshair" : "";
}

function addRoutePoint(latlng) {
  route.push(latlng);
  routeDots.push(L.circleMarker(latlng, { radius: 4, weight: 1, color: "#173f38", fillColor: "#f4f3ef", fillOpacity: 1, interactive: false }).addTo(map));
  if (!routeLine) routeLine = L.polyline(route, { color: "#173f38", weight: 4, opacity: 0.55, dashArray: "8 6", interactive: false }).addTo(map);
  else routeLine.setLatLngs(route);
  const length = routeLengths().at(-1);
  rideMessage(route.length < 2 ? "Tap at least one more point." : `Route: ${route.length} points · ${Math.round(length)} m. Press Finish drawing or Start ride.`);
  renderStatus();
}

function clearRoute() {
  route = [];
  routeDots.forEach((dot) => dot.remove());
  routeDots = [];
  if (routeLine) routeLine.remove();
  routeLine = null;
  setDrawing(false);
  rideMessage("Draw a route by tapping points on the map, then start the ride.");
  renderStatus();
}

function routeLengths() {
  const lengths = [0];
  for (let i = 1; i < route.length; i += 1) lengths.push(lengths[i - 1] + map.distance(route[i - 1], route[i]));
  return lengths;
}

function pointAlong(lengths, distance) {
  let i = 1;
  while (i < lengths.length - 1 && lengths[i] < distance) i += 1;
  const a = route[i - 1];
  const b = route[i];
  const segment = lengths[i] - lengths[i - 1];
  const t = segment > 0 ? Math.min(1, Math.max(0, (distance - lengths[i - 1]) / segment)) : 1;
  return [a.lat + (b.lat - a.lat) * t, a.lng + (b.lng - a.lng) * t];
}

async function startRide() {
  if (ride || route.length < 2) return;
  setDrawing(false);
  setPicking(false);
  const lengths = routeLengths();
  ride = {
    lengths, total: lengths.at(-1), distance: 0, point: [route[0].lat, route[0].lng],
    lastFrame: 0, lastPush: -Infinity, pushing: null, frame: 0,
  };
  placeDeviceMarker(ride.point);
  map.panTo(ride.point);
  rideMessage("Starting simulated travel…");
  renderStatus();
  const current = ride;
  stopSharing();
  try {
    await api("/api/device/mode", "PUT", { mode: "phone" });
    if (ride !== current) return;
    current.lastPush = performance.now();
    await pushRide(current);
    if (ride !== current) return;
    await refresh();
    if (ride !== current) return;
    rideMessage("Riding with simulated location. Stop real phone sharing on other screens.");
    current.frame = requestAnimationFrame(rideFrame);
  } catch (error) {
    if (ride === current) stopRide(`Ride could not start: ${error.message}`);
  }
}

function stopRide(message) {
  if (!ride) return;
  cancelAnimationFrame(ride.frame);
  ride = null;
  if (message) rideMessage(message);
  renderStatus();
}

/* Always-visible readout of the speed the rider firmware last sent. */
function renderRiderSpeed() {
  const rider = snapshot?.rider;
  const label = $("rider-speed");
  if (!rider || rider.speed_kmh === null) {
    label.textContent = "no signal";
    label.title = "No rider speed received yet.";
    label.classList.add("stale");
    return;
  }
  const age = rider.age_seconds + elapsedSeconds();
  const fresh = age < rider.stale_after_seconds;
  label.textContent = fresh ? `${rider.speed_kmh.toFixed(1)} km/h` : "no recent signal";
  label.title = `Last rider speed received ${Math.round(age)} seconds ago.`;
  label.classList.toggle("stale", !fresh);
}

/* Speed in km/h, or null while "From rider device" is selected and the device has no fresh reading. */
function rideSpeedKmh() {
  if ($("ride-speed").value !== "device") return Number($("ride-speed").value);
  const rider = snapshot?.rider;
  if (!rider || rider.speed_kmh === null || rider.age_seconds + elapsedSeconds() >= rider.stale_after_seconds) return null;
  return rider.speed_kmh;
}

function rideFrame(time) {
  if (!ride) return;
  const seconds = ride.lastFrame ? Math.min(0.25, (time - ride.lastFrame) / 1000) : 0;
  ride.lastFrame = time;
  ride.distance = Math.min(ride.total, ride.distance + ((rideSpeedKmh() ?? 0) / 3.6) * seconds);
  ride.point = pointAlong(ride.lengths, ride.distance);
  placeDeviceMarker(ride.point);
  if (!map.getBounds().pad(-0.15).contains(ride.point)) map.panTo(ride.point);
  if (ride.distance >= ride.total) { finishRide(); return; }
  if (!ride.pushing && time - ride.lastPush >= 1000) {
    ride.lastPush = time;
    pushRide(ride);
  }
  ride.frame = requestAnimationFrame(rideFrame);
}

async function finishRide() {
  const [lat, lon] = ride.point;
  const captured_at = new Date().toISOString();
  const pending = ride.pushing;
  stopRide();
  await pending;
  try {
    await api("/api/device/location", "POST", { lat, lon, accuracy_m: 0, captured_at, source: "simulated" });
    rideMessage("Ride complete. Last simulated location expires after 15 seconds; recent impact history remains available.");
  } catch (error) {
    rideMessage(`Ride complete, but the final position was not saved: ${error.message}`, true);
  }
  await refresh();
}

function pushRide(current) {
  current.pushing = (async () => {
    try {
      const [lat, lon] = current.point;
      await api("/api/device/location", "POST", {
        lat, lon, accuracy_m: 0, captured_at: new Date().toISOString(), source: "simulated",
      });
      if (ride !== current) return;
      warnNearby(current);
    } catch (error) {
      if (ride === current) {
        stopRide();
        rideMessage(`Ride stopped: ${error.message}`, true);
      }
    } finally {
      current.pushing = null;
    }
  })();
  return current.pushing;
}

function warnNearby(current) {
  const nearest = (snapshot?.areas || [])
    .map((area) => ({ area, gap: map.distance(current.point, [area.lat, area.lon]) - area.radius_m }))
    .filter((item) => item.gap <= 30)
    .sort((a, b) => a.gap - b.gap)[0];
  const speed = rideSpeedKmh();
  const source = $("ride-speed").value === "device" ? " from device" : "";
  const progress = `${speed === null ? "Paused: waiting for rider device speed" : `${speed.toFixed(1)} km/h${source}`} · ${Math.round(current.distance)} / ${Math.round(current.total)} m`;
  if (!nearest) rideMessage(`Riding · ${progress}`);
  else if (nearest.gap <= 0) rideMessage(`Inside Area ${nearest.area.id} (${nearest.area.status}) · ${nearest.area.incident_count} reports · ${progress}`, true);
  else rideMessage(`Heads up: Area ${nearest.area.id} (${nearest.area.status}) in ${Math.round(nearest.gap)} m · ${progress}`, true);
}

$("draw-route").addEventListener("click", () => {
  setDrawing(!drawing);
  if (drawing) {
    rideMessage(route.length ? "Tap the map to extend the route." : "Tap the map to add route points.");
    $("map").scrollIntoView({ behavior: "smooth", block: "center" });
  }
});
$("ride-start").addEventListener("click", () => (ride ? stopRide("Ride stopped. Start again to ride from the beginning.") : startRide()));
$("ride-clear").addEventListener("click", clearRoute);

async function refresh() {
  if (refreshPromise) return refreshPromise;
  refreshPromise = (async () => {
    try {
      snapshot = await api("/api/state");
      snapshotAt = performance.now();
      connected = true;
      renderMap();
    } catch (error) {
      connected = false;
      feedback(error.message, true);
    } finally {
      renderStatus();
    }
  })();
  try { await refreshPromise; } finally { refreshPromise = null; }
}

async function mutate(path, method, data, message) {
  if (busy) return false;
  busy = true;
  renderStatus();
  try {
    const result = await api(path, method, data);
    // Complete any pre-write poll, then request a new post-write snapshot.
    if (refreshPromise) await refreshPromise;
    await refresh();
    if (connected) feedback(typeof message === "function" ? message(result) : message);
    else feedback("Change accepted, but the updated view could not load. Do not repeat the action yet.", true);
    return true;
  } catch (error) {
    await refresh();
    feedback(error.message, true);
    return false;
  } finally {
    busy = false;
    renderStatus();
  }
}

$("location-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  stopRide("Ride stopped because a test location was applied.");
  const applied = await mutate("/api/device/mode", "PUT", {
    mode: "manual", lat: Number($("lat").value), lon: Number($("lon").value),
  }, "Test location applied to the shared device.");
  if (applied) {
    setPicking(false);
    if (selectionMarker) { selectionMarker.remove(); selectionMarker = null; }
  }
});
function setPicking(value) {
  if (value && drawing) setDrawing(false);
  picking = value;
  $("select-map").setAttribute("aria-pressed", String(value));
  $("select-map").textContent = value ? "Cancel map selection" : "Pick test location on map";
  if (map) map.getContainer().style.cursor = value ? "crosshair" : "";
}
$("select-map").addEventListener("click", () => {
  setPicking(!picking);
  if (picking) {
    feedback("Tap the map to select a test position, then press Apply test location.");
    $("map").scrollIntoView({ behavior: "smooth", block: "center" });
  } else if (selectionMarker) { selectionMarker.remove(); selectionMarker = null; }
});
$("use-phone").addEventListener("click", () => stopRide("Ride stopped because the device switched to phone location.") || mutate("/api/device/mode", "PUT", { mode: "phone" }, "Shared device switched to phone location. A fresh phone fix is required to report."));
$("collision").addEventListener("click", () => mutate("/api/hazards", "POST", {
  source: "mock", detected_at: new Date().toISOString(),
},
  (result) => `Incident added · Area ${result.area.id} now has ${result.area.incident_count} incidents (${result.area.status}).`));
$("centre").addEventListener("click", () => {
  const position = snapshot?.device.position;
  if (position && map) map.setView([position.lat, position.lon], 18);
});
$("reset").addEventListener("click", () => $("reset-dialog").showModal());
$("cancel-reset").addEventListener("click", () => $("reset-dialog").close());
$("confirm-reset").addEventListener("click", () => {
  $("reset-dialog").close();
  mutate("/api/demo/reset", "POST", {}, "All areas and incident counts cleared. Location unchanged.");
});

function stopSharing() {
  sharing = false;
  shareGeneration += 1;
  clearTimeout(shareTimer);
  $("phone-message").textContent = "This browser stopped sharing. The last phone fix expires after 15 seconds.";
  renderStatus();
}
$("stop-sharing").addEventListener("click", stopSharing);
$("share-phone").addEventListener("click", async () => {
  if (!window.isSecureContext || !navigator.geolocation) {
    $("phone-message").textContent = "Phone location requires HTTPS and browser location support. Use manual test mode on this HTTP connection.";
    return;
  }
  sharing = true;
  const generation = ++shareGeneration;
  renderStatus();
  // Phone activation explicitly chooses phone mode. Subsequent fixes never change mode.
  const switched = await mutate("/api/device/mode", "PUT", { mode: "phone" }, "Requesting this phone’s location…");
  if (!switched) { stopSharing(); return; }
  async function sample() {
    if (!sharing || generation !== shareGeneration) return;
    const started = performance.now();
    try {
      $("phone-message").textContent = "Requesting a fresh location… Keep this phone page open.";
      const fix = await new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition(resolve, reject,
        { enableHighAccuracy: true, maximumAge: 0, timeout: 8000 }));
      if (!sharing || generation !== shareGeneration) return;
      await api("/api/device/location", "POST", {
        lat: fix.coords.latitude, lon: fix.coords.longitude, accuracy_m: fix.coords.accuracy,
        captured_at: new Date(fix.timestamp).toISOString(),
      });
      if (!sharing || generation !== shareGeneration) return;
      $("phone-message").textContent = "Sharing this phone’s location. Manual mode, if selected, stays in control.";
      await refresh();
    } catch (error) {
      if (!sharing || generation !== shareGeneration) return;
      if (error.code === 1) {
        stopSharing();
        $("phone-message").textContent = "Location permission denied. Allow it in browser settings or use a test location.";
        return;
      }
      $("phone-message").textContent = error.message || "Location unavailable. Waiting for a new fix; manual test mode is available.";
    }
    if (sharing && generation === shareGeneration) shareTimer = setTimeout(sample, Math.max(0, 5000 - (performance.now() - started)));
  }
  sample();
});

/* Bike brake link over Web Bluetooth. The rider board has no Wi-Fi: it notifies its wheel speed to this
   page, the page posts it to the server, and writes the zone from the server's reply back to the board.
   If this page stops relaying, the board forgets the zone after 5 s and releases the brake.
   The board is also the hub for the Reporter TTGO: impacts it receives over LoRa wait in the impact
   characteristic until this page posts them to /api/hazards and writes their id back.
   UUIDs must match firmware/rider-nano/rider-nano.ino. */
const BIKE_SERVICE = "6f0c1e10-7d2a-4b8e-9c55-2a4e0f7b9d01";
const BIKE_SPEED = "6f0c1e11-7d2a-4b8e-9c55-2a4e0f7b9d01";
const BIKE_ZONE = "6f0c1e12-7d2a-4b8e-9c55-2a4e0f7b9d01";
const BIKE_IMPACT = "6f0c1e13-7d2a-4b8e-9c55-2a4e0f7b9d01";
const ZONE_CODES = { yellow: 1, red: 2 };
let bike = null; // See the object built in the Connect bike handler.
const bikeListeners = new WeakSet(); // Reconnects can return the same characteristic object: listen once.

/* Chrome allows one Bluetooth read/write at a time, so all of them go through this queue. */
function gattOp(current, operation) {
  const run = current.gattChain.then(operation, operation);
  current.gattChain = run.catch(() => {});
  return run;
}

function listenOnce(characteristic, handler) {
  if (bikeListeners.has(characteristic)) return;
  bikeListeners.add(characteristic);
  characteristic.addEventListener("characteristicvaluechanged", (event) => handler(event.target.value || characteristic.value));
}

function bikeMessage(message, warning = false) {
  $("bike-message").textContent = message;
  $("bike-message").classList.toggle("warning", warning);
}

function renderBike() {
  $("bike-connect").textContent = bike ? "Disconnect bike" : "Connect bike";
  $("bike-connect").disabled = !!bike?.connecting;
}

async function connectBike(current) {
  current.connecting = true;
  renderBike();
  try {
    const server = await current.device.gatt.connect();
    const service = await server.getPrimaryService(BIKE_SERVICE);
    const speedChar = await service.getCharacteristic(BIKE_SPEED);
    current.speedChar = speedChar;
    current.zoneChar = await service.getCharacteristic(BIKE_ZONE);
    listenOnce(speedChar, (value) => {
      if (bike?.speedChar !== speedChar) return;
      bike.lastNotify = performance.now();
      relayBikeSpeed(bike, value.getFloat32(0, true));
    });
    // Some browsers (e.g. Bluefy on iPhone) may not deliver notifications; polling below covers that.
    try { await speedChar.startNotifications(); } catch { /* Fall back to polling. */ }
    // Older bike firmware has no impact characteristic; speed and braking still work without it.
    // A phone can also remember the bike's old characteristic list: toggling Bluetooth off/on clears that.
    try {
      current.impactChar = await service.getCharacteristic(BIKE_IMPACT);
      current.impactLink = "impacts on";
    } catch (error) {
      current.impactChar = null;
      current.impactLink = `impacts unavailable (${error.name}): update the bike firmware, or turn phone Bluetooth off and on`;
    }
    if (current.impactChar) {
      const impactChar = current.impactChar;
      listenOnce(impactChar, (value) => { if (bike?.impactChar === impactChar) relayImpact(bike, value); });
      try { await impactChar.startNotifications(); } catch { current.impactLink = "impacts on (polled)"; }
    }
    clearInterval(current.poll);
    current.poll = setInterval(() => { pollBikeSpeed(current); pollBikeImpact(current); }, 1000);
    if (bike === current) bikeMessage(`Connected to ${current.device.name || "bike"}. Waiting for the first speed reading…`);
  } finally {
    current.connecting = false;
    renderBike();
  }
}

/* Reads speed and pending impacts directly when no notification arrived in the last 1.5 s. */
async function pollBikeSpeed(current) {
  if (bike !== current || current.connecting || current.relaying || current.polling) return;
  if (!current.device.gatt.connected || performance.now() - (current.lastNotify || 0) < 1500) return;
  current.polling = true;
  try {
    const value = await gattOp(current, () => current.speedChar.readValue());
    relayBikeSpeed(current, value.getFloat32(0, true));
  } catch (error) {
    if (bike === current) bikeMessage(`Could not read bike speed: ${error.message}`, true);
  } finally {
    current.polling = false;
  }
}

/* Checks for a waiting impact every 2 s even when notifications work, so a missed notification
   can't strand an impact on the bike (the bike holds it for 20 s). */
async function pollBikeImpact(current) {
  if (bike !== current || !current.impactChar || current.connecting || current.impactBusy || current.impactPolling) return;
  if (!current.device.gatt.connected || performance.now() - current.lastImpactPoll < 2000) return;
  current.impactPolling = true;
  current.lastImpactPoll = performance.now();
  try {
    relayImpact(current, await gattOp(current, () => current.impactChar.readValue()));
  } catch (error) {
    current.impactLink = `impact read failed: ${error.message}`;
  } finally {
    current.impactPolling = false;
  }
}

async function relayBikeSpeed(current, speed) {
  // Readings arrive once a second; skip one if the previous upload is still in flight.
  if (bike !== current || current.relaying || !Number.isFinite(speed)) return;
  current.relaying = true;
  try {
    const reply = await api("/api/rider/speed", "POST", { speed_kmh: Math.min(100, Math.max(0, speed)) });
    if (bike !== current) return;
    const zone = reply.zone?.status;
    const code = Uint8Array.of(ZONE_CODES[zone] ?? 0);
    await gattOp(current, () => (current.zoneChar.writeValueWithoutResponse
      ? current.zoneChar.writeValueWithoutResponse(code) : current.zoneChar.writeValue(code)));
    const mode = performance.now() - (current.lastNotify || 0) < 1500 ? "" : " (polling)";
    bikeMessage(`Bike connected${mode} · ${speed.toFixed(1)} km/h · ${zone ? `inside ${zone} zone` : "no brake zone"} · ${current.impactLink}`,
      !!zone || !current.impactChar);
  } catch (error) {
    if (bike === current) bikeMessage(`Relay failed: ${error.message} The bike releases its brake if this continues for 5 s.`, true);
  } finally {
    current.relaying = false;
  }
}

/* Value: id (u16), deviation in mg (u16), ms since detection (u32), little-endian; empty when nothing waits.
   Each impact is posted once, like the Reporter used to: an uncertain upload is not retried, because the
   server may already have counted it. The id is written back either way so the hub moves on. */
async function relayImpact(current, value) {
  if (bike !== current || current.impactBusy || !value || value.byteLength < 8) return;
  const id = value.getUint16(0, true);
  const impactG = value.getUint16(2, true) / 1000;
  const ageMs = value.getUint32(4, true);
  current.impactBusy = true;
  try {
    if (!current.postedImpacts.has(id)) {
      current.postedImpacts.add(id);
      try {
        const result = await api("/api/hazards", "POST", {
          source: "ttgo", impact: impactG, impact_unit: "g", detected_at: new Date(Date.now() - ageMs).toISOString(),
        });
        const locationNote = result.location?.method === "last_saved" ? " · used last saved GPS" : "";
        feedback(result.area
          ? `Reporter impact (${impactG.toFixed(2)} g) added · Area ${result.area.id} now has ${result.area.incident_count} incidents (${result.area.status})${locationNote}.`
          : `Reporter impact (${impactG.toFixed(2)} g) saved without a GPS location.`);
        refresh();
      } catch (error) {
        feedback(`Reporter impact (${impactG.toFixed(2)} g) not added: ${error.message}`, true);
      }
    }
    await gattOp(current, () => current.impactChar.writeValue(Uint8Array.of(id & 0xff, id >> 8)));
  } catch {
    // Acknowledgement lost: the hub repeats this impact, and the id check above stops a second post.
  } finally {
    current.impactBusy = false;
  }
}

async function onBikeDisconnected(current) {
  if (bike !== current) return; // Disconnected on purpose.
  for (let attempt = 1; attempt <= 5 && bike === current; attempt += 1) {
    bikeMessage(`Bike link lost. Reconnecting (attempt ${attempt} of 5)…`, true);
    await new Promise((resolve) => setTimeout(resolve, 1000 * attempt));
    if (bike !== current) return;
    try { await connectBike(current); return; } catch { /* Try again. */ }
  }
  if (bike !== current) return;
  clearInterval(current.poll);
  bike = null;
  renderBike();
  bikeMessage("Bike link lost. Make sure the bike is powered and nearby, then press Connect bike.", true);
}

function disconnectBike(message) {
  if (!bike) return;
  const { device, poll } = bike;
  clearInterval(poll);
  bike = null;
  if (device.gatt.connected) device.gatt.disconnect();
  renderBike();
  if (message) bikeMessage(message);
}

$("bike-connect").addEventListener("click", async () => {
  if (bike) { disconnectBike("Bike disconnected. Its brake releases within 5 s."); return; }
  if (!window.isSecureContext || !navigator.bluetooth) {
    bikeMessage("Bluetooth needs Chrome or Edge (Android or desktop) over HTTPS. iPhone Safari does not support it; try the Bluefy browser.", true);
    return;
  }
  let device;
  try {
    device = await navigator.bluetooth.requestDevice({ filters: [{ services: [BIKE_SERVICE] }] });
  } catch (error) {
    bikeMessage(error.name === "NotFoundError" ? "No bike selected." : `Bluetooth unavailable: ${error.message}`, error.name !== "NotFoundError");
    return;
  }
  const current = {
    device, speedChar: null, zoneChar: null, impactChar: null, impactLink: "impacts not checked yet", gattChain: Promise.resolve(),
    impactPolling: false, lastImpactPoll: 0,
    connecting: false, relaying: false, polling: false, impactBusy: false, lastNotify: 0, poll: null,
    postedImpacts: new Set(), // Impact ids already posted, kept across reconnects to this bike.
  };
  bike = current;
  device.addEventListener("gattserverdisconnected", () => onBikeDisconnected(current));
  try {
    await connectBike(current);
  } catch (error) {
    if (bike === current) disconnectBike();
    bikeMessage(`Could not connect to the bike: ${error.message}`, true);
  }
});

window.addEventListener("pagehide", () => { stopSharing(); stopRide(); disconnectBike(); });
setInterval(refresh, 2000);
setInterval(renderStatus, 500);
refresh();
