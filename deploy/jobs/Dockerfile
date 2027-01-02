# The server that does long jobs in Quadrahelm's own browser (docs/long-jobs.md).
# Playwright's version is the image's: another one would not find its browser.
FROM mcr.microsoft.com/playwright/python:v1.66.1-noble
RUN pip install --no-cache-dir playwright==1.66.1
WORKDIR /app
COPY runtime ./runtime
# Not root, and nothing it runs can change the program.
USER pwuser
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "runtime.job_worker"]
