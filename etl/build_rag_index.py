"""
Step 3: load the BoB chunks into Vertex AI RAG Engine (embeddings + vector search, managed by Google).

What it does:
 1. Writes each chunk to a small text file with a source header (URL, page, section, type, date).
 2. Uploads the files to a Cloud Storage bucket (created if missing).
 3. Creates (or reuses) a RAG corpus that embeds text with a Google embedding model.
 4. Imports the files. Chunk size is set larger than any of our files, so RAG Engine keeps
    OUR chunk boundaries (tables stay whole, headers repeat).
 5. Saves the corpus name into backend/.env (RAG_CORPUS_NAME) for the voice agent to use.

Prerequisites: `gcloud auth application-default login` done, project set in backend/.env.
Run:
    .venv/Scripts/python etl/build_rag_index.py
Re-running reuses the bucket and corpus; use --fresh to delete and rebuild the corpus.
"""
import argparse
import json
import os
import re
import sys
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from net_retry import with_retry  # noqa: E402

warnings.filterwarnings("ignore", category=UserWarning)

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / "backend" / ".env"
CHUNKS = ROOT / "knowledge_base" / "bob" / "chunks.jsonl"
FILES_DIR = ROOT / "knowledge_base" / "bob" / "rag_files"
CORPUS_DISPLAY = "bob-public-products"
EMBED_MODEL = os.getenv("EMBED_MODEL", "publishers/google/models/text-embedding-005")

load_dotenv(ENV)
PROJECT = os.environ["GOOGLE_CLOUD_PROJECT"]
RAG_LOCATION = os.getenv("RAG_LOCATION", "us-central1")
BUCKET = os.getenv("KB_BUCKET", f"{PROJECT}-kb")

try:  # newer package name
    import agentplatform as _platform
    from agentplatform import rag
except ImportError:  # older SDKs
    import vertexai as _platform
    from vertexai import rag
from google.cloud import storage


def write_files() -> list[Path]:
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    for old in FILES_DIR.glob("*.txt"):
        old.unlink()
    paths = []
    for line in CHUNKS.read_text(encoding="utf-8").splitlines():
        c = json.loads(line)
        header = (
            f"Source: {c['source_url']}\n"
            f"Bank: {c['bank']} | Type: {c['doc_type']} | Updated on website as of: {c['fetched_on']}\n"
        )
        p = FILES_DIR / f"{c['doc_type']}__{c['id']}.txt"
        p.write_text(header + c["text"] + "\n", encoding="utf-8")
        paths.append(p)
    return paths


def upload(paths: list[Path]) -> str:
    client = storage.Client(project=PROJECT)
    bucket = client.lookup_bucket(BUCKET)
    if bucket is None:
        print(f"creating bucket gs://{BUCKET} in {RAG_LOCATION}")
        bucket = client.create_bucket(BUCKET, location=RAG_LOCATION)
    prefix = "bob/"
    from google.api_core.exceptions import NotFound
    for blob in list(client.list_blobs(BUCKET, prefix=prefix)):  # replace old copies
        try:
            blob.delete()
        except NotFound:
            pass

    def put(p: Path):
        bucket.blob(prefix + p.name).upload_from_filename(str(p), content_type="text/plain")

    with ThreadPoolExecutor(max_workers=16) as ex:
        list(ex.map(put, paths))
    print(f"uploaded {len(paths)} files to gs://{BUCKET}/{prefix}")
    return f"gs://{BUCKET}/{prefix}"


def get_or_create_corpus(fresh: bool, display: str = CORPUS_DISPLAY):
    for c in rag.list_corpora():
        if c.display_name == display:
            if fresh:
                print(f"deleting old corpus {c.name}")
                rag.delete_corpus(name=c.name)
            else:
                print(f"reusing corpus {c.name}")
                return c, False
    corpus = rag.create_corpus(
        display_name=display,
        description="Bank of Baroda public product, rate and FAQ pages (prototype; public data only).",
        backend_config=rag.RagVectorDbConfig(
            rag_embedding_model_config=rag.RagEmbeddingModelConfig(
                vertex_prediction_endpoint=rag.VertexPredictionEndpoint(publisher_model=EMBED_MODEL)
            )
        ),
    )
    print(f"created corpus {corpus.name} (embeddings: {EMBED_MODEL})")
    return corpus, True


def save_env(corpus_name: str):
    text = ENV.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^RAG_CORPUS_NAME=.*$", f"RAG_CORPUS_NAME={corpus_name}", text)
    ENV.write_text(text, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true", help="delete and rebuild the corpus")
    ap.add_argument("--name", default=CORPUS_DISPLAY,
                    help="corpus display name; a new name (e.g. bob-public-products-v3) builds next to the "
                         "live one, and backend/.env switches to it only after the import finishes")
    ap.add_argument("--resume", action="store_true",
                    help="files are already in Cloud Storage: skip writing/uploading and just finish the import")
    args = ap.parse_args()

    _platform.init(project=PROJECT, location=RAG_LOCATION, api_transport="rest")
    if args.resume:
        paths = sorted(FILES_DIR.glob("*.txt"))
        gcs_prefix = f"gs://{BUCKET}/bob/"
        print(f"resuming: {len(paths)} chunk files already in {gcs_prefix}")
    else:
        paths = write_files()
        print(f"prepared {len(paths)} chunk files")
        gcs_prefix = upload(paths)
    corpus, _ = get_or_create_corpus(args.fresh, args.name)
    print("importing into RAG Engine (embedding ~8,300 chunks; can take 15-30 minutes)...")
    # Re-running an import skips files already imported, so a few rounds fill any gaps
    # left by rate limits or network resets.
    import time
    for round_no in range(1, 13):
        try:
            resp = with_retry(
                rag.import_files,
                corpus.name,
                paths=[gcs_prefix],
                transformation_config=rag.TransformationConfig(
                    chunking_config=rag.ChunkingConfig(chunk_size=1024, chunk_overlap=0)
                ),
                max_embedding_requests_per_min=300,
                timeout=3600,  # ~8,000 chunks take longer than the 10-minute default
            )
            failed = getattr(resp, "failed_rag_files_count", 0)
            print(f"round {round_no}: imported {resp.imported_rag_files_count}, "
                  f"skipped {getattr(resp, 'skipped_rag_files_count', 0)}, failed {failed}")
            if not failed:
                break
        except Exception as e:  # the import may still be running server-side; wait, then the next round checks
            print(f"round {round_no}: {type(e).__name__}: {str(e)[:120]}; waiting 2 min")
            time.sleep(120)
    # Remove error records left by failed attempts, then report the final state.
    files = with_retry(lambda: list(rag.list_files(corpus.name, page_size=1000)))
    for f in files:
        if getattr(getattr(f, "file_status", None), "state", None) == 2:
            try:
                time.sleep(1.2)  # stay under the per-minute RAG API quota
                with_retry(rag.delete_file, name=f.name)
            except Exception as e:
                if "does not exist" not in str(e):
                    raise
    active = [f for f in with_retry(lambda: list(rag.list_files(corpus.name, page_size=1000)))
              if getattr(getattr(f, "file_status", None), "state", None) == 1]
    print(f"active chunks in corpus: {len(active)} of {len(paths)}")
    if len(active) >= len(paths):
        save_env(corpus.name)
        print(f"switched RAG_CORPUS_NAME in {ENV} to {corpus.name} (restart the server to use it)")
    else:
        print("NOT switching: import incomplete. Re-run the same command to fill the gaps.")


if __name__ == "__main__":
    sys.exit(main())
