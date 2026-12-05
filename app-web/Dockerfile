# Dockerfile multi-stage de KickoffIVA (Node 20).
#
# ⚠️  SECRETOS: los valores sensibles (APP_SECRET, ENCRYPTION_KEY, DATABASE_URL,
# claves de Transbank/SMTP/WhatsApp, etc.) NUNCA entran por archivo ni se hornean
# en la imagen. Se inyectan en runtime como variables de entorno del orquestador
# (Docker -e, docker-compose environment:, secretos del PaaS). El .dockerignore
# excluye .env, *.keystore, *.jks y local.properties para que `COPY . .` no los
# arrastre a la imagen.
FROM node:20-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM node:20-slim
WORKDIR /app
ENV NODE_ENV=production
COPY --from=build /app ./
EXPOSE 3000
CMD ["npm", "start"]
