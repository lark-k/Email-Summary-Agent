# Admin console: built with Node, served by nginx, which also proxies the API.
# Where Docker Hub is unreachable, pass mirrors, e.g. public.ecr.aws/docker/library/node:22-alpine.
ARG NODE_IMAGE=node:22-alpine
ARG NGINX_IMAGE=nginx:1.27-alpine

FROM ${NODE_IMAGE} AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ARG VITE_LICENSE_AGENT_CONSOLE_URL=""
RUN npm run build

FROM ${NGINX_IMAGE}
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 80
