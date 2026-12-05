# nginx HTTPS proxy. Runs as uid 1000, creates a self-signed certificate on first start if none exists.
FROM nginx:1.31-alpine

RUN apk add --no-cache openssl \
 && rm -f /etc/nginx/conf.d/default.conf \
 && mkdir -p /var/cache/nginx /run/nginx \
 && chown -R 1000:1000 /var/cache/nginx /run/nginx /etc/nginx/conf.d \
 && sed -i 's#^pid .*#pid /run/nginx/nginx.pid;#; s#^user .*##' /etc/nginx/nginx.conf

COPY default.conf.template /etc/nginx/templates/default.conf.template
COPY proxy_headers.inc /etc/nginx/proxy_headers.inc
COPY 05-make-cert.sh /docker-entrypoint.d/05-make-cert.sh
RUN chmod 0755 /docker-entrypoint.d/05-make-cert.sh && chmod 0644 /etc/nginx/templates/default.conf.template

USER 1000:1000
EXPOSE 8443 8080
