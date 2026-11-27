// Exercise the actual route controller's asynchronous API calls without a browser.
const { readFileSync } = require('node:fs');
const { test } = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const path = require('node:path');
const source = readFileSync(path.join(__dirname, '../server/static/app.js'), 'utf8');
function section(start, end) { return source.slice(source.indexOf(start), source.indexOf(end, source.indexOf(start))); }
const controller = section('async function startRide()', '/* Always-visible readout')
  + section('async function finishRide()', 'function warnNearby(');
function setup(fail = false) {
  const calls = [];
  const context = vm.createContext({
    route: [{ lat: 45, lng: -73 }, { lat: 45.001, lng: -73 }], ride: null,
    sharing: true, requestsScheduled: 0, messages: [],
    performance: { now: () => 100 }, map: { panTo() {} },
    routeLengths: () => [0, 100], placeDeviceMarker() {},
    setDrawing() {}, setPicking() {}, renderStatus() {}, warnNearby() {},
    refresh: async () => {}, rideFrame() {}, cancelAnimationFrame() {},
    api: async (url, method, data) => {
      calls.push({ url, method, data });
      if (fail && url === '/api/device/location') throw new Error('offline');
      return {};
    },
  });
  context.stopSharing = () => { context.sharing = false; };
  context.rideMessage = message => context.messages.push(message);
  context.requestAnimationFrame = () => ++context.requestsScheduled;
  vm.runInContext(controller, context);
  return { context, calls };
}
test('starting a ride publishes a timestamped simulated fix before animation', async () => {
  const { context, calls } = setup();
  await vm.runInContext('startRide()', context);
  assert.equal(context.sharing, false);
  assert.equal(calls[0].url, '/api/device/mode');
  assert.equal(calls[0].data.mode, 'phone');
  assert.equal(calls[1].url, '/api/device/location');
  assert.equal(calls[1].data.source, 'simulated');
  assert.ok(Number.isFinite(Date.parse(calls[1].data.captured_at)));
  assert.equal(context.requestsScheduled, 1);
});
test('ride updates do not overwrite location through manual mode', async () => {
  const { context, calls } = setup();
  await vm.runInContext('startRide()', context);
  calls.length = 0;
  await vm.runInContext('ride.point = [45.002, -73]; pushRide(ride)', context);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/device/location');
  assert.equal(calls[0].data.lat, 45.002);
  assert.equal(calls[0].data.source, 'simulated');
});
test('finishing preserves timestamped simulation history for delayed impacts', async () => {
  const { context, calls } = setup();
  await vm.runInContext('startRide()', context);
  calls.length = 0;
  await vm.runInContext('ride.point = [45.001, -73]; finishRide()', context);
  assert.equal(context.ride, null);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/device/location');
  assert.equal(calls[0].data.source, 'simulated');
  assert.ok(Number.isFinite(Date.parse(calls[0].data.captured_at)));
});
test('failed initial location upload stops the ride before animation', async () => {
  const { context } = setup(true);
  await vm.runInContext('startRide()', context);
  assert.equal(context.ride, null);
  assert.equal(context.requestsScheduled, 0);
  assert.ok(context.messages.some(message => message.includes('offline')));
});
