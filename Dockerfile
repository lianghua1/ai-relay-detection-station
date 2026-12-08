# 检测站 · 报告中心（只读示例报告浏览 / 内网部署）
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    REPORT_CENTER_STATION_ROOT=/app \
    REPORT_CENTER_HOST=0.0.0.0 \
    REPORT_CENTER_PORT=8790 \
    REPORT_CENTER_DATA_DIR=/tmp/report-center

COPY 报告中心/server.py /app/报告中心/server.py
COPY 报告中心/index.html /app/报告中心/index.html
COPY 报告库 /app/报告库

EXPOSE 8790

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8790/api/health', timeout=2)"

CMD ["python", "/app/报告中心/server.py", "--no-browser"]