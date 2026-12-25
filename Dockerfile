FROM python:3.13-slim

WORKDIR /app
COPY server.py prompts.py recovery_engine.py sample_data.py ./
COPY public ./public

ENV HOST=0.0.0.0
ENV PORT=8787
EXPOSE 8787

CMD ["python", "server.py"]
