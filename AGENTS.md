# RAG-Lernsystem

- Start: `./start.sh` (http://localhost:8501), Ende: `./stop.sh`
- Tests: `.venv/bin/python -m pytest -q` (offline, ohne GPU)
- Python 3.12 nötig: `.venv/bin/python3.12` zeigt auf das Python von uv, weil das System nur 3.14 hat.
- Code: `ragapp/`, Seiten: `ragapp/ui/pages/`, Menü: `ragapp/ui/_style.py` (`PAGE_REGISTRY` und Themengruppe)
- Podcast: `ragapp/podcast/`, siehe `docs/PODCAST.md`
- Neue Code-Dateien höchstens 500 Zeilen. Nutzerdaten in `data/` nie in Tests anfassen. Details: `CONTRIBUTING.md`
