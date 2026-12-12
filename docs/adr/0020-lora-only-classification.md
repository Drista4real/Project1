# Use PhoBERT-base-v2 with LoRA for Model 1

## Context

The previous default in [ADR 0004](0004-three-tier-ai-and-modality-fallback.md)
used a LightGBM checkpoint with a floating PhoBERT revision. Clean checkouts
could fail to initialize when the resolved revision differed from the stored
metadata. The LoRA training workflow already records a pinned base revision.

## Decision

Use the same LoRA adapter for API and Streamlit classification. Keep Vietnamese
preprocessing, the six transaction categories, the 0.8 confidence threshold
and the shared runtime from [ADR 0008](0008-shared-ingestion-model-runtime.md).
Train and validate the adapter with the LoRA pipeline in Colab.

## Consequences

Old `CLASSIFIER_BACKEND` values have no effect. Install the inference dependencies,
the complete adapter and its pinned base cache following the
[Model 1 guide](../../backend/app/infrastructure/ai/classifier/README.md).
The adapter stays outside Git. If local inference is unavailable the existing
classification fallback and manual review remain available. Offline speech
recognition and receipt extraction keep their separate adapters.
