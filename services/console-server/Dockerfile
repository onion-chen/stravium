# syntax=docker/dockerfile:1.7
FROM maven:3.9-eclipse-temurin-25 AS builder
WORKDIR /build
COPY pom.xml ./
RUN mvn -B -q dependency:go-offline
COPY src ./src
RUN mvn -B package -DskipTests

FROM eclipse-temurin:25-jre
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r app && useradd -r -g app -m app
WORKDIR /app
COPY --from=builder /build/target/*.jar /app/app.jar
RUN mkdir -p /app/data/storage /app/data/toolbox && chown -R app:app /app
USER app

EXPOSE 8081
HEALTHCHECK --interval=15s --timeout=3s --start-period=30s --retries=5 \
  CMD curl -fsS http://127.0.0.1:8081/api/v1/ping || exit 1

ENTRYPOINT ["java", "-jar", "/app/app.jar"]
