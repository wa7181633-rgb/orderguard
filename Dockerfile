FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN python evals/run_evals.py

EXPOSE 7860
CMD ["uvicorn", "orderguard.app:app", "--host", "0.0.0.0", "--port", "7860"]
