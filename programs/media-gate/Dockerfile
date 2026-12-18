# The media gate: authorizes each paid media job before a private GPU
# worker sees it (media_gate.py). Python's standard library only.
#
#   docker build -t lp2-media-gate programs/media-gate
#
# It runs as uid 10002 and keeps its nonces and the hour's jobs in /state.
ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
FROM ${PYTHON_IMAGE}
RUN useradd --uid 10002 --user-group --home-dir /state --no-create-home --shell /usr/sbin/nologin media-gate \
    && mkdir /state && chown 10002:10002 /state && chmod 700 /state
COPY --chmod=644 media_gate.py /usr/local/lib/media_gate.py
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 LP2_MEDIA_STATE=/state
USER 10002:10002
ENTRYPOINT ["python3", "-I", "/usr/local/lib/media_gate.py"]
