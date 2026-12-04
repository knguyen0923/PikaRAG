import os
import re
import subprocess
from pathlib import Path

import chromadb
import pytest

from bot.main import _build_answerer
from rag.embed import SentenceTransformerEmbedder
from rag.store import ChromaIndex

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIRS = ["bot", "rag", "pipeline", "scripts", "eval", "damage_calc"]
_IMPORT_RE = re.compile(r"^\s*(import|from)\s+anthropic\b", re.MULTILINE)


def test_no_project_source_imports_the_anthropic_sdk():
    offenders = []
    for directory in SOURCE_DIRS:
        for path in (ROOT / directory).rglob("*.py"):
            if _IMPORT_RE.search(path.read_text()):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_requirements_do_not_pin_the_anthropic_sdk():
    requirements = (ROOT / "requirements.txt").read_text().lower()
    assert "anthropic" not in requirements


def test_answerer_needs_only_the_llm_host_not_any_api_key(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CHROMA_API_KEY", "CHROMA_SERVER_AUTHN_CREDENTIALS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_HOST", "100.64.0.1:11434")

    answerer = _build_answerer()

    assert answerer.model


class _TinyModel:
    def encode(self, texts):
        return [[0.0, 1.0, 2.0] for _ in texts]


def test_chroma_index_builds_and_queries_with_no_credentials_in_the_environment(monkeypatch):
    for name in list(os.environ):
        if "CHROMA" in name or "ANTHROPIC" in name:
            monkeypatch.delenv(name, raising=False)
    index = ChromaIndex(embedder=SentenceTransformerEmbedder(model=_TinyModel()), client=chromadb.Client())
    index.build([{
        "name": "Gyarados", "types": ["Water", "Flying"],
        "base_stats": {"hp": 95, "attack": 125, "defense": 79, "sp_attack": 60, "sp_defense": 100, "speed": 81},
        "abilities": ["Intimidate"], "learnset": ["Waterfall"],
    }])

    matches = index.query("How bulky is Gyarados?", n_results=1)

    assert matches[0]["id"].startswith("Gyarados")


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="needs a git checkout")
def test_git_history_has_no_tracked_env_file():
    tracked = subprocess.run(["git", "ls-files", ".env"], cwd=ROOT, capture_output=True, text=True).stdout
    assert tracked.strip() == ""
