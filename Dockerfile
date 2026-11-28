# ---- build the jar (platform-independent, so compile once on the native builder even for arm64) ----
FROM --platform=$BUILDPLATFORM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -q -B dependency:go-offline
COPY src ./src
RUN mvn -q -B -DskipTests package

# ---- runtime: Java app, plus the Python SRE bot (started only when EMBEDDED_SRE_BOT=true) ----
FROM eclipse-temurin:21-jre
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home /app app \
    && mkdir -p /app/logs && chown -R app:app /app
COPY sre-bot/requirements.txt /opt/sre-bot/requirements.txt
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /opt/sre-bot/requirements.txt gunicorn==23.0.0
COPY sre-bot/sre_bot /opt/sre-bot/sre_bot
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
WORKDIR /app
COPY --from=build /src/target/settlewatch.jar app.jar
USER app
ENV LOG_FILE=/app/logs/settlewatch.log \
    JAVA_OPTS="-XX:MaxRAMPercentage=75 -XX:+ExitOnOutOfMemoryError" \
    EMBEDDED_SRE_BOT=false
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
