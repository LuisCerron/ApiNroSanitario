FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY . /app
EXPOSE 5000
ENV PYTHONUNBUFFERED=1

# Use a non-root user for better security (optional)
RUN groupadd -r appgroup && useradd -r -g appgroup appuser || true

# Create sessions directory and ensure appuser can write to it
RUN mkdir -p /app/sessions && chown -R appuser:appgroup /app/sessions || true

# Switch to non-root user
USER appuser

CMD ["python", "api.py"]
