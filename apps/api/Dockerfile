FROM python:3.12-slim

WORKDIR /workspace
COPY apps/api/requirements.txt /workspace/apps/api/requirements.txt
RUN pip install --no-cache-dir -r /workspace/apps/api/requirements.txt
COPY apps/api /workspace/apps/api
COPY data/twiggy_genie_v1 /workspace/data/twiggy_genie_v1

WORKDIR /workspace/apps/api
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
