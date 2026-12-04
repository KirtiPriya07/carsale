# Build from frontend/:  docker build -t carsale-web --build-arg BACKEND_URL=... --build-arg NEXT_PUBLIC_WS_URL=... .
FROM node:22-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# both are read at BUILD time (the /api rewrite and the public WebSocket origin); neither is a secret
ARG BACKEND_URL=http://api:8010
ARG NEXT_PUBLIC_WS_URL=ws://127.0.0.1:8010
ENV BACKEND_URL=$BACKEND_URL NEXT_PUBLIC_WS_URL=$NEXT_PUBLIC_WS_URL NEXT_TELEMETRY_DISABLED=1
RUN npm run build && npm prune --omit=dev

FROM node:22-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
COPY --from=build /app ./
USER node
EXPOSE 3000
CMD ["npm", "run", "start"]
