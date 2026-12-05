FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt fetch_chartjs.py ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN python fetch_chartjs.py app/static
ENV DB_PATH=/data/ah-ledger.sqlite3
EXPOSE 8077
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8077"]
