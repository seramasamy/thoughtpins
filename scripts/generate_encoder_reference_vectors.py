"""Regenerate tests/fixtures/encoder_reference_vectors.json from sentence-transformers.

The local encoder runs all-MiniLM-L6-v2 on ONNX Runtime. This records what the
reference implementation, sentence-transformers on PyTorch at the same pinned
revision, produces for a fixed set of texts, so a test can hold the ONNX path to
it without installing torch. Two texts are longer than the model's 256-token
limit, which pins truncation as well as the weights. Needs network and the
`ml` extra:

    python -m pip install -e ".[ml]"
    python scripts/generate_encoder_reference_vectors.py
"""

from __future__ import annotations

import json
import sys
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from thoughtpins.memory.embeddings import MODEL, REVISION  # noqa: E402

OUTPUT = ROOT / "tests" / "fixtures" / "encoder_reference_vectors.json"
TEXTS = [
    "Met Priya at the harbour cafe and planned the Northstar launch.",
    "coffee by the sea while discussing a rental agreement",
    "Café crème, naïve résumé — Zürich, Ångström.",
    "今天和朋友去公园散步，讨论了新的项目。",
    "Feeling 😊 after the run 🏃 — 10k in 52 minutes!",
    "a",
    " ".join(["The quarterly planning review covered the copper budget and the violet proposal."] * 22),
    " ".join(
        f"Paragraph {index}: walked to the harbour market, bought tide tables and argued about the lease."
        for index in range(60)
    ),
]


def main() -> int:
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(MODEL, revision=REVISION, device="cpu")
    vectors = model.encode(TEXTS, normalize_embeddings=True, convert_to_numpy=True)
    document = {
        "model": MODEL,
        "revision": REVISION,
        "max_seq_length": model.max_seq_length,
        "generated_with": {name: version(name) for name in ("sentence-transformers", "torch", "transformers")},
        "tokens": [len(model.tokenizer(text)["input_ids"]) for text in TEXTS],
        "texts": TEXTS,
        # float32 carries about 7 significant digits; 9 round-trip it exactly.
        "vectors": [[float(f"{value:.9g}") for value in vector] for vector in vectors],
    }
    OUTPUT.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {len(TEXTS)} reference vectors to {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
