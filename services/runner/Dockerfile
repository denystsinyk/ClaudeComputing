FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system runner \
    && useradd --system --gid runner runner \
    && chown runner:runner /tmp \
    && chmod 1777 /tmp

COPY runner.py /app/runner.py
# ECS initializes the mounted scratch volume from this directory.
VOLUME ["/tmp"]
USER runner
ENV PYTHONDONTWRITEBYTECODE=1

ENTRYPOINT ["python", "/app/runner.py"]
