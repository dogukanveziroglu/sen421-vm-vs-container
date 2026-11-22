// Closed-model saturation test: a fixed number of virtual users send requests back to back.
import http from 'k6/http';

const TARGET = __ENV.TARGET;            // e.g. http://192.168.1.201:8080
const ENDPOINT = __ENV.ENDPOINT || '/health';
const VUS = Number(__ENV.VUS || 64);
const DURATION = __ENV.DURATION || '30s';

export const options = {
  discardResponseBodies: true,
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  scenarios: { closed: { executor: 'constant-vus', vus: VUS, duration: DURATION, gracefulStop: '5s' } },
};

export default function () {
  http.get(`${TARGET}${ENDPOINT}`, { timeout: '10s' });
}

export function handleSummary(data) {
  return { [__ENV.OUT || 'summary.json']: JSON.stringify(data) };
}
