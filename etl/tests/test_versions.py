"""Cross-file version alignment that no single Dependabot PR can guarantee.

The Prefect worker is built from etl/uv.lock; the Prefect server runs the
image pinned in docker-compose.yml. They must share the same minor version,
and Dependabot only bumps one file per PR: a patch bump of the lock passes,
a minor bump fails until the compose tag follows in the same branch (and
pre-release tags stay out).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "etl" / "uv.lock"
COMPOSE = ROOT / "docker-compose.yml"


def _locked(name: str) -> str:
    m = re.search(rf'\[\[package\]\]\nname = "{name}"\nversion = "([^"]+)"', LOCK.read_text())
    assert m, f"{name} absent de etl/uv.lock"
    return m.group(1)


def _compose_image(repo: str) -> str:
    m = re.search(rf"image:\s*{re.escape(repo)}:(\S+)", COMPOSE.read_text())
    assert m, f"image {repo} absente de docker-compose.yml"
    return m.group(1)


def _minor(version: str) -> str:
    return ".".join(version.split(".")[:2])


@pytest.mark.skipif(not COMPOSE.exists(), reason="docker-compose.yml non monté")
def test_prefect_server_image_matches_etl_lock():
    # Même version mineure exigée, pas le même correctif : client et serveur
    # Prefect sont compatibles au sein d'une mineure. Exiger l'égalité stricte
    # cassait chaque PR uv de Dependabot (3.9.0 → 3.9.6), qui ne peut pas
    # toucher docker-compose.yml dans la même PR.
    tag = _compose_image("prefecthq/prefect")
    assert not re.search(r"dev|rc|alpha|beta", tag), f"tag de pré-release : {tag}"
    m = re.fullmatch(r"(\d+\.\d+\.\d+)-python3\.12", tag)
    assert m, f"tag inattendu prefecthq/prefect:{tag} (attendu X.Y.Z-python3.12)"
    locked = _locked("prefect")
    assert _minor(m.group(1)) == _minor(locked), (
        f"docker-compose.yml épingle prefecthq/prefect:{tag} mais etl/uv.lock "
        f"verrouille prefect {locked} - aligner la version mineure du serveur"
    )
