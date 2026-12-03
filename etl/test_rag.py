"""
Step 4: ask test questions against the RAG index and show the top matches with sources.

Run:
    .venv/Scripts/python etl/test_rag.py
    .venv/Scripts/python etl/test_rag.py "your own question"
"""
import os
import sys
import time
import warnings
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from net_retry import with_retry

warnings.filterwarnings("ignore", category=UserWarning)
sys.stdout.reconfigure(encoding="utf-8")
load_dotenv(Path(__file__).resolve().parent.parent / "backend" / ".env")

try:
    import agentplatform as _platform
    from agentplatform import rag
except ImportError:
    import vertexai as _platform
    from vertexai import rag

QUESTIONS = [
    "Senior citizen FD interest rate for 444 days",
    "Home loan interest rate for salaried borrower",
    "Foreclosure or prepayment charges on personal loan",
    "Which credit card is good for frequent travellers",
    "Car loan maximum tenure and margin",
    "Documents required for education loan",
]


def main():
    _platform.init(project=os.environ["GOOGLE_CLOUD_PROJECT"], location=os.getenv("RAG_LOCATION", "us-central1"), api_transport="rest")
    corpus = os.environ.get("RAG_CORPUS_NAME")
    if not corpus:
        sys.exit("RAG_CORPUS_NAME is empty in backend/.env. Run etl/build_rag_index.py first.")
    qs = sys.argv[1:] or QUESTIONS
    for q in qs:
        t0 = time.time()
        resp = with_retry(
            rag.retrieval_query,
            text=q,
            rag_resources=[rag.RagResource(rag_corpus=corpus)],
            rag_retrieval_config=rag.RagRetrievalConfig(top_k=3),
        )
        ms = int((time.time() - t0) * 1000)
        print(f"\n=== {q}   ({ms} ms)")
        for i, ctx in enumerate(resp.contexts.contexts, 1):
            text = ctx.text.strip().replace("\n", " ")
            print(f"  [{i}] score={getattr(ctx, 'score', 0):.3f}  {text[:330]}")


if __name__ == "__main__":
    main()
