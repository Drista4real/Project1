"""Vietnamese text preprocessing shared by LoRA training and inference."""

from underthesea import word_tokenize


def preprocess_text(text: str) -> str:
    """Lowercase, normalize whitespace, and segment Vietnamese compound words."""
    if not isinstance(text, str):
        raise TypeError("Transaction text must be a string")
    normalized = " ".join(text.lower().split())
    if not normalized:
        raise ValueError("Transaction text must not be empty")
    segmented = word_tokenize(normalized, format="text")
    if not isinstance(segmented, str) or not segmented.strip():
        raise ValueError("Vietnamese segmentation returned no text")
    return segmented
