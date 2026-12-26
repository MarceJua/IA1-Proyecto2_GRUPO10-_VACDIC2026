FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY auth.py calendar_client.py server.py ./

ENV PORT=8005
EXPOSE 8005
CMD ["python", "server.py"]
