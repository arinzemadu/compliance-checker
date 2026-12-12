# Compliance Checker API: FastAPI + Playwright (Chromium) + axe-core.
# The base image ships Chromium and its system libraries; its tag must match
# playwright in requirements.txt.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore

COPY requirements.txt /tmp/requirements.txt
RUN python3 -m pip install --break-system-packages -q -r /tmp/requirements.txt && rm /tmp/requirements.txt

WORKDIR /app
COPY *.py ./
COPY data/ ./data/
COPY vendor/ ./vendor/

# pwuser is the image's unprivileged user.
USER pwuser
EXPOSE 8000
CMD ["python3", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", "--proxy-headers", "--forwarded-allow-ips", "*"]
