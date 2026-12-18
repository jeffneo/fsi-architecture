# Case gateway image. Build context: services/gateway. Contract and fixtures are mounted read-only at run time.
FROM maven:3.10.3-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -q -B dependency:go-offline
COPY src ./src
RUN mvn -q -B package -DskipTests

FROM eclipse-temurin:21-jre-alpine
RUN addgroup -S cf && adduser -S cf -G cf
USER cf
WORKDIR /app
COPY --from=build /src/target/gateway.jar /app/gateway.jar
EXPOSE 8090
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=60", "-jar", "/app/gateway.jar"]
