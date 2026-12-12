FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# 国内网络直连 pypi.org 常超时/403，改用阿里云 PyPI（单源）。
# 关键：不要用 --extra-index-url 加第二个源！pip 会并行查询所有源，只要其中
# 一个源对某个包返回 403/超时，整个安装就失败（不是"主源挂了才用备源"的
# 故障转移）。之前加清华源导致 403 就是这个原因，务必保持单源。
# 需要换源时只改 PIP_INDEX_URL 这一个值即可（阿里云临时限速时可切华为源）。
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_TRUSTED_HOST=mirrors.aliyun.com \
    PIP_DEFAULT_TIMEOUT=60 \
    PIP_RETRIES=5

WORKDIR /app

# 构建上下文为项目根目录（见 docker-compose.yml 的 context: .）
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && rm -rf /root/.cache/pip

COPY backend /app/backend
COPY scripts /app/scripts

EXPOSE 8000

# 启动命令由 docker-compose 覆盖；此处保留默认
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
