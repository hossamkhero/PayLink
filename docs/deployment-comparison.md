# Deployment Options Comparison

This page compares our current **local Docker Compose deployment** against two realistic cloud alternatives for running PayLink (`app`, 2 workers, PostgreSQL 16, Redis 7, and mock/live biller access):

1. **Local Docker Compose** (team laptop / GitHub self-hosted runner) — *current Phase 2 setup*.
2. **Single Cloud VM** (e.g., Hetzner Cloud CPX21 / AWS EC2 `t3.small` running Docker Compose, or a `t3.medium` with Postgres + Redis on the VM).
3. **Managed Container Service** (e.g., AWS ECS Fargate + RDS PostgreSQL + ElastiCache Redis, or Google Cloud Run + Cloud SQL + Memorystore).

## Side-by-Side Comparison

| Dimension | Local Docker Compose (Current) | Single Cloud VM (e.g., EC2 / Hetzner VPS) | Managed Container Service (e.g., ECS Fargate + RDS + ElastiCache) |
|---|---|---|---|
| **Estimated monthly cost** | **$0** (uses existing laptop & electricity) | **$6–$35 / mo** (Hetzner 2–3 vCPU ~$6–$10; AWS `t3.small`–`t3.medium` ~$15–$35 + small EBS volume) | **$120–$300+ / mo** (Fargate tasks for API + 2 workers ~$40–$80, RDS Postgres ~$30–$100, ElastiCache Redis ~$15–$50, ALB + NAT + logs ~$35–$70) |
| **Setup & ops effort** | **Low** — 1 `docker-compose.yml`, 1 deploy script; no cloud IAM, VPC, or TLS | **Medium** — SSH hardening, firewall, reverse proxy (Caddy/Nginx) for TLS, cron DB backups, OS patching, container updates | **Medium-High initially, Low ongoing** — Terraform/IaC, VPC, IAM, ECR; cloud handles OS patching, TLS certs, log aggregation, and backups |
| **Scaling** | **Vertical only, bounded by laptop** — cannot handle traffic when laptop sleeps | **Vertical** (resize VM, brief downtime); can run multiple `uvicorn` workers up to ~1,000+ RPS before DB I/O caps out | **Horizontal & automatic** — autoscale `app` on CPU/RPS and scale `notification-worker` independently on Redis stream lag; zero-downtime rolling/blue-green deploys |
| **Availability / SLA** | **None** — goes down on laptop sleep, reboot, power cut, or Wi-Fi drop | **~99.5% (single host)** — single point of failure; reboot or disk failure causes downtime | **99.9%–99.95%** — multi-AZ load balancer, multi-AZ RDS failover, automatic container replacement |
| **Data durability & backup** | Local Docker volume (`pgdata`); lost if laptop drive fails unless manually backed up | Local volume + scheduled `pg_dump` to object storage (S3/B2); RPO depends on cron interval (e.g., 1–24 h) | Automated daily snapshots + point-in-time recovery (PITR) to the second; encrypted at rest by default |
| **Security & compliance** | No public ingress (needs tunnel for real TopUpNet callbacks); secrets in local `.env` | Static public IP + HTTPS for biller webhooks; secrets managed on host (risk if SSH compromised) | Private subnets for DB/Redis, KMS encryption, Secrets Manager, audit logs (CloudTrail) — required for Egyptian fintech/CBE expectations |
| **Rollback & CI/CD** | `paylink:previous` tag swap via `scripts/rollback.sh` (~10 s downtime) | SSH or self-hosted runner pulls previous image tag (~10 s downtime) | Native ECS deployment circuit breaker or Cloud Run traffic split back to prior revision (**0 s downtime**) |
| **Key risks** | Laptop offline breaks CI deploy; no real webhook reachability; no redundancy | Single-VM outage; operator error during manual OS/DB upgrades; noisy-neighbor CPU | **Cost overruns** (NAT gateways, cross-AZ traffic, idle DBs); vendor lock-in; steeper debugging curve for a small team |

## Recommendation

- **Now (course project & demo):** Keep **Local Docker Compose** — zero cost, reproducible from a clean clone, and matches brief §4.6.
- **Early pilot / staging with real biller callbacks:** Move to a **Single Cloud VM** with Caddy (automatic HTTPS) and automated encrypted `pg_dump` to S3. It gives a public HTTPS endpoint for TopUpNet webhooks and 24/7 uptime for under $15/mo.
- **Production (real customer money):** Move to a **Managed Container Service** (ECS Fargate or Cloud Run) with **multi-AZ managed Postgres** (PITR + encryption) and managed Redis. For a wallet backend holding customer funds, zero-downtime rollbacks, multi-AZ durability, and independent worker scaling outweigh the ~$150–$300/mo baseline cost.
