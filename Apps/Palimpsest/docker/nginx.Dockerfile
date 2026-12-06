# Only here so the config travels with the image rather than relying on four
# bind mounts being present. The compose file still mounts the Vue build and the
# HTML shell, since those change on every frontend build.
FROM nginx:1.27-alpine

RUN rm -f /etc/nginx/conf.d/default.conf

COPY docker/config/default.conf.template /etc/nginx/templates/default.conf.template
COPY docker/config/snippets/ /etc/nginx/snippets/
