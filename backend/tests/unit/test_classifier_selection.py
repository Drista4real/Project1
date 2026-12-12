"""Verify offline LoRA loading, cache reuse and graceful failure."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.infrastructure.ai.classifier import runtime as parser
from app.infrastructure.config.settings import Settings


@pytest.fixture(autouse=True)
def clear_classifier_cache():
    """Isolate the process-wide classifier cache between selection checks."""
    parser._load_local_classifier.cache_clear()
    yield
    parser._load_local_classifier.cache_clear()


def test_lora_selection_is_offline_and_reused(monkeypatch, tmp_path):
    """Requests reuse one adapter with the configured device and paths."""
    settings = SimpleNamespace(
        classifier_cpu_threads=None,
        classifier_lora_merge=True,
        classifier_device="cpu",
        classifier_lora_dir=tmp_path / "adapter",
        classifier_lora_cache_dir=tmp_path / "cache",
    )
    loader = Mock(return_value=object())
    monkeypatch.setattr(parser, "get_settings", lambda: settings)
    monkeypatch.setitem(
        sys.modules,
        "app.infrastructure.ai.classifier.lora",
        SimpleNamespace(LoRAClassifier=loader),
    )
    assert parser.local_classifier() is parser.local_classifier()
    loader.assert_called_once_with(
        settings.classifier_lora_dir,
        device="cpu",
        cache_dir=settings.classifier_lora_cache_dir,
        local_files_only=True,
        merge_adapter=True,
    )


@pytest.mark.parametrize("previous_backend", [None, "lightgbm"])
def test_fresh_and_upgraded_installs_load_lora(monkeypatch, previous_backend):
    """Neither a fresh checkout nor an old .env should load the retired model."""
    if previous_backend is None:
        monkeypatch.delenv("CLASSIFIER_BACKEND", raising=False)
    else:
        monkeypatch.setenv("CLASSIFIER_BACKEND", previous_backend)
    settings = Settings(_env_file=None)
    monkeypatch.setattr(parser, "get_settings", lambda: settings)
    loader = Mock(return_value=object())
    monkeypatch.setitem(
        sys.modules,
        "app.infrastructure.ai.classifier.lora",
        SimpleNamespace(LoRAClassifier=loader),
    )
    runtime = parser.local_classifier()
    assert runtime is not None and runtime.classifier is loader.return_value


def test_missing_lora_retains_review_fallback(monkeypatch, tmp_path, caplog):
    """A missing cache does not break transaction parsing or substitute a model."""
    settings = SimpleNamespace(
        classifier_cpu_threads=None,
        classifier_lora_merge=True,
        classifier_device="cpu",
        classifier_lora_dir=tmp_path,
        classifier_lora_cache_dir=tmp_path,
    )
    monkeypatch.setattr(parser, "get_settings", lambda: settings)
    monkeypatch.setitem(
        sys.modules,
        "app.infrastructure.ai.classifier.lora",
        SimpleNamespace(LoRAClassifier=Mock(side_effect=OSError("missing cache"))),
    )
    assert parser.local_classifier() is None
    assert "lora unavailable" in caplog.text
