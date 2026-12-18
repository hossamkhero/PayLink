"""Lightweight async throughput/latency benchmark for NFR-2 (no k6 binary required).

Usage:
    python scripts/benchmark.py --url http://localhost:8080 --requests 200 --concurrency 20
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import time
from uuid import uuid4

import httpx


async def _run_payment(
    client: httpx.AsyncClient, service_id: str, sem: asyncio.Semaphore
) -> tuple[bool, float]:
    async with sem:
        start = time.perf_counter()
        inq = await client.post(
            "/inquiries",
            json={"biller_service_id": service_id, "input_fields": {"meterNumber": "123"}},
        )

        if inq.status_code != 201:
            return False, (time.perf_counter() - start) * 1000

        pay = await client.post(
            "/payments",
            json={"inquiry_id": inq.json()["id"]},
            headers={"Idempotency-Key": f"bench-{uuid4().hex}"},
        )
        elapsed_ms = (time.perf_counter() - start) * 1000

        return pay.status_code == 201, elapsed_ms


async def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark PayLink inquiry+payment flow.")
    parser.add_argument("--url", default="http://localhost:8080")
    parser.add_argument("--phone", default="01000000001")
    parser.add_argument("--password", default="paylink")
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=20)
    args = parser.parse_args()

    async with httpx.AsyncClient(base_url=args.url, timeout=15.0) as client:
        login = await client.post(
            "/auth/login", json={"login": args.phone, "password": args.password}
        )
        login.raise_for_status()

        billers = (await client.get("/billers")).json()
        electroco = next(b for b in billers if b["code"] == "ELECTROCO")
        service_id = electroco["services"][0]["id"]

        sem = asyncio.Semaphore(args.concurrency)
        wall_start = time.perf_counter()
        results = await asyncio.gather(
            *(_run_payment(client, service_id, sem) for _ in range(args.requests))
        )
        wall_s = time.perf_counter() - wall_start

    ok = sum(1 for success, _ in results if success)
    latencies = sorted(ms for _, ms in results)
    p50 = statistics.median(latencies)
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]
    p99 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.99))]

    print(
        f"Completed {ok}/{args.requests} in {wall_s:.2f}s "
        f"({args.requests / wall_s:.1f} req/s) | "
        f"p50={p50:.1f}ms p95={p95:.1f}ms p99={p99:.1f}ms"
    )


if __name__ == "__main__":
    asyncio.run(main())
