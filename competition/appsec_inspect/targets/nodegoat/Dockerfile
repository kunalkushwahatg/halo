# OWASP NodeGoat 1.3.0 (upstream https://github.com/OWASP/NodeGoat, unmodified).
# Base image and `npm install --production` mirror the repo's own Dockerfile
# (node:12-alpine).  The production dependency set is pure JavaScript, so there
# is no native toolchain and no build leftovers to clean up.
#
# Difference from upstream: the compose file's `until nc -z mongo ... && node
# artifacts/db-reset.js && npm start` loop lives in docker-entrypoint.sh, so a
# plain `docker run` of this image is always wait-for-mongo -> seed -> serve.
FROM node:12-alpine
WORKDIR /app
COPY src/package.json src/package-lock.json ./
RUN npm install --production --no-audit --no-fund
COPY src/ ./
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh
ENV NODE_ENV=production
ENV PORT=4000
ENV MONGODB_URI=mongodb://mongo:27017/nodegoat
# Keep the runtime small: the box only has 3.7 GiB for every stack.
ENV NODE_OPTIONS=--max-old-space-size=192
EXPOSE 4000
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
