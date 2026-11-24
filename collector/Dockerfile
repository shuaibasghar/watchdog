FROM python:3.12-slim

# Only the collector's own code and its runtime requirements: no tests, no .env.
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY collector ./collector

# Not root. To read the Docker socket or log files, give this user access to them (group or read-only mount) instead of
# running the collector as root.
RUN useradd --no-create-home --uid 10001 collector
USER collector

CMD ["python", "-m", "collector"]
