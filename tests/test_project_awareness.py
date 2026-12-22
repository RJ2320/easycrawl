import json
import re

from crawl import project
from crawl.assistant_tools import Desk


def test_saved_versions_are_distinct_from_live_changes():
    p = project.Project(rows=[["Editor", "", "Avery"]])
    p.version_up()
    p.rows = [["Producer", "", "Avery"]]
    p.codec = "prores422hq"
    p.version_up()
    p.rows = [["Writer", "", "Avery"]]
    desk = Desk(p)
    args = dict(from_version=1, to_version=2)
    result = desk.read("versions", args)
    assert "Before (v1) row 1: Editor Avery" in result["text"]
    assert "After (v2) row 1: Producer Avery" in result["text"]
    assert "Writer" not in result["text"]
    assert "Writer" in desk.read("versions", dict(from_version="v2"))["text"]
    assert desk.read("versions", dict(args, setting="codec"))["new"] == "prores422hq"


def test_paging_and_whole_sheet_search():
    rows = [["Editor", "", f"Person {i:04}"] for i in range(220)]
    p = project.Project(rows=rows)
    d = Desk(p, source=list(enumerate(["Sample"]*99)))
    assert len(d.read("source", {})) == 99
    assert "D220" in d.read("search", {"query":"Editor"})["matches"][-1]
    assert len(d.read("credits", {})) == 220
    assert len(d.read("rows", dict(start=1,end=30))["rows"]) == 30
    pages = []

    class Model:
        def ask(self, messages, cancelled, structured):
            if not pages:
                pages.append(0)
                return '{"tool":"credits"}'
            match = re.search(r"next_offset=(\w+)", messages[-1]["content"])
            if match[1] == "none":
                assert "D220" in messages[-1]["content"]
                return '{"answer":"Done."}'
            pages.append(int(match[1]))
            return json.dumps(dict(tool="credits", offset=pages[-1]))
    d.converse(Model(), "list credits", [], "", lambda t:None, lambda:False)
    assert len(pages) > 1


def test_live_ui_and_layout(tmp_path, monkeypatch):
    from crawl.ui.main_window import MainWindow
    from crawl import chat_history
    from crawl.layout_checks import regions
    monkeypatch.setattr(chat_history, "ROOT", tmp_path)
    p = project.Project(rows=[["Producer", "", "Avery"]], credit_version=3,
                        source="sample.csv", output_dir="render")
    win = MainWindow(p)
    try:
        win.project_path = str(tmp_path / "Sample.crawl.json")
        win._unsaved = True
        win.show_assistant()
        win.build = project.prepare(p)
        view = win.preview.view
        view.hit_regions = regions(win.build.layout,p.look)
        view.set_busy(False)
        view.height_px, view.width_px = p.look.height, p.look.width
        win.preview.slider.setMaximum(9999)
        win.preview.slider.setValue(int((view.hit_regions[0].box[1]+view.height_px/2)/view.speed))
        desk = win.assistant_dialog.capture()
        info = desk.read("project", {})
        assert info["project_name"] == "Sample.crawl.json" and info["unsaved_changes"]
        assert info["source"].endswith("sample.csv") and info["export"]["destination"].endswith("render")
        assert info["render"]["runtime"] == win.build.solution.timecode
        assert "Avery" in str(desk.read("preview", {})["visible"])
        assert desk.read("layout", {"start":1,"end":1})["items"][0]["bounds_px"]
        win.preview.slider.setValue(0)
        assert not win.assistant_dialog.capture().read("preview", {})["visible"]
        assert desk.read("preview", {})["visible"]
    finally:
        win._unsaved = False
        win.close()


def test_explicit_comparison_reports_case_without_proposing_edits():
    p = project.Project(rows=[["Editor", "", "AVERY"]])
    p.version_up()
    p.rows[0][2] = "Avery"
    p.version_up()
    reply = Desk(p).converse(None, "Compare v1 and v2. Include every change, including capitalization.",
                             [], "", lambda t: None, lambda: False)
    assert "AVERY" in reply.text and "Avery" in reply.text
    assert reply.calls == ["versions"] and not reply.actions


def test_name_navigation_uses_single_cited_cell_for_invalid_jump():
    class Model:
        def ask(self, *args, **kwargs):
            return json.dumps(dict(answer="Avery at D1.", jump={"B1":"Editor", "D1":"Avery"}))
    reply = Desk(project.Project(rows=[["Editor", "", "Avery"]])).converse(
        Model(), "Who is the editor?", [], "", lambda t: None, lambda: False)
    assert reply.jump == "D1"
