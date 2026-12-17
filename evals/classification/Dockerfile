FROM python:3.13.6-slim
WORKDIR /opt/poc
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt
ARG PROFILE=demo
COPY requirements-e5.txt requirements-platform.txt ./
RUN case "$PROFILE" in \
    demo) ;; \
    license) python -m pip install --no-cache-dir --only-binary=:all: -r requirements-e5.txt ;; \
    platform) python -m pip install --no-cache-dir --only-binary=:all: --index-url https://download.pytorch.org/whl/cpu --no-deps torch==2.13.0+cpu && \
              python -m pip install --no-cache-dir --only-binary=:all: -r requirements-platform.txt ;; \
    *) echo "Use PROFILE=demo, license or platform" >&2; exit 2 ;; \
    esac && python -m pip check
ARG FETCH_MODELS=0
COPY __init__.py __main__.py checkpoints.py checkpoints.json evals/classification/
RUN case "$PROFILE:$FETCH_MODELS" in \
    *:0) ;; \
    license:1|platform:1) python -m evals.classification models /opt/models --profile "$PROFILE" --download ;; \
    *) echo "FETCH_MODELS=1 requires PROFILE=license or platform" >&2; exit 2 ;; \
    esac
COPY . evals/classification/
ENV HOME=/tmp
USER 10001:10001
ENTRYPOINT ["python","-m","evals.classification"]
CMD ["demo"]
