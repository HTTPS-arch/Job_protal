
FROM python:3.12-slim

# Install LibreOffice Writer and PDF conversion dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer \
    libreoffice-core \
    fonts-liberation \
    poppler-utils \
    zip \
    unzip \
    && rm -rf /var/lib/apt/lists/*

# Install DOCX test-generation dependency
RUN pip install --no-cache-dir python-docx

# Create a non-root sandbox user
RUN useradd --create-home --uid 10001 sandboxuser

WORKDIR /workspace

USER 10001:10001

# Keep the container alive for controlled test execution
CMD ["python", "-c", "import time; time.sleep(3600)"]
