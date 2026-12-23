# Stage 1: Build React + TypeScript + Vite SPA into src/cyelec/api/static/spa (zero Node at runtime)
FROM node:22-slim AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
RUN npm run build

# Stage 2: Build standalone zero-dep GNU LibreDWG `dwg2dxf` CLI binary (isolated subprocess only,
# zero Python library linking, SHA-256 verified upstream release tarball).
FROM python:3.12-slim-bookworm AS dwg-builder

ARG LIBREDWG_VER=0.13.3
ARG LIBREDWG_SHA256=83f1f6e78a744777a481ff4520e4cef3f8ac4b2c1c25671077ca12fe81e8816e

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        curl \
        xz-utils \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /tmp/dwg \
    && (curl -fsSL "https://github.com/LibreDWG/libredwg/releases/download/${LIBREDWG_VER}/libredwg-${LIBREDWG_VER}.tar.xz" \
            -o /tmp/dwg/libredwg.tar.xz \
        || curl -fsSL "https://ftp.gnu.org/gnu/libredwg/libredwg-${LIBREDWG_VER}.tar.xz" \
            -o /tmp/dwg/libredwg.tar.xz) \
    && echo "${LIBREDWG_SHA256}  /tmp/dwg/libredwg.tar.xz" | sha256sum -c - \
    && tar -xf /tmp/dwg/libredwg.tar.xz -C /tmp/dwg \
    && cd "/tmp/dwg/libredwg-${LIBREDWG_VER}" \
    && CFLAGS="-O2" ./configure --disable-bindings --disable-shared --enable-static --disable-write \
    && make -j"$(nproc)" -C src \
    && make -j"$(nproc)" -C programs dwg2dxf \
    && strip programs/dwg2dxf \
    && cp programs/dwg2dxf /usr/local/bin/dwg2dxf \
    && rm -rf /tmp/dwg

# Stage 2b: Pinned official Rust toolchain (reproducible, zero curl|sh supply-chain risk)
FROM rust:1.100-slim-bookworm AS rust-toolchain

# Stage 2c: Build native Rust cyelec_core PyO3 wheel (zero Rust/Cargo in final runtime image)
FROM python:3.12-slim-bookworm AS rust-builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir maturin

COPY --from=rust-toolchain /usr/local/cargo /usr/local/cargo
COPY --from=rust-toolchain /usr/local/rustup /usr/local/rustup

ENV RUSTUP_HOME="/usr/local/rustup" \
    CARGO_HOME="/usr/local/cargo" \
    PATH="/usr/local/cargo/bin:${PATH}"

WORKDIR /build
COPY crates/cyelec-core ./crates/cyelec-core
RUN maturin build --release -m crates/cyelec-core/cyelec-py/Cargo.toml -o /wheels

# Stage 3: Slim non-root EU Cloud Run runtime (DejaVu fonts + Rust cyelec_core + WeasyPrint + Tesseract + IFC + dwg2dxf)
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    QT_QPA_PLATFORM=offscreen \
    CYELEC_STANDARDS_DIR=/app/standards \
    PORT=8080

# Install DejaVu Latin+Greek TTF fonts, WeasyPrint Pango/Cairo libs & Apache-2.0 Tesseract EN+EL OCR
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        fonts-dejavu-core \
        libharfbuzz-subset0 \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libgdk-pixbuf-2.0-0 \
        libffi8 \
        tesseract-ocr \
        tesseract-ocr-eng \
        tesseract-ocr-ell \
    && rm -rf /var/lib/apt/lists/*

# Standalone isolated dwg2dxf CLI binary (libm/libc only, invoked via subprocess shell=False)
COPY --from=dwg-builder /usr/local/bin/dwg2dxf /usr/local/bin/dwg2dxf
# Native Rust cyelec_core wheel (MIT/Apache-2.0 only, zero AGPL)
COPY --from=rust-builder /wheels /tmp/wheels

# Create stateless non-root user
RUN groupadd --gid 10001 cyelec \
    && useradd --uid 10001 --gid cyelec --shell /usr/sbin/nologin --create-home cyelec

WORKDIR /app

COPY pyproject.toml README.md ./
COPY standards ./standards
COPY src ./src
# Copy fresh React+Vite SPA build from Node builder stage (zero Node/npm in runtime container)
COPY --from=frontend-builder /build/src/cyelec/api/static/spa ./src/cyelec/api/static/spa

# Install FastAPI + Rust cyelec_core + GCP Firestore/GCS + IFC BIM + WeasyPrint PDF + Apache-2.0 google-genai (zero AGPLv3)
# Keep /app root-owned read-only so runtime user 'cyelec' can never tamper with code or templates.
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir /tmp/wheels/cyelec_core-*.whl ".[api,gcp,bim,render,agent]" \
    && rm -rf /tmp/wheels \
    && python -m compileall -q -j 0 "$(python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')" \
    && chmod -R a-w /app

# Cold-start: bytecode is precompiled above (root-owned, read-only for the runtime user), so
# disable further .pyc writes only AFTER pip install + compileall.
ENV PYTHONDONTWRITEBYTECODE=1

USER cyelec

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python3 -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/health', timeout=3)" || exit 1

ENTRYPOINT ["cyelec"]
CMD ["serve", "--host", "0.0.0.0"]
