from crawl import assistant, changes


def test_comparison_keeps_case_order_and_repeated_names():
    rows = [["Editor", "", "Avery"], ["", "", "Avery"]]
    result = assistant.compare(rows, [(1, "Editor Avery"), (2, "AVERY")])
    assert "Crawl 2" in result and "Source 2" in result
    assert "Crawl 1" not in result


def test_word_review_protects_logos_and_does_not_drop_same_named_credit():
    rows = [["", "", "Acme"], ["", "THANKS", ""], ["A", "", "B"],
            ["", "", ""], ["[Logo: Acme]", "", ""], ["Legal", "", ""]]
    source = list(enumerate(["Acme", "THANKS", "A B", "C", "Acme Logo", "Legal®"], 1))
    found = assistant.word_changes(rows, source, {i: [s] for i, s in source})
    assert [e.start for e in found] == [3, 5]
    assert not any(e.accepted for e in found)
    for edit in found:
        edit.accepted = True
    result, _, _ = changes.apply(rows, found)
    assert result[3][0] == "C" and result[5][0] == "[Logo: Acme]"
    assert result[-1][0] == "Legal®"


def test_only_allowed_chat_actions_are_proposed():
    rows = [["Editor", "", "Avery"], ["[Logo: Sample]", "", ""]]
    def action(text):
        return assistant.proposal(text, rows, [(0, 2)])[1]
    assert action('{"action":"jump","row":2}')[1] == 2
    assert action('{"action":"jump","row":3}') is None
    assert action('{"action":"replace","cell":"B2","value":"Name"}') is None
    assert action('{"action":"replace","cell":"D1","value":"Alex"}')[1] == {(0, 2): "Alex"}
    assert action('{"action":"format","options":{"bold":true}}')[1][1] == [(0, 2)]
    assert action('{"action":"format","options":{"size":-1}}') is None
    assert action('{"action":"save"}') is None


def test_redline_reading_uses_insertions_and_ignores_deletions(tmp_path):
    from zipfile import ZipFile
    path = tmp_path / "sample.docx"
    with ZipFile(path, "w") as doc:
        doc.writestr("word/document.xml", """<w:document xmlns:w="urn:w"><w:body>
        <w:p><w:r><w:t>Editor</w:t><w:tab/></w:r>
        <w:del><w:r><w:delText>Old</w:delText></w:r></w:del>
        <w:ins><w:r><w:t>New</w:t></w:r></w:ins></w:p></w:body></w:document>""")
    columns = {}
    assert assistant.source_lines(path, columns) == [(1, "Editor New")]
    assert columns == {1: ["Editor", "New"]}


def test_agent_investigates_in_sequence_and_remembers_selection():
    from crawl.assistant_tools import Desk
    from crawl.project import Project
    from json import dumps

    class Model:
        def __init__(self):
            self.responses = iter([{"tool":"search","query":"Avery"},
                                   {"tool":"source","query":"Alex"},
                                   {"answer":"Review both.","actions":[
                                       {"action":"replace","cell":"D1","value":"Alex"},
                                       {"action":"format","options":{"bold":True}}]}])

        def ask(self, messages, cancelled, structured):
            assert structured and "keep logos" in messages[1]["content"]
            if len(messages) == 6:
                assert "D1 Avery" in messages[3]["content"] and "Alex" in messages[5]["content"]
            return dumps(next(self.responses))

    from crawl.assistant_tools import stage
    p = Project(rows=[["Editor","","Avery"]])
    d = Desk(p,[(0,2)],[(1,"Editor Alex")])
    reply = d.converse(Model(),"please do both",[],"keep logos",lambda s:None,lambda:False)
    assert reply.calls == ["search","source"]
    plan = stage(d, reply.actions)
    assert plan.desk.p.rows[0][2] == "Alex" and plan.desk.p.cell_formats[0]["bold"]
    assert p.rows[0][2]=="Avery" and not p.cell_formats


def test_revisions_apply_only_reviewed_ids_and_preserve_original():
    from crawl.assistant_tools import Desk, stage
    from crawl.project import Project
    p = Project(rows=[["Editor","","Avery"],["Camera","","Jay"],["Sound","","Lee"]])
    d = Desk(p,(),[(1,"Editor Alex"),(2,"Camera Jay"),(3,"Sound Sam")],
             {1:["Editor","Alex"],2:["Camera","Jay"],3:["Sound","Sam"]})
    trial = stage(d,[{"action":"revision","ids":[2]}])
    assert trial.desk.rows[0][2]=="Avery" and trial.desk.rows[2][2]=="Sam"
    assert len(trial.desk.revisions)==1 and len(d.revisions)==2
    assert p.rows[2][2]=="Lee"


