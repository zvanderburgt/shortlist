FROM python:3.12-slim AS fetch
ARG TARGETARCH
RUN set -eu; case "$TARGETARCH" in \
      amd64) arch=x86_64; sha=ce7f935d57c42f85e579062da33705e99bd1f88dd174d2abd866db077e63d22c ;; \
      arm64) arch=aarch64; sha=191243322a421a9d6004051abae7258438566b726ac748d91a10c6aaf01bfeff ;; \
      *) echo "Codex requires linux/amd64 or linux/arm64"; exit 1 ;; esac; \
    file="codex-$arch-unknown-linux-musl"; \
    python -c "import urllib.request; urllib.request.urlretrieve('https://github.com/openai/codex/releases/download/rust-v0.177.4/$file.tar.gz','codex.tar.gz')"; \
    echo "$sha  codex.tar.gz" | sha256sum -c -; \
    tar xzf codex.tar.gz "$file"; mv "$file" /codex; chmod 755 /codex

FROM python:3.12-slim
COPY --from=fetch /codex /usr/local/bin/codex
# Git can check out these non-secret files as 0600 during a private upgrade.
COPY --chmod=0644 broker.py policy.toml /opt/
CMD ["python","-I","-B","/opt/broker.py"]
