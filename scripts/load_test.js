// NFR-2 load test: 100 payments/sec sustained for 60s against PayLink + ElectroCo mock.
// Supports multiple seeded accounts (PAYLINK_PHONES=comma-separated) so accounts don't serialize
// on a single customer's row lock.

import http from "k6/http";
import { check } from "k6";

const BASE_URL = __ENV.BASE_URL || "http://127.0.0.1:8080";
const PASSWORD = __ENV.PAYLINK_PASSWORD || "paylink";
const PHONES = (__ENV.PAYLINK_PHONES || __ENV.PAYLINK_PHONE || "01000000001")
  .split(",")
  .map((s) => s.trim())
  .filter(Boolean);
const RATE = Number(__ENV.RATE || "100");
const DURATION = __ENV.DURATION || "60s";

export const options = {
  scenarios: {
    sustained_payments: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: 60,
      maxVUs: 250,
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<500"],
    http_req_failed: ["rate<0.01"],
  },
};

export function setup() {
  const cookies = [];
  for (const phone of PHONES) {
    const login = http.post(
      `${BASE_URL}/auth/login`,
      JSON.stringify({ login: phone, password: PASSWORD }),
      { headers: { "Content-Type": "application/json" } }
    );
    check(login, { "login 200": (r) => r.status === 200 });
    const raw = login.cookies.paylink_session
      ? `paylink_session=${login.cookies.paylink_session[0].value}`
      : (login.headers["Set-Cookie"] || "").split(";")[0];
    cookies.push(raw);
  }

  const billers = http.get(`${BASE_URL}/billers`, { headers: { Cookie: cookies[0] } }).json();
  const electroco = billers.find((b) => b.code === "ELECTROCO");
  return { cookies, serviceId: electroco.services[0].id };
}

export default function (data) {
  const cookie = data.cookies[(__VU - 1) % data.cookies.length];
  const headers = {
    "Content-Type": "application/json",
    Cookie: cookie,
  };

  const inquiry = http.post(
    `${BASE_URL}/inquiries`,
    JSON.stringify({
      biller_service_id: data.serviceId,
      input_fields: { meterNumber: "123" },
    }),
    { headers }
  );
  if (!check(inquiry, { "inquiry 201": (r) => r.status === 201 })) {
    return;
  }

  const key = `k6-${__VU}-${__ITER}`;
  const payment = http.post(
    `${BASE_URL}/payments`,
    JSON.stringify({ inquiry_id: inquiry.json("id") }),
    { headers: { ...headers, "Idempotency-Key": key } }
  );
  check(payment, {
    "payment 201": (r) => r.status === 201,
    "payment completed": (r) => r.status === 201 && r.json("status") === "COMPLETED",
  });
}
