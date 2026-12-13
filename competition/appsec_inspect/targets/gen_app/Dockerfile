# gen_app (seed 4242) - the repo's own generated Flask app, one instance.
#
# Base image `python:3.12-alpine` (74.9 MB) was already on disk, so nothing is
# fetched except the single pinned dependency (flask) at build time.
# Only app_4242.py is copied: the manifest in _gt/ NEVER enters the image.
FROM python:3.12-alpine

RUN pip install --no-cache-dir "flask==3.0.3"

WORKDIR /app
COPY app_4242.py /app/app.py

ENV PYTHONUNBUFFERED=1
EXPOSE 9000

# dev server on purpose (the generator calls app.run); single process, no reloader
CMD ["python3", "/app/app.py"]
