/* One shared demo device. The server owns location selection, grouping and counts. */
"use strict";
const $ = (id) => document.getElementById(id);
const colours = { yellow: "#b58b00", orange: "#d56822", red: "#c7433b" };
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
const areaLayers = new Map();

const map = window.L ? L.map("map").setView([45.4973, -73.5789], 16) : null;
if (map) {
  const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  tiles.on("tileerror", () => notice("Map tiles could not load. Check your internet connection; coordinate controls still work."));
  map.on("click", (event) => {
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
  if (!device) return;
  const labels = { manual: "Manual test location", fresh: "Phone location active", stale: "Location stale", unavailable: "Waiting for phone location" };
  $("location-status").textContent = labels[device.status];
  $("map-mode").textContent = labels[device.status];
  const accuracy = device.phone?.accuracy_m;
  $("location-detail").textContent = device.mode === "manual"
    ? "Simulated position shared by both screens. Phone updates will not move it."
    : device.phone
      ? `Last fix ${Math.floor(device.age)} s ago · accuracy ±${Math.round(accuracy)} m.${accuracy > 25 ? " Accuracy exceeds our 25 m area radius." : ""}${device.status === "stale" ? " New incidents blocked." : ""}`
      : "Use your phone to share location, or choose a manual test position.";
  $("coordinates").textContent = device.position
    ? `${device.position.lat.toFixed(6)} / ${device.position.lon.toFixed(6)}` : "— / —";
}

function renderMap() {
  const device = snapshot.device;
  const areas = snapshot.areas;
  $("total-incidents").textContent = snapshot.totals.incidents;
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
    const content = `<strong>Area ${area.id} · ${area.status}</strong><br>${area.incident_count} incidents · fixed 25 m radius`;
    if (layer.getPopup()) layer.setPopupContent(content);
    else layer.bindPopup(content);
  }
  if (device.position) {
    const point = [device.position.lat, device.position.lon];
    if (!deviceMarker) {
      deviceMarker = L.circleMarker(point, { radius: 7, weight: 3, color: "white", fillColor: "#173f38", fillOpacity: 1 }).addTo(map);
      deviceMarker.bindTooltip("Shared demo device");
    } else deviceMarker.setLatLng(point);
    if (!centredOnce) {
      map.setView(point, 18);
      centredOnce = true;
    }
    if (device.mode === "phone" && device.phone) {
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
  const applied = await mutate("/api/device/mode", "PUT", {
    mode: "manual", lat: Number($("lat").value), lon: Number($("lon").value),
  }, "Test location applied to the shared device.");
  if (applied) {
    setPicking(false);
    if (selectionMarker) { selectionMarker.remove(); selectionMarker = null; }
  }
});
function setPicking(value) {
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
$("use-phone").addEventListener("click", () => mutate("/api/device/mode", "PUT", { mode: "phone" }, "Shared device switched to phone location. A fresh phone fix is required to report."));
$("collision").addEventListener("click", () => mutate("/api/hazards", "POST", { source: "mock" },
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

window.addEventListener("pagehide", stopSharing);
setInterval(refresh, 2000);
setInterval(renderStatus, 500);
refresh();
