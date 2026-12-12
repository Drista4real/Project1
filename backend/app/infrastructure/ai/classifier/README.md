# Model 1: Vietnamese transaction classification

## PhoBERT-base-v2 with LoRA

The standalone Streamlit demo (`frontend/app.py`) uses the same model as the API
and loads the classifier directly. It does not need an API server. From the
repository root, using the prepared Python environment:

```powershell
python -m pip install -r frontend/requirements-demo.txt
python -m streamlit run frontend/app.py
```

## Setup after cloning

Copy a complete `classifier_lora/` directory from a trusted training run or
[train an adapter on Colab](../../../../../docs/COLAB_SETUP.md). The adapter is
ignored by Git. The preparation script below only downloads the base model.
The default device is CPU. To change the device, edit `backend/.env`.

```dotenv
CLASSIFIER_DEVICE=cpu
```

Default paths are `weights/checkpoints/classifier_lora/` for the full adapter
folder and `weights/cache/phobert-lora/` for the base-model cache. Override with
absolute `CLASSIFIER_LORA_DIR` and `CLASSIFIER_LORA_CACHE_DIR` if needed.
The approved run is `20261018T090941Z_baf75057`, best epoch 9 of 10,
dataset `dataset_02f0e7a1e54a4973ef079e01`. Its test Macro F1 is 0.898825;
the 200-example synthetic development evaluation has 193 correct predictions.
These measurements do not establish real-world accuracy.

Using the Python environment that will run the API, from the repository root:

```powershell
python -m pip install -r backend/requirements.txt -r backend/requirements-lora-inference.txt
python backend/scripts/prepare_lora_model.py
python backend/scripts/prepare_lora_model.py --local-files-only
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Preparation downloads the exact base revision pinned in `lora_config.json`,
then reloads the adapter and verifies a prediction offline. It does not train.
It prints the configured device, revision, category, confidence and one warmed
prediction timing. API inference always uses `local_files_only=True` and loads
one classifier per process. FastAPI warms it at startup by default. Check
`/ready/ai` for local classifier readiness and restart after changing paths.

Amount extraction, income and transfer handling, confidence routing and
editable drafts retain their existing flow. Low-confidence predictions may call Gemini when configured;
review is still required for inaccurate high-confidence suggestions.

Remove obsolete `CLASSIFIER_BACKEND` entries when convenient. They are ignored.
If LoRA cannot load, the parser logs the error and keeps the existing cloud,
rule and manual-review fallback paths.

The trained `adapter_model.safetensors` alone is insufficient: preserve the
adapter configuration, saved tokenizer, `lora_config.json` and pinned base cache.
Keep `metrics.json`, `training_config.json` and the data manifest for provenance.

The adapter inherits `ITransactionClassifier` and preserves
`classify(text) -> ClassificationResult` for existing application use cases.
`predict(text)` returns a dictionary with `category`, `confidence` and `source`.
`source` is `LOCAL` at confidence >= 0.8 and `CLOUD_FALLBACK` otherwise.
The classifier itself makes no cloud requests.
