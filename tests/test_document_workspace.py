import json
import sys

import pytest

import quote_engine
import scope_of_work


@pytest.mark.parametrize("command", [quote_engine, scope_of_work])
def test_document_paths_stay_in_workspace(tmp_path, monkeypatch, command):
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.chdir(root)
    source = root / "report.json"
    source.write_text(json.dumps({"domain": "example.org", "score": 80, "defects": []}))
    target = root / "drafts" / "preview.html"
    monkeypatch.setattr(sys, "argv", [command.__name__, str(source), "-o", str(target)])
    command.main()
    assert "example.org" in target.read_text()
    outside = tmp_path / "outside.html"
    (root / "linked").symlink_to(tmp_path, target_is_directory=True)
    for path in (outside, root / "linked" / outside.name):
        monkeypatch.setattr(sys, "argv", [command.__name__, str(source), "-o", str(path)])
        with pytest.raises(ValueError, match="workspace"):
            command.main()
        assert not outside.exists()
    source.write_text(json.dumps({"domain": "folder/name", "defects": []}))
    monkeypatch.setattr(sys, "argv", [command.__name__, str(source)])
    with pytest.raises(ValueError, match="identifier"):
        command.main()
