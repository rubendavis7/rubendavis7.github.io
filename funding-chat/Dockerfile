FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Put facts.md in the /data volume. Pass ADMIN_PASSWORD and ANTHROPIC_API_KEY as environment settings.
ENV HOST=0.0.0.0 DATA_DIR=/data FACTS_FILE=/data/facts.md
VOLUME /data
EXPOSE 8000
CMD ["python", "app.py"]
