import http from 'k6/http';
export const options = { vus: 64, duration: '10s', discardResponseBodies: true };
export default function () { http.get(`${__ENV.TARGET}/health`); }
