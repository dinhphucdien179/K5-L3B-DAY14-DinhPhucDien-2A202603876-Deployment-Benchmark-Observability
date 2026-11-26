# ============================================================
# Production image — multi-stage (tiêu chí 1)
#   Stage builder : cài dependencies vào venv /opt/venv
#   Stage runtime : chỉ copy venv + code → không có pip cache, công cụ build, file thừa
# ============================================================

# ── Stage 1: builder ─────────────────────────────────────────
FROM python:3.11-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# requirements.txt copy TRƯỚC code → sửa code không làm mất cache của layer cài thư viện
COPY requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install -r /tmp/requirements.txt \
 && /opt/venv/bin/pip uninstall -y pip setuptools

# ── Stage 2: runtime ─────────────────────────────────────────
FROM python:3.11-slim AS runtime

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

# User hệ thống không phải root, không có home, không có shell đăng nhập
RUN groupadd --system app \
 && useradd --system --gid app --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin app

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
# Code thuộc root, user app chỉ đọc được → process có bị chiếm quyền cũng không sửa được code
COPY app/ ./app/
COPY utils/ ./utils/

USER app
EXPOSE 8000

# python:3.11-slim không có curl → kiểm /health bằng thư viện chuẩn của Python
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8000'), timeout=2)"]

# `exec` → uvicorn thay chỗ sh và là PID 1, nhận thẳng SIGTERM khi `docker stop` / platform tắt container.
# Port theo biến PORT do platform cấp (mặc định 8000). Log request đã có ở middleware JSON
# nên tắt access log dạng text của uvicorn.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 2 --no-access-log"]
