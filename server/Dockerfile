FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
# Downloads (Chart.js, item database) come before the code, so Docker keeps them between updates.
COPY fetch_chartjs.py fetch_items.py ./
RUN mkdir -p vendor && python fetch_chartjs.py vendor && python fetch_items.py vendor
COPY app ./app
RUN cp vendor/chart.umd.min.js vendor/chart.js-LICENSE.md app/static/
ENV DB_PATH=/data/ah-ledger.sqlite3 ITEMDB_PATH=/srv/vendor/itemdb.json.gz
EXPOSE 8077
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8077"]