def test_assistant_validates_before_mutating_any_live_project_state():
    from crawl.assistant_tools import Desk, stage
    from crawl.project import Project
    import pytest
    p = Project(rows=[["Editor","","Avery"]])
    for action in ({"action":"run"}, {"action":"format","cells":["D99"],"options":{"bold":True}},
                   {"action":"spacing","options":{"header_gap_after":-1}},
                   {"action":"style","style":"name","options":{"font":"bad"}},
                   {"action":"logo","label":"absent","options":{"scale":1}},
                   {"action":"revision","ids":"all"}):
        with pytest.raises(ValueError):
            stage(Desk(p),[{"action":"replace","cell":"D1","value":"Alex"},action])
        assert p.rows[0][2]=="Avery"


def test_inspect_snapshot_and_honor_cancellation():
    import pytest
    from crawl.assistant_tools import Desk
    from crawl.project import Project
    p = Project(rows=[["Editor","","Avery"]])
    p.create_snapshot("First cut")
    p.rows[0][2] = "Alex"
    d = Desk(p)
    assert "First cut" in str(d.read("history",{}))
    assert "Avery" in d.read("snapshot",{"index":1})["text"]
    with pytest.raises(InterruptedError):
        d.converse(None,"question",[],"",lambda s:None,lambda:True)


def test_project_defaults_follow_current_edits_and_stay_project_specific():
    from crawl.assistant_tools import project_context
    from crawl.project import Project
    p = Project(rows=[["", "THANKS", ""], ["A", "", "B"]])
    p.overrides = [dict(start=0, end=1, kind="thanks", columns=2, flow="sheet")]
    p.logos = {"Sample": "private-file.png"}
    p.arrangements = [dict(logo_row_counts=[3, 2])]
    p.dismissed = ["private-dismissal-key"]
    initial = project_context(p)
    assert "sheet order" in initial and "3/2" in initial and "dismissed" in initial
    assert "private" not in initial
    p.look.header.size += 5
    assert project_context(p) != initial
    p.look.header.size -= 5
    assert project_context(p) == initial
    assert "sheet order" not in project_context(Project())


def test_only_direct_memory_requests_are_saved():
    from crawl.assistant_tools import explicit_preference
    assert explicit_preference("Remember that I prefer centered names") == "I prefer centered names"
    assert not explicit_preference("Do you remember the last change?")
    assert not explicit_preference("Remember when the name changed?")
    assert not explicit_preference("Change D5 to REMEMBER")


def test_tracker_uses_post_revision_positions_and_follows_moved_text():
    from crawl.assistant_tools import Desk, stage, resolve_target
    from crawl.project import Project
    rows = [["Editor","","Alex"],["Sound","","Lee"],["Camera","","Sam"]]
    source = [(1,"Sound Lee"), (2,"Camera Blair")]
    trial = stage(Desk(Project(rows=rows),(),source,{1:["Sound","Lee"],2:["Camera","Blair"]}),
                  [{"action":"revision","ids":"all"}])
    removed, changed = trial.revision_links
    assert removed is None
    assert resolve_target(changed,trial.desk.rows) == "D2"
    assert resolve_target(changed,[rows[0]]+trial.desk.rows) == "D3"
    assert resolve_target(changed,rows) is None


def test_tracker_resolves_legacy_changes_without_guessing_duplicate_names():
    from crawl.assistant_tools import legacy_target
    before = [["Editor","","Alex"]]
    rows = [["Director","","Sam"],["Editor","","Blair"]]
    assert legacy_target("D1 · Alex → Blair",before,rows) == "D2"
    assert legacy_target("Change row 1: Editor — Alex  →  Editor — Blair",before,rows) == "D2"
    assert legacy_target("Add after row 0: Director — Sam",before,rows) == "D1"
    assert legacy_target("D1 · Alex → Blair",before,rows+[rows[1]]) is None


def test_chat_uses_live_credit_version_over_old_context():
    import json
    from crawl.assistant_tools import Desk
    from crawl.project import Project

    project = Project(rows=[["Editor", "", "Avery"]], basename="credits_v07")
    desk = Desk(project)
    seen = []

    class Model:
        def ask(self, messages, cancelled, structured):
            context = json.loads(messages[-1]["content"].split("\nRequest: ")[0])
            seen.append(context["current_credit_version"])
            return '{"answer":"OK"}'

    for version in (0, 12, 13, 11):
        project.credit_version = version
        desk.converse(Model(), "what version of the credits am i on?",
                      [("assistant", "You are on v7.")], "", lambda s: None, lambda: False)
        assert desk.read("history", {})["current_credit_version"] == seen[-1]
    assert seen == ["unnumbered", "v12", "v13", "v11"]


