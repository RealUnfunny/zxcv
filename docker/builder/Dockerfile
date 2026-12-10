FROM python:3.12-slim

# Node 20 LTS (for node builds) + minimal deps
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir requests==2.32.3

WORKDIR /app
COPY builder.py /app/builder.py

# No secrets baked in; config via env.
ENV PYTHONUNBUFFERED=1
CMD ["python", "-u", "/app/builder.py"]
