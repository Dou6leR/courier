FROM node:22-alpine AS deps
WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

FROM deps AS dev
COPY . .
EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", "5173"]

FROM deps AS builder
COPY . .
ARG VITE_API_BASE_URL=/api/v1
ARG VITE_OSRM_URL=/osrm
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL \
    VITE_OSRM_URL=$VITE_OSRM_URL
RUN npm run build

FROM nginx:1.27-alpine AS prod
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html
EXPOSE 80
