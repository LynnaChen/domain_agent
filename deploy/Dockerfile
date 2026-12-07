FROM python:3.12.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/radar
COPY dist/radar_demo5-0.2.0-py3-none-any.whl /tmp/
COPY constraints.txt /tmp/constraints.txt
RUN python -m pip install --no-cache-dir -c /tmp/constraints.txt /tmp/radar_demo5-0.2.0-py3-none-any.whl \
    && python -m pip check \
    && rm /tmp/radar_demo5-0.2.0-py3-none-any.whl /tmp/constraints.txt \
    && useradd --uid 10005 --create-home radar \
    && install -d -o radar -g radar /data
USER radar
EXPOSE 8765
HEALTHCHECK --interval=10s --timeout=5s --start-period=60s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=3)"
CMD ["python","-m","uvicorn","radar5.business_api:application","--factory","--host","0.0.0.0","--port","8765","--workers","1","--no-access-log"]