def test_word_review_request_scope():
    from crawl.assistant_tools import requests_word_review
    assert requests_word_review("can you jump to each cell and show me the change, then i can approve")
    assert requests_word_review("Review changes one by one")
    assert requests_word_review("Help me make changes based on this new document")
    assert requests_word_review("help me modify to match this document")
    assert not requests_word_review("What changed in this document?")
    assert not requests_word_review("Only update the sound department")
    assert not requests_word_review("Why did this change?")


def test_word_context_separates_ignored_notes_from_proposed_changes():
    import json
    from crawl.assistant_tools import Desk
    from crawl.project import Project
    p = Project(rows=[["Editor", "", "Alex"]])
    source = [(1, "Editor ALEX"), (2, "Note: check billing"), (3, "Studio logo")]
    d = Desk(p, source=source, columns={1:["Editor","ALEX"], 2:["Note: check billing"], 3:["Studio logo"]})
    assert d.comparison()["skipped_paragraphs"] == source[1:]
    assert len(d.revisions) == 1
    class Local:
        def ask(self, messages, *args, **kwargs):
            context = json.loads(messages[-1]["content"].split("\nRequest:")[0])
            data = json.loads(context["word_comparison"])
            assert "ALEX" in data["word_edits"][0]
            assert data["skipped_paragraphs"][0] == [2, "Note: check billing"]
            return '{"answer":"Check paragraph 2."}'
    reply = d.converse(Local(), "Anything ambiguous?", [], "", lambda s:None, lambda:False)
    assert not reply.actions and p.rows[0][2] == "Alex"


def test_word_review_explains_group_without_splitting_or_losing_names():
    from crawl.assistant_tools import describe_word_edit
    from crawl.changes import Change
    old = [["","SOUND",""], ["Mixer","","Alex"], ["","","Taylor"]]
    edit = Change("change", 2, 5, old, [["Additional sound","","Casey"]])
    text = describe_word_edit(edit)
    assert "“SOUND” heading and 2 credits" in text
    assert "“Additional sound” for Casey" in text
    assert "remove Alex and Taylor from this section" in text
    assert " / " not in text and "→" not in text
    move = Change("move", 1, 2, [old[1]], [["Editor","","Alex"]], insert_at=0)
    text = describe_word_edit(move, [["Producer","","Lee"]])
    assert "Alex moves just before Lee" in text and "from “Mixer” to “Editor”" in text
    mark = "Sample credit statement for testing"
    text = describe_word_edit(Change("change", 1, 2, [[mark+"™","",""]], [[mark+"®","",""]]))
    assert "final character changes from “™” to “®”" in text


def test_review_retains_continuations_styles_and_later_offsets():
    import pytest
    from crawl import changes
    from crawl.assistant_tools import Desk, WordReview
    from crawl.project import Project
    rows = [["","SOUND",""],["Mixer","","Alex"],["Sound Editors","","Jay"],
            ["","","Elliot"],["Boom","","Lee"],["","POST",""],["Editor","","Jo"]]
    desk = Desk(Project(rows=rows,cell_formats=[dict(start=3,end=3,column=2,bold=True)]))
    desk.revisions = [
        changes.Change("change",0,5,rows[:5],[["Additional Sound","","Casey"]]),
        changes.Change("change",6,7,rows[6:],[["Editor","","Morgan"]])]
    review = WordReview(desk)
    class Session:
        def ask(self, messages, *a, **kw):
            assert "Sound Editors" in messages[-1]["content"]
            return '{"answer":"Keep the sound editors.","keep":[3]}'
    text, ids = review.assist(Session(), "Keep the sound editors", [], lambda:False)
    assert ids == [3] and not review.kept
    for invalid in ([4],[True],[99]):
        with pytest.raises(ValueError):
            review.customize(invalid)
    assert review.customize(ids) == ["Sound Editors — Jay", "Elliot"]
    assert "Keep · 4" in review.details()
    plan = review.proposal()
    assert desk.rows == rows and len(desk.rows)==7
    assert plan.desk.rows[:3] == [rows[2], rows[3], ["Additional Sound","","Casey"]]
    assert plan.desk.p.cell_formats == [dict(start=1,end=1,column=2,bold=True)]
    review.live = plan.desk
    review.accepted.append(1)
    review.index += 1
    assert review.current_change()[0] == "D5"
    second = review.proposal()
    assert second.desk.rows == plan.desk.rows[:4] + [["Editor","","Morgan"]]
    assert second.desk.p.cell_formats == plan.desk.p.cell_formats
