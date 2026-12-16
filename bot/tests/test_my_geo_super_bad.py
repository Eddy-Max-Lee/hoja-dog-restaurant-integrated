from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import myGeo


def test_super_bad_pipeline_skips_unwritable_run_directory(monkeypatch, tmp_path):
    scraper_dir = tmp_path / "scraper"
    scraper_dir.mkdir()
    monkeypatch.setenv("HOJA_GOOGLE_REVIEWS_SCRAPER_DIR", str(scraper_dir))
    monkeypatch.setenv("HOJA_SUPER_BAD_ENABLED", "1")
    monkeypatch.setenv("HOJA_SUPER_BAD_RUNS_DIR", str(tmp_path / "runs"))

    def deny_output_directory_creation(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "mkdir", deny_output_directory_creation)
    called = []
    monkeypatch.setattr(myGeo.subprocess, "run", lambda *args, **kwargs: called.append(args))

    manager = myGeo.GeoManager.__new__(myGeo.GeoManager)

    assert manager._run_super_bad_pipeline("restaurant review target") is None
    assert called == []


def test_super_bad_pipeline_uses_user_specific_default_and_loads_results(monkeypatch, tmp_path):
    scraper_dir = tmp_path / "scraper"
    scraper_dir.mkdir()
    monkeypatch.setenv("HOJA_GOOGLE_REVIEWS_SCRAPER_DIR", str(scraper_dir))
    monkeypatch.setenv("HOJA_SUPER_BAD_ENABLED", "1")
    monkeypatch.delenv("HOJA_SUPER_BAD_RUNS_DIR", raising=False)

    captured = {}

    def run_pipeline(command, **kwargs):
        output_dir = Path(command[command.index("--output-dir") + 1])
        captured["output_dir"] = output_dir
        results_path = output_dir / "bad_super" / "results.json"
        results_path.parent.mkdir(parents=True, exist_ok=True)
        results_path.write_text(
            '{"summary": {"review_suspicion_score": 4}, "rows": [{"super_bad": true}]}',
            encoding="utf-8",
        )
        return myGeo.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(myGeo.subprocess, "run", run_pipeline)
    manager = myGeo.GeoManager.__new__(myGeo.GeoManager)

    payload = manager._run_super_bad_pipeline("restaurant review target")

    assert payload["summary"]["review_suspicion_score"] == 4
    assert captured["output_dir"].parent == Path(tempfile.gettempdir()) / f"hoja_super_bad_runs_{myGeo.os.getuid()}"
    assert captured["output_dir"].parent != Path(tempfile.gettempdir()) / "hoja_super_bad_runs"


def test_super_bad_pipeline_is_disabled_when_only_scraper_path_is_set(monkeypatch, tmp_path):
    scraper_dir = tmp_path / "scraper"
    scraper_dir.mkdir()
    monkeypatch.setenv("HOJA_GOOGLE_REVIEWS_SCRAPER_DIR", str(scraper_dir))
    monkeypatch.delenv("HOJA_SUPER_BAD_ENABLED", raising=False)
    called = []
    monkeypatch.setattr(myGeo.subprocess, "run", lambda *args, **kwargs: called.append(args))
    manager = myGeo.GeoManager.__new__(myGeo.GeoManager)

    assert manager._run_super_bad_pipeline("restaurant review target") is None
    assert called == []
