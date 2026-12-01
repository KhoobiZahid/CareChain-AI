"""PubMedQA evaluation (reasoning-required setting: question + abstract context -> yes/no/maybe).

Data: https://github.com/pubmedqa/pubmedqa (MIT licence) -> data/ori_pqal.json (1000 expert-labelled).
Predictors:
  majority : always 'yes' (reference baseline; no model involved)
  llm      : the optional LLM configured via CARECHAIN_LLM_* (Ollama / OpenAI-compatible).
IMPORTANT: PubMedQA measures biomedical reasoning of the OPTIONAL LLM component only. The default CareChain
engine (curated knowledge base) is not a PubMedQA solver and is not evaluated by this script.
Usage: python eval/pubmedqa_eval.py --data eval/datasets/pubmedqa/data/ori_pqal.json --predictor majority [--limit 100]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
LABELS = ["yes", "no", "maybe"]


def predict_llm(item) -> str:
    from app.services import llm
    ctx = " ".join(item["CONTEXTS"])
    out = llm.complete("Answer the biomedical question using only the abstract. Reply with exactly one word: yes, no or maybe.",
                       f"Question: {item['QUESTION']}\nAbstract: {ctx}")
    m = re.search(r"\b(yes|no|maybe)\b", out.lower())
    return m.group(1) if m else "maybe"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--predictor", choices=["majority", "llm"], default="majority")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"))
    a = ap.parse_args()
    data = json.loads(Path(a.data).read_text())
    ids = sorted(data)[: a.limit or None]
    gold, pred = [], []
    for i in ids:
        gold.append(data[i]["final_decision"])
        pred.append("yes" if a.predictor == "majority" else predict_llm(data[i]))
    acc = sum(g == p for g, p in zip(gold, pred)) / len(gold)
    f1s = []
    for c in LABELS:
        tp = sum(g == c and p == c for g, p in zip(gold, pred))
        fp = sum(g != c and p == c for g, p in zip(gold, pred))
        fn = sum(g == c and p != c for g, p in zip(gold, pred))
        pr, rc = tp / max(1, tp + fp), tp / max(1, tp + fn)
        f1s.append(2 * pr * rc / max(1e-9, pr + rc))
    res = {"dataset": "PubMedQA PQA-L (ori_pqal.json)", "predictor": a.predictor, "n": len(gold), "label_distribution": dict(Counter(gold)),
           "accuracy": round(acc, 4), "macro_f1": round(sum(f1s) / 3, 4), "run_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    print(json.dumps(res, indent=1))
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / f"pubmedqa_{a.predictor}.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
