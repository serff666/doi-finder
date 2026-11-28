"""Filing a PDF the user downloaded by hand (/api/attach).

With a workspace in the request it lands where a download of that page would have put it:
workspace / collection / structure sub-folder, recorded in the one index at the workspace root.
Without one (the old form) it goes straight into `dir`."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import downloader  # noqa: E402
import server  # noqa: E402
import sources  # noqa: E402

META = {"title": "Light-driven radical cyclization", "year": "2021", "first_author": "Wang",
        "journal": "Org. Lett.", "volume": "23", "issue": "4"}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    pdf = tmp_path / "from-browser.pdf"
    pdf.write_bytes(b"%PDF-1.4\n" + b"x" * 4000)
    monkeypatch.setattr(server, "load_settings", lambda: {"download_dir": str(ws), "email": "",
                                                          "template": "{year}_{first_author}_{title}"})
    monkeypatch.setattr(sources, "work_meta", lambda doi, email="": dict(META))
    monkeypatch.setattr(server, "save_last", lambda *a, **k: None)
    h = server.Handler.__new__(server.Handler)
    return h, ws, pdf


def test_filed_like_a_download_of_that_page(env):
    h, ws, pdf = env
    r = h._attach({"doi": "10.1021/acs.orglett.1c00001", "path": str(pdf),
                   "workspace": str(ws), "collection": "ResearchGate", "structure": "year"})
    assert r["status"] == "downloaded", r
    folder = ws / "ResearchGate" / "2021"
    files = [f for f in os.listdir(folder) if f.endswith(".pdf")]
    assert len(files) == 1 and files[0].startswith("2021_Wang")
    index = json.loads((ws / downloader.INDEX_NAME).read_text(encoding="utf-8"))
    assert index["10.1021/acs.orglett.1c00001"]["file"] == "ResearchGate/2021/" + files[0]
    assert not (folder / downloader.INDEX_NAME).exists()          # one index, at the workspace root


def test_same_file_twice_is_not_copied_again(env):
    h, ws, pdf = env
    body = {"doi": "10.1021/acs.orglett.1c00001", "path": str(pdf),
            "workspace": str(ws), "collection": "ResearchGate", "structure": "year"}
    h._attach(dict(body))
    again = h._attach(dict(body))
    assert again["status"] == "exists"
    assert len([f for f in os.listdir(ws / "ResearchGate" / "2021") if f.endswith(".pdf")]) == 1


def test_old_form_files_straight_into_dir(env):
    h, ws, pdf = env
    r = h._attach({"doi": "10.1021/acs.orglett.1c00002", "path": str(pdf), "dir": str(ws)})
    assert r["status"] == "downloaded", r
    assert (ws / r["file"]).is_file()
    assert "10.1021/acs.orglett.1c00002" in json.loads((ws / downloader.INDEX_NAME).read_text(encoding="utf-8"))


def test_workspace_outside_the_allowed_folders_is_refused(env, tmp_path):
    h, ws, pdf = env
    other = tmp_path / "elsewhere"
    other.mkdir()
    r = h._attach({"doi": "10.1021/acs.orglett.1c00003", "path": str(pdf),
                   "workspace": str(other), "collection": "x", "structure": "flat"})
    assert "error" in r and not any(other.iterdir())
