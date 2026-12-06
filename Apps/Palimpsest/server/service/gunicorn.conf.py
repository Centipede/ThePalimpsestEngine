"""
Gunicorn configuration -- and unlike its predecessor, this file is actually used.

The old stack shipped a gunicorn config, never installed gunicorn, and ran
`manage.py runserver` in the container, so the config had never once executed.
Here gunicorn is in requirements.txt and is the default CMD.
"""

import os

bind = "0.0.0.0:8000"
backlog = 2048

# A single-household service with one reader. Two workers means a slow request
# cannot block the other, which matters because the study endpoints call LLMs
# synchronously; there is no gain past that.
workers = int(os.environ.get("GUNICORN_WORKERS", "2"))
worker_class = "sync"

# Must exceed nginx's proxy_read_timeout, or gunicorn kills the worker first and
# nginx reports a 502 for what was really a slow upstream.
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "660"))
graceful_timeout = 30
keepalive = 5

accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOG_LEVEL", "info")
