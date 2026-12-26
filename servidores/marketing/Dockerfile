# Servidor 3 · Marketing. onnxruntime-node necesita glibc: se usa la imagen slim, no alpine.
FROM node:22-slim AS build
WORKDIR /app
COPY package.json package-lock.json tsconfig.json ./
RUN npm ci
COPY src ./src
RUN npm run build && npm prune --omit=dev

FROM node:22-slim
WORKDIR /app
ENV NODE_ENV=production MODELS_DIR=/app/models ORT_DISABLE_TELEMETRY=1
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/dist ./dist
COPY package.json ./
USER node
EXPOSE 8003
CMD ["node", "dist/main.js"]
