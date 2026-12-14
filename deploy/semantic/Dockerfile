FROM lynnachen/radar-agent:0.3.0-arm64
USER root
# Replace the inherited flat package so tables and runtime modules have one identity.
RUN rm -rf /usr/local/lib/python3.12/site-packages/radar5
COPY src/radar5/ /usr/local/lib/python3.12/site-packages/radar5/
COPY --chown=radar:radar deploy/field-preflight/compat/connector.py /opt/radar/compat/connector.py
COPY --chown=radar:radar deploy/graph-site/compat/app.py deploy/graph-site/compat/review.py deploy/graph-site/compat/store.py /opt/radar/compat/
COPY --chown=radar:radar deploy/graph-site/compat/static/ /opt/radar/compat/static/
USER radar
LABEL org.opencontainers.image.version="0.6.1-arm64"
