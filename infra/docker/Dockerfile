FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
RUN useradd --uid 10001 --no-create-home worker
USER 10001:10001
WORKDIR /work
CMD ["sleep", "infinity"]
