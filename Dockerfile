# docker build .                               the normal image
# docker build --build-arg PROCESSOR=gpu .     the one that can use an NVIDIA graphics card, about 3 GB larger
ARG PROCESSOR=cpu

FROM python:3.13-slim-trixie AS cpu

RUN apt-get update \
 && apt-get install -y --no-install-recommends libimage-exiftool-perl \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "uv==0.9.*"

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache
# The models, in their own layer because they rarely change.
COPY photocollab/models.py /tmp/models.py
RUN python /tmp/models.py /app/models

FROM cpu AS gpu
COPY requirements-gpu.txt ./
RUN uv pip uninstall onnxruntime \
 && uv pip install --no-cache --no-deps --require-hashes -r requirements-gpu.txt

FROM ${PROCESSOR}
COPY requirements-claude.txt ./
RUN uv pip install --no-cache --no-deps --require-hashes -r requirements-claude.txt
COPY requirements-video.txt ./
RUN uv pip install --no-cache --no-deps --require-hashes -r requirements-video.txt
COPY photocollab photocollab

ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# TrueNAS runs apps as this user. Change it with `user:` in the compose file.
USER 568:568
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"
CMD ["uvicorn", "photocollab.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
