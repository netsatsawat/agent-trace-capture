# One image holds a separate virtualenv per tracing tool, so no tool's dependencies change another's.
# The base image is pinned by digest and every Python package by its exact version in lock/, so a rebuild installs
# the same packages that produced results/.
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN apt-get update && apt-get install -y --no-install-recommends openssl ca-certificates \
 && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir uv==0.12.1
COPY hosts.txt certs.sh /build/
RUN sh /build/certs.sh

ENV UV_NO_CACHE=1
COPY lock/ /build/lock/
RUN for f in /build/lock/*.txt; do v=$(basename "$f" .txt); \
      uv venv -q "/venv/$v" && uv pip sync -q --python "/venv/$v" "$f" || exit 1; done

# Trust the test CA in every certifi bundle too, since httpx and requests use certifi by default.
RUN for f in /venv/*/lib/python3.12/site-packages/certifi/cacert.pem; do cat /certs/ca.pem >> "$f"; done \
 && for v in /venv/*; do echo "$(basename "$v"): $(uv pip freeze -q --python "$v" | tr '\n' ' ')"; done \
    > /build/freeze.txt
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
WORKDIR /w/src
