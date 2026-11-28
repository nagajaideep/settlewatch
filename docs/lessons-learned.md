# Lessons learned: incident and problem log

A blameless, postmortem-style record of what went wrong while building and deploying SettleWatch,
how each problem was found, the root cause, the fix, and what changed so it can't recur.
Format follows ITIL problem management: symptom → root cause → resolution → prevention.

---

## 1. Settlement engine "worked" but saved nothing

| | |
|---|---|
| **Symptom** | Logs said `Settlement sweep processed=1 settled=1`, yet the trade stayed `PENDING` in the database. |
| **Found by** | Smoke-testing the running app against a real Postgres, not just unit tests. |
| **Root cause** | The `@Scheduled` method called `this.sweep()` on the same class. Spring's `@Transactional` works through a proxy, so a self-call bypasses it. With no transaction, entity changes were never flushed and `FOR UPDATE SKIP LOCKED` ran outside a transaction. |
| **Fix** | Moved scheduling into a separate `SettlementScheduler` bean so the call goes through the transactional proxy. |
| **Prevention** | Added a Testcontainers integration test that books trades, runs a sweep and asserts the *database* state (positions and summary), not the method's return value. |

## 2. App crashed on startup only inside Docker

| | |
|---|---|
| **Symptom** | Worked with `java -jar` locally; the container exited with `No implementation of the random number generator algorithm "L32X64MixRandom" is available`. |
| **Found by** | Running the real Docker Compose stack before calling the work done. |
| **Root cause** | `RandomGenerator.getDefault()` needs the `jdk.random` module, which the slim JRE base image doesn't include. |
| **Fix** | Switched to `java.util.Random` (thread-safe, always present). |
| **Prevention** | Lesson: the deployable artifact is the image, not the jar. Test the image itself. CI builds the image on every push. |

## 3. Integration test silently skipped

| | |
|---|---|
| **Symptom** | `mvn verify` printed **BUILD SUCCESS**, but the Testcontainers test showed `Skipped: 1`. |
| **Found by** | Reading the test summary instead of trusting the green build. |
| **Root cause** | Docker Engine 29 raised its minimum API version; Testcontainers 1.21.3 used an older one, couldn't connect, and `disabledWithoutDocker` turned that into a skip. |
| **Fix** | Upgraded Testcontainers to 1.21.4, verified against a stock Docker 29 daemon: 22/22 tests run, 0 skipped. |
| **Prevention** | A skipped test is a failed signal. Check skip counts, not just the exit code. |

## 4. An index that cost 44 MB and did nothing

| | |
|---|---|
| **Symptom** | After adding indexes, the benchmark showed the planner never chose the covering index built for the positions query. |
| **Root cause** | Only about 190 settled rows per client, so a bitmap scan on the existing composite index (0.7 ms) was cheaper than an index-only scan. |
| **Fix** | Removed it, saving 44 MB and the write cost on every insert and update. |
| **Prevention** | Every index must show a plan change in `EXPLAIN ANALYZE` before it ships. See [performance.md](performance.md). |

## 5. The monitoring found a slow query I had missed

| | |
|---|---|
| **Symptom** | During a game day (index dropped on purpose), the SRE bot's ticket listed `SELECT status, COUNT(*) … GROUP BY status` at **74 ms**, a full scan behind the dashboard summary. |
| **Root cause** | Counting all rows can't use a selective index; it grows linearly with the table. |
| **Status** | Logged as a known problem with options (short cache, counter table, materialized view). Not client-facing at 1M rows; would matter at 10M. |
| **Takeaway** | The diagnosis tooling paid for itself on its first real run. |

## 6. Hosting with no international credit card

| | |
|---|---|
| **Problem** | Oracle Cloud's free tier needs an international-capable card; my card is a domestic RuPay card. AWS needs a card for most sign-ups, and the DigitalOcean student credit had ended. |
| **Decision** | Split the stack across free tiers with no card: **Render** (app container) and **Neon** (Postgres). Render's own free Postgres is deleted after 30 days, which is why Neon is used. The monitoring stack stays in Docker Compose for demos. |
| **Trade-off accepted** | Free web services sleep after 15 min idle (1–2 min cold start). Mitigated with an UptimeRobot health-check ping every 5 minutes, which also adds external uptime alerting. |

## 7. Fitting a Spring Boot service into 512 MB

| | |
|---|---|
| **Risk** | Render free gives 512 MB RAM and 0.1 CPU. JVM defaults could exceed the limit and get OOM-killed. |
| **Approach** | Reproduced the limits locally (`docker run --memory 512m --cpus 0.1`) before deploying. |
| **Result** | `-Xmx256m -XX:MaxMetaspaceSize=128m -Xss512k -XX:+UseSerialGC -XX:TieredStopAtLevel=1` and a pool of 5 connections: **~230 MB used**, startup about 2 minutes at 0.1 CPU. |

## 8. Database connection gotchas on Neon

| | |
|---|---|
| **Pooled endpoint** | Neon's default connection string goes through PgBouncer in transaction mode, which breaks Flyway's session-level migration lock. Fix: use the direct (non-pooled) endpoint. |
| **URL format** | Neon gives a libpq URL (`postgresql://user:pass@host/db?sslmode=require&channel_binding=require`); the JDBC driver needs `jdbc:postgresql://host/db?sslmode=require` with user and password as separate variables. |

## 9. Seed pipeline failed with a misleading error

| | |
|---|---|
| **Symptom** | The GitHub Actions seed job retried 30 times with `connection to server on socket "/var/run/postgresql/.s.PGSQL.5432" failed`. |
| **Root cause** | The repository secret hadn't been created under the name the workflow expected, so the URL was **empty**. `psql` then silently fell back to a local Unix socket, which hid the real problem. A second attempt used the documentation placeholder `YOUR_PASSWORD` instead of the real value. |
| **Fix** | The workflow now validates the secret up front and fails fast with a clear message. It accepts either secret name, strips pasted quotes or a `DATABASE_URL=` prefix, masks the value in logs, and runs an explicit connection check before waiting on the schema. |
| **Prevention** | Lesson: validate configuration at the boundary, and make "missing config" and "service down" fail differently. |

## 10. Credential exposure and rotation

| | |
|---|---|
| **What happened** | While debugging, the Neon database connection string, password included, was pasted in plain text outside a secret store. |
| **Response** | Treated it as compromised, the same as a leaked production secret: 1) reset the `neondb_owner` password in Neon, 2) updated `DB_PASSWORD` in Render's environment and redeployed, 3) updated the `SEED_DATABASE_URL` GitHub Actions secret, 4) checked the app's `/actuator/health` returned `UP` on the new credential. |
| **Prevention** | Secrets live only in Render environment variables and GitHub encrypted secrets. Nothing secret is committed (`.env` is git-ignored), workflows mask secret values in logs, and the app reads every credential from the environment. |
| **Next step** | Use a dedicated least-privilege database role for the app instead of the owner role. |

---

## What I'd tell an interviewer

- **Test the thing you ship.** Two of the bugs only appeared in the real container or against the real database.
- **Green isn't always green.** A skipped test and a "processed=1" log line both hid failures.
- **Measure before and after.** Indexes, memory limits and cold starts were all measured, not assumed.
- **Treat secrets like production, even in a side project.** Rotate on exposure, then fix the process.
