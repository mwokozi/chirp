# Small official Python base image
FROM python:3.12-slim
# No .pyc files, unbuffered logs, UTF-8 everywhere, no pip cache
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 LANG=C.UTF-8 PIP_NO_CACHE_DIR=1
# Application directory
WORKDIR /srv
# Install dependencies first to maximise layer caching
COPY requirements.txt .
# Install pinned-range dependencies
RUN pip install -r requirements.txt
# Copy the application code (env files are excluded by .dockerignore)
COPY . .
# Create an unprivileged user and hand over the code
RUN useradd --system --uid 10001 app && chown -R app /srv
# Never run as root
USER app
# Document the listening port
EXPOSE 8000
# Run uvicorn; access logs come from our middleware so uvicorn's are disabled
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers"]
