# One image for the web app and the collector. Runs as uid 1000, never root.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/srv \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-deps -r requirements.txt && pip check \
 && groupadd -g 1000 app && useradd -u 1000 -g 1000 -M -d /srv -s /usr/sbin/nologin app

COPY app ./app
# Hardened servers often use umask 077; make the code readable whatever the host's umask was.
RUN chmod -R u=rwX,go=rX /srv/app

USER 1000:1000
EXPOSE 8000
CMD ["uvicorn", "app.web.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", "--no-proxy-headers", "--no-access-log"]
