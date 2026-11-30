from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from .analysis import aggregate_page_decisions, build_blank_decision, decide
from .config import Settings
from .directory import EntityDirectory
from .documents import DocumentError, DocumentReader, PreparedDocument, inspect_document
from .provider import BaselineProvider


def _accumulate_metrics(acc: dict[str, Any], step: dict[str, Any]) -> None:
    for key in ("input_tokens", "output_tokens", "reasoning_tokens", "pages_sent"):
        val = step.get(key)
        if type(val) is int and type(acc.get(key)) is int:
            acc[key] += val
        elif val is None and key in acc:
            acc[key] = None


def evaluate_prepared_document(
    prepared: PreparedDocument,
    provider: BaselineProvider | Any,
    directory: EntityDirectory | Any,
    *,
    on_analyzing: Callable[[], None] | None = None,
    on_checking: Callable[[], None] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run model + entity directory + decision engine on a prepared document (single or >3 pages)."""
    if prepared.signals.get("is_blank"):
        return build_blank_decision(prepared.signals), {
            "preprocess_ms": prepared.preprocess_ms,
            "model_called": False,
        }

    if on_analyzing:
        on_analyzing()

    if len(prepared.images) <= 3:
        raw, metrics = provider.analyze(prepared.images)
        if on_checking:
            on_checking()
        decision_started = time.monotonic()
        dir_lookup = directory.verify(raw, prepared.signals.get("qr_decode"))
        signals = {**prepared.signals, "directory_lookup": dir_lookup}
        decision = decide(raw, signals)
        return decision, {
            **metrics,
            "preprocess_ms": prepared.preprocess_ms,
            "decision_ms": round((time.monotonic() - decision_started) * 1000),
            "model_called": True,
        }

    per_page = prepared.signals.get("per_page") or []
    page_results: list[dict[str, Any]] = []
    agg_metrics: dict[str, Any] = {
        "model_ms": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "pages_sent": 0,
        "preprocess_ms": prepared.preprocess_ms,
        "model_called": False,
    }
    decision_started = time.monotonic()

    for idx, uri in enumerate(prepared.images):
        page_sig = dict(per_page[idx]) if idx < len(per_page) and isinstance(per_page[idx], dict) else {}
        if page_sig.get("is_blank"):
            page_results.append(build_blank_decision(page_sig))
            continue
        raw, step_metrics = provider.analyze([uri])
        agg_metrics["model_called"] = True
        agg_metrics["model_ms"] += int(step_metrics.get("model_ms") or 0)
        _accumulate_metrics(agg_metrics, step_metrics)
        page_qr = page_sig.get("qr_decode")
        dir_lookup = directory.verify(raw, page_qr)
        page_results.append(decide(raw, {**page_sig, "directory_lookup": dir_lookup}))

    if on_checking:
        on_checking()
    decision = aggregate_page_decisions(page_results)
    agg_metrics["decision_ms"] = round((time.monotonic() - decision_started) * 1000)
    return decision, agg_metrics


def analyze_sick_letter(
    image_path: str | Path,
    *,
    settings: Settings | None = None,
    provider: BaselineProvider | None = None,
    reader: DocumentReader | None = None,
    directory: EntityDirectory | None = None,
) -> dict[str, Any]:
    """Run the full Medika inspection pipeline on a local image/PDF path and return the decision payload."""
    path = Path(image_path)
    if not path.is_file():
        raise DocumentError("Berkas dokumen tidak ditemukan atau bukan file yang dapat dibaca.")
    active_settings = settings or Settings.load()
    data = path.read_bytes()
    document = inspect_document(data, active_settings)
    active_reader = reader or DocumentReader()
    prepared = active_reader.read(data, document)
    active_provider = provider or BaselineProvider(active_settings)
    active_directory = directory or EntityDirectory(active_settings)
    decision, metrics = evaluate_prepared_document(prepared, active_provider, active_directory)
    decision["metrics"] = metrics
    return decision


def check_sick_letter(
    image_path: str | Path,
    *,
    settings: Settings | None = None,
    provider: BaselineProvider | None = None,
    reader: DocumentReader | None = None,
    directory: EntityDirectory | None = None,
) -> bool:
    """Inspect a local image/PDF path and return a strict boolean pass/fail result.

    Raises DocumentError or ProviderError on file, network, or schema failures instead of returning False.
    """
    decision = analyze_sick_letter(
        image_path,
        settings=settings,
        provider=provider,
        reader=reader,
        directory=directory,
    )
    return bool(decision["passed"])
