"""Compare local LLMs on *your* data: category accuracy, extraction accuracy and latency.

    python -m app.tools.eval_llm                         # models from llm.eval_models
    python -m app.tools.eval_llm --models qwen3:1.7b phi4-mini --file tests/fixtures/llm_eval.yaml

Models must be pulled in Ollama first (`docker compose exec ollama ollama pull <model>`).
"""
from __future__ import annotations

import argparse
import statistics
from datetime import datetime, timezone
from pathlib import Path

import yaml

from app.core.config import get_settings
from app.llm.client import LlmClient, LlmError
from app.llm.tasks import llm_classify, llm_extract
from app.parsing.types import NormalizedEmail


def main() -> None:
    st = get_settings()
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=st.llm.eval_models or [st.llm.model])
    ap.add_argument("--file", default=str(Path(__file__).resolve().parents[2] / "tests/fixtures/llm_eval.yaml"))
    args = ap.parse_args()
    data = yaml.safe_load(Path(args.file).read_text(encoding="utf-8"))
    cats = yaml.safe_load(st.path(st.categorization.categories_file).read_text(encoding="utf-8"))["categories"]
    categories = [(c["name"], c.get("hints", [])) for c in cats]

    print(f"{'model':38} {'cat acc':>8} {'extract':>8} {'p50 s':>7} {'p95 s':>7} {'errors':>6}")
    for model in args.models:
        client = LlmClient(st.llm, model=model)
        ok_cat = ok_ext = errors = 0
        lat: list[float] = []
        for case in data.get("classification", []):
            try:
                res = llm_classify(client, categories, case["text"])
                lat.append(res.latency)
                got = res.category if res.category and res.confidence >= st.categorization.llm.min_confidence else "Unassigned"
                ok_cat += got == case["category"]
            except LlmError:
                errors += 1
        for case in data.get("extraction", []):
            email = NormalizedEmail("eval", None, None, case["from"], None, None, case["subject"],
                                    datetime.now(timezone.utc), case["body"], "")
            try:
                t0 = datetime.now()
                txn = llm_extract(client, email, None, st.app.timezone, True)
                lat.append((datetime.now() - t0).total_seconds())
                exp = case["expect"]
                ok_ext += bool(txn) and all(
                    (float(getattr(txn, k)) == v if k == "amount" else getattr(txn, k) == v) for k, v in exp.items())
            except LlmError:
                errors += 1
        client.close()
        n_cat, n_ext = len(data.get("classification", [])), len(data.get("extraction", []))
        lat.sort()
        p50 = statistics.median(lat) if lat else float("nan")
        p95 = lat[int(len(lat) * 0.95) - 1] if lat else float("nan")
        print(f"{model:38} {ok_cat / max(n_cat, 1):8.0%} {ok_ext / max(n_ext, 1):8.0%} {p50:7.2f} {p95:7.2f} {errors:6}")


if __name__ == "__main__":
    main()
