# word-count: an example runner an operator can serve as an app of their
# own (word_count.py; programs/container/README.md, "Your own runners").
# Python's standard library only.
#
#   docker build -t lp2-word-count programs/container/word-count
#
# It runs as uid 10003, keeps nothing and holds no key.
ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
FROM ${PYTHON_IMAGE}
COPY word_count.py /usr/local/lib/word_count.py
RUN chmod 644 /usr/local/lib/word_count.py
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10003:10003
ENTRYPOINT ["python3", "-I", "/usr/local/lib/word_count.py"]
