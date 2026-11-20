FROM python:3.11-slim

# Install system dependencies (FFmpeg and GLib for headless OpenCV)
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg libglib2.0-0 && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Upgrade pip and install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy project files
COPY . .

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV PORT=8080

EXPOSE 8080

CMD ["python", "main.py"]
