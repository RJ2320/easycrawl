import json
import pytest
from crawl.project import Project, PROJECT_FORMAT_VERSION


def test_legacy_open_snapshot_and_exact_backup_on_save(tmp_path):
    data=Project(rows=[['Role','','Name']]).to_dict()
    data.pop('project_format_version');data.pop('layout_version')
    path=tmp_path/'sample.crawl.json'
    original=json.dumps(data).encode()
    path.write_bytes(original)
    p=Project.load(str(path))
    assert path.read_bytes()==original
    assert p.snapshots[-1]['name']=='Before compatibility update'
    p.save(str(path))
    backups=list((tmp_path/'Compatibility backups').iterdir())
    assert len(backups)==1 and backups[0].read_bytes()==original
    reopened=Project.load(str(path))
    assert len(reopened.snapshots)==1
    reopened.save(str(path))
    assert len(list((tmp_path/'Compatibility backups').iterdir()))==1


def test_newer_projects_are_rejected_without_writing(tmp_path):
    path=tmp_path/'future.crawl.json'
    data=Project().to_dict();data['project_format_version']=PROJECT_FORMAT_VERSION+1
    original=json.dumps(data);path.write_text(original)
    with pytest.raises(ValueError,match='newer EasyCrawl'):
        Project.load(str(path))
    assert path.read_text()==original


def test_atomic_save_preserves_original_on_replace_failure(tmp_path,monkeypatch):
    from crawl import project
    path=tmp_path/'sample.crawl.json';p=Project();p.save(str(path));original=path.read_bytes()
    def fail(*args):raise OSError('blocked')
    monkeypatch.setattr(project.os,'replace',fail)
    with pytest.raises(OSError):p.save(str(path))
    assert path.read_bytes()==original
    assert not list(tmp_path.glob('*.tmp'))
