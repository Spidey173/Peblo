import http from 'k6/http'
import { check, sleep } from 'k6'

export const options = {
  stages: [
    { duration: '15s', target: 25 },
    { duration: '30s', target: 50 },
    { duration: '15s', target: 0 },
  ],
  thresholds: {
    http_req_duration: ['p(95)<250'],
    http_req_failed: ['rate<0.01'],
  },
}

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000'

export default function () {
  const health = http.get(`${BASE_URL}/api/health`)
  check(health, { 'health status 200': (r) => r.status === 200 })

  const ready = http.get(`${BASE_URL}/api/ready`)
  check(ready, { 'ready status 200 or 503': (r) => r.status === 200 || r.status === 503 })
  sleep(0.1)
}
