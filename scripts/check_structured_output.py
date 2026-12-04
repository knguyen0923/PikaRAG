"""On-demand check: does Ollama's `format` parameter return clean, schema-
valid JSON from the live model? Not run in CI (no Ollama access).

Usage: LLM_HOST=<host>:11434 PYTHONPATH=. python scripts/check_structured_output.py [--think on|off|default] [--limit 10]
"""
import argparse
import json
import os
import time
from pathlib import Path

import requests

from rag.schema import AskAnswer
from rag.structured import extract_json_object

GOLDEN_SET_PATH = Path("data/eval/golden_set.json")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--think", choices=["on", "off", "default"], default="default")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--num-predict", type=int, default=2048)
    args = parser.parse_args()

    host = os.environ["LLM_HOST"]
    model = os.environ.get("LLM_MODEL", "qwen3.5:9b")
    golden = json.loads(GOLDEN_SET_PATH.read_text())[: args.limit]
    schema = AskAnswer.model_json_schema()

    clean = extracted = failed = 0
    latencies = []
    for entry in golden:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "Reply with a JSON object: answer, citations (list of strings), insufficient_context (bool)."},
                {"role": "user", "content": entry["question"]},
            ],
            "stream": False,
            "format": schema,
            "options": {"num_predict": args.num_predict},
        }
        if args.think != "default":
            payload["think"] = args.think == "on"
        start = time.monotonic()
        response = requests.post(f"http://{host}/api/chat", json=payload, timeout=float(os.environ.get("LLM_TIMEOUT", "90")))
        latencies.append(time.monotonic() - start)
        content = response.json()["message"]["content"]
        try:
            AskAnswer.model_validate(json.loads(content))
            clean += 1
        except ValueError:  # json.JSONDecodeError and pydantic.ValidationError are both ValueErrors
            extracted_obj = extract_json_object(content)
            if extracted_obj is not None:
                extracted += 1
            else:
                failed += 1
                print(f"UNPARSEABLE: {content[:200]!r}")

    latencies.sort()
    print(f"think={args.think} clean={clean} needs-extraction={extracted} unparseable={failed} "
          f"of {len(golden)}; p50={latencies[len(latencies)//2]:.1f}s max={latencies[-1]:.1f}s")


if __name__ == "__main__":
    main()
