import http from 'k6/http';
import { check } from 'k6';
import { Rate, Trend } from 'k6/metrics';
import { SharedArray } from 'k6/data';

const ids = new SharedArray('item ids', () => JSON.parse(open('/scripts/items.json')));
if (!ids.length) throw new Error('Run python -m scripts.seed and docker compose build k6 first');
const successfulDuration = new Trend('successful_request_duration',true);
const sloErrors = new Rate('slo_5xx');
const sloLatency = new Rate('slo_latency_bad');
export const options = {
  scenarios: { predictions: {
    executor: 'constant-arrival-rate', rate: Number(__ENV.RATE || 50),
    timeUnit: '1s', duration: __ENV.DURATION || '30s',
    preAllocatedVUs: Number(__ENV.VUS || 100), maxVUs: Number(__ENV.MAX_VUS || 500),
  }},
  thresholds: {
    slo_5xx: ['rate<=0.005'],
    slo_latency_bad: ['rate<=0.01'],
    dropped_iterations: ['count==0'],
    checks: ['rate==1'],
  },
  summaryTrendStats: ['avg','p(50)','p(95)','p(99)','max'],
};
export default function () {
  const itemId = ids[Math.floor(Math.random()*ids.length)];
  const r = http.post(`${__ENV.BASE_URL || 'http://localhost:8000'}/simple_predict`,
    JSON.stringify({item_id:itemId}), {
      headers: {'Content-Type':'application/json'},
      tags: {name:'POST /simple_predict'}, timeout:'5s',
    });
  if (r.status===200) successfulDuration.add(r.timings.duration);
  sloErrors.add(r.status === 0 || r.status >= 500);
  sloLatency.add(r.timings.duration >= 500);
  check(r, {'valid moderation result': v => v.status === 200 && (v.body === 'true' || v.body === 'false')});
}
