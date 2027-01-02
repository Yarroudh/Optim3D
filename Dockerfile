# syntax=docker/dockerfile:1
FROM mambaorg/micromamba:2.3.2 AS builder
USER root
WORKDIR /src
COPY environment.yml .
RUN micromamba create -y -p /opt/optim3d -f environment.yml && micromamba clean -a -y
COPY pyproject.toml LICENSE ./
COPY docs/pypi.md ./docs/
COPY optim3d ./optim3d
RUN /opt/optim3d/bin/python -m pip install --no-cache-dir '.[osm]' && /opt/optim3d/bin/optim3d --help

# The upstream release is a saved amd64 Docker image, not a registry tag.
FROM python:3.12-slim-bookworm AS geoflow
ARG TARGETARCH
RUN test "$TARGETARCH" = amd64 || (echo "Build with --platform linux/amd64 for GeoFlow" >&2; exit 1)
COPY optim3d/_geoflow_image.py /tmp/
RUN python /tmp/_geoflow_image.py
ADD https://raw.githubusercontent.com/geoflow3d/geoflow-bundle/2022.06.17/LICENSE /geo/usr/local/share/geoflow/LICENSE
RUN chmod 644 /geo/usr/local/share/geoflow/LICENSE

FROM rust:1-slim-bookworm AS facet
WORKDIR /src
COPY engine/Cargo.toml engine/Cargo.lock ./
COPY engine/src ./src
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/target \
    cargo build --locked --release && cp target/release/optim3d-facet /usr/local/bin/

FROM debian:bookworm-slim
# Keep the release's musl dependencies separate from glibc and the Conda libraries.
COPY --from=geoflow /geo/lib/ /opt/geoflow/lib/
COPY --from=geoflow /geo/usr/lib/ /opt/geoflow/usr/lib/
COPY --from=geoflow /geo/usr/local/ /usr/local/
RUN ln -s /opt/geoflow/lib/ld-musl-x86_64.so.1 /lib/ld-musl-x86_64.so.1 && \
    echo '/opt/geoflow/lib:/opt/geoflow/usr/lib:/usr/local/lib' > /etc/ld-musl-x86_64.path && \
    geof --list-plugins 2>&1 | grep -q building-reconstruction
COPY --from=builder /opt/optim3d /opt/optim3d
COPY --from=facet /usr/local/bin/optim3d-facet /usr/local/bin/
COPY LICENSE COPYING /usr/local/share/optim3d/
ENV PATH="/opt/optim3d/bin:${PATH}" OPTIM3D_BUNDLED_GEOFLOW=1 HOME=/tmp \
    PROJ_DATA=/opt/optim3d/share/proj
LABEL org.opencontainers.image.source="https://github.com/Yarroudh/Optim3D" \
      org.opencontainers.image.title="Optim3D" \
      org.opencontainers.image.description="Building reconstruction with Entwine, PDAL, Facet and GeoFlow"
WORKDIR /data
RUN optim3d doctor && optim3d doctor --engine geoflow-docker
ENTRYPOINT ["optim3d"]
CMD ["--help"]
